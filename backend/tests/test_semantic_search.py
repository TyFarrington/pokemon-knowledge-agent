"""Semantic search tests with deterministic vectors; no model download or provider key."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent import tools
from app.db import get_session
from app.main import app
from app.models import Pokemon, PokemonEmbedding, Stats
from app.retrieval import semantic
from app.semantic import documents, embedding
from app.semantic.index import content_hash, rebuild

NAMES = ("Bulbasaur", "Ivysaur", "Venusaur", "Pikachu", "Raichu", "Diglett")


def vector(index: int = 3) -> list[float]:
    result = [0.0] * embedding.DIMENSIONS
    result[index] = 1.0
    return result


def fake_documents(texts: list[str]) -> list[list[float]]:
    return [vector(NAMES.index(text.split(",")[0])) for text in texts]


@pytest.fixture
def indexed(session: Session, monkeypatch: pytest.MonkeyPatch) -> Session:
    monkeypatch.setattr(embedding, "embed_documents", fake_documents)
    monkeypatch.setattr(embedding, "embed_query", lambda _: vector())
    rebuild(session)
    return session


@pytest.fixture
def vector_only(indexed: Session, monkeypatch: pytest.MonkeyPatch) -> Session:
    """Isolate the meaning ranking (no keyword fusion) for tests about vector order itself."""
    monkeypatch.setattr(semantic, "_by_keywords", lambda *_: [])
    return indexed


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    def override() -> Iterator[Session]:
        yield session

    app.dependency_overrides[get_session] = override
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_rebuild_is_incremental_and_can_be_forced(indexed: Session) -> None:
    def should_not_embed(_: list[str]) -> list[list[float]]:
        pytest.fail("Unchanged documents must not be embedded")

    report = rebuild(indexed, embed=should_not_embed)
    assert report.model_dump() == {"total": 6, "updated": 0, "unchanged": 6}
    assert indexed.scalar(select(func.count()).select_from(PokemonEmbedding)) == 6

    # A source change invalidates only the affected canonical document.
    indexed.get(Pokemon, 25).flavor_text = "A friendly electric mouse."
    indexed.flush()
    report = rebuild(indexed)
    assert report.updated == 1 and report.unchanged == 5
    row = indexed.get(PokemonEmbedding, 25)
    assert "friendly electric mouse" in row.document
    assert row.content_hash == content_hash(row.document)
    assert row.model == embedding.MODEL_ID
    assert rebuild(indexed, force=True).updated == 6
    assert indexed.scalar(select(func.count()).select_from(PokemonEmbedding)) == 6


def test_old_model_and_template_are_rebuilt(indexed: Session) -> None:
    indexed.get(PokemonEmbedding, 1).model = "old-model"
    indexed.get(PokemonEmbedding, 2).document_version = 0
    indexed.flush()
    assert rebuild(indexed).updated == 2


@pytest.mark.parametrize("invalid", ["missing", "wrong-dimension", "nan", "zero"])
def test_failed_rebuild_preserves_existing_index(indexed: Session, invalid: str) -> None:
    before = indexed.get(PokemonEmbedding, 25).content_hash
    indexed.get(Pokemon, 25).flavor_text = "Changed source facts."
    indexed.flush()
    value = {
        "missing": [],
        "wrong-dimension": [[1.0]],
        "nan": [[float("nan")] * 384],
        "zero": [[0.0] * 384],
    }[invalid]
    with pytest.raises(embedding.SemanticUnavailable):
        rebuild(indexed, embed=lambda _: value)
    assert indexed.get(PokemonEmbedding, 25).content_hash == before
    assert indexed.scalar(select(func.count()).select_from(PokemonEmbedding)) == 6


def test_search_ranks_vectors_but_hydrates_live_facts(vector_only: Session) -> None:
    row = vector_only.get(PokemonEmbedding, 25)
    row.document = "Wrong stale prose claiming this is a water type."
    vector_only.get(Stats, 25).speed = 123
    vector_only.flush()

    result = semantic.search(vector_only, "  friendly electric mouse  ", limit=1)
    assert result.query == "friendly electric mouse"
    assert [p.id for p in result.pokemon] == [25]
    assert result.pokemon[0].types == ["electric"]
    assert result.pokemon[0].stats.speed == 123
    payload = result.model_dump()
    assert set(payload) == {"query", "pokemon"}
    assert "Wrong stale prose" not in json.dumps(payload)
    assert "distance" not in payload["pokemon"][0]
    assert "confidence" not in payload["pokemon"][0]


def test_tied_distances_have_stable_id_order(vector_only: Session) -> None:
    found = semantic.search(vector_only, "electric", limit=3).pokemon
    assert [p.id for p in found] == [25, 1, 2]


def test_keywords_break_ties_toward_literal_matches(indexed: Session) -> None:
    # Vectors: Pikachu is closest, everyone else ties. Only Diglett's document says "cave",
    # so fusion lifts it out of the tie, above the vector-only order (Bulbasaur, Ivysaur…).
    found = [p.id for p in semantic.search(indexed, "cave", limit=3).pokemon]
    assert found[:2] == [50, 25]
    vector_order = [1, 2, 3, 26]
    assert found[2] in vector_order


def test_missing_index_does_not_load_model(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(embedding, "embed_query", lambda _: pytest.fail("No model should load"))
    with pytest.raises(embedding.SemanticUnavailable, match="app.embed"):
        semantic.search(session, "electric")
    result = tools.execute(session, "semantic_search", {"query": "electric"})
    assert not result.ok and "app.embed" in result.content


@pytest.mark.parametrize("change", ["missing", "model", "template"])
def test_partial_or_incompatible_index_is_rejected(indexed: Session, change: str) -> None:
    row = indexed.get(PokemonEmbedding, 25)
    if change == "missing":
        indexed.delete(row)
    elif change == "model":
        row.model = "old-model"
    else:
        row.document_version = documents.DOCUMENT_VERSION - 1
    indexed.flush()
    with pytest.raises(embedding.SemanticUnavailable, match="incomplete"):
        semantic.search(indexed, "electric")


def test_tool_has_canonical_entity_links_and_no_vector_scores(indexed: Session) -> None:
    result = tools.execute(indexed, "semantic_search", {"query": "electric mouse", "limit": 1})
    assert result.ok
    assert result.entities == ["pokemon:25"]
    assert result.content["pokemon"][0]["name"] == "pikachu"
    assert "embedding" not in result.content["pokemon"][0]
    assert "distance" not in result.content["pokemon"][0]
    assert "moves" not in result.content["pokemon"][0]
    assert tools.TOOLS_BY_NAME["semantic_search"].capability == "semantic"


@pytest.mark.parametrize(
    "args",
    [
        {"query": "   "},
        {"query": "x" * 1001},
        {"query": "water", "limit": 21},
        {"query": "water", "limit": 0},
    ],
)
def test_invalid_tool_queries_are_correctable(session: Session, args: dict) -> None:
    assert not tools.execute(session, "semantic_search", args).ok


def test_semantic_route_and_validation(indexed: Session, client: TestClient) -> None:
    response = client.get("/search/semantic", params={"query": "electric mouse", "limit": 1})
    assert response.status_code == 200
    assert response.json()["pokemon"][0]["id"] == 25
    for params in ({}, {"query": " "}, {"query": "water", "limit": 99}):
        assert client.get("/search/semantic", params=params).status_code == 422


def test_semantic_route_setup_error_is_actionable(client: TestClient) -> None:
    response = client.get("/search/semantic", params={"query": "water"})
    assert response.status_code == 503
    assert "app.embed" in response.json()["detail"]


def test_embedding_query_failures_become_tool_errors(
    indexed: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_: str) -> list[float]:
        raise embedding.SemanticUnavailable("Local model unavailable.")

    monkeypatch.setattr(embedding, "embed_query", fail)
    result = tools.execute(indexed, "semantic_search", {"query": "water"})
    assert not result.ok and result.content == "Local model unavailable."


def test_model_loader_is_offline_and_pinned(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def snapshot(**kwargs):
        calls.append(kwargs)
        return "fake-model-path"

    def model(**kwargs):
        calls.append(kwargs)
        return object()

    embedding._model.cache_clear()
    monkeypatch.setattr(embedding, "snapshot_download", snapshot)
    monkeypatch.setattr(embedding, "TextEmbedding", model)
    try:
        embedding._model()
        assert calls[0]["revision"] == embedding.MODEL_REVISION
        assert calls[0]["local_files_only"] is True
        assert calls[1]["local_files_only"] is True
        assert calls[1]["specific_model_path"] == "fake-model-path"
        assert calls[1]["providers"] == ["CPUExecutionProvider"]
    finally:
        embedding._model.cache_clear()


def test_semantic_tool_flows_through_agent_with_audited_facts(indexed: Session) -> None:
    from tests.test_agent_loop import FakeModel, _run, _text, _tool

    fake = FakeModel(
        [_tool(0, "semantic_1", "semantic_search", '{"query":"electric mouse","limit":1}')],
        [_text("Pikachu is an Electric type.")],
    )
    events = _run(indexed, fake, question="Find an electric mouse")
    assert [e.type for e in events] == ["tool_call", "tool_result", "token", "done"]
    assert events[1].data["entities"] == ["pokemon:25"]
    assert events[1].audit["result"]["pokemon"][0]["types"] == ["electric"]
    result = json.loads(fake.calls[1][-1]["content"])
    assert result["pokemon"][0]["stats"]["speed"] == 90
    assert "document" not in result["pokemon"][0]


def test_search_syntax_in_a_question_is_just_words(indexed: Session) -> None:
    # FTS5 operators, quotes and column filters must not break the query or change its meaning:
    # the same words typed plainly give the same answer.
    def ids(query: str) -> list[int]:
        return [p.id for p in semantic.search(indexed, query, limit=5).pokemon]

    injected = ids('cave" OR NEAR(zzz* AND colour: ^type')
    assert injected == ids("cave or near zzz and colour type")
    assert 50 in injected  # Diglett, the only "cave" document
    assert semantic.search(indexed, "the and of", limit=3).pokemon  # stop words only: vectors


def test_rebuilding_reference_data_never_touches_chats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import chat_store
    from app.db import app_engine
    from app.ingest.__main__ import build
    from app.models import Conversation, Type
    from app.user_data import migrate

    monkeypatch.setattr(embedding, "prepare_model", lambda: None)
    monkeypatch.setattr(embedding, "embed_documents", fake_documents)
    reference, user = tmp_path / "reference.db", tmp_path / "user.db"
    tables = ("types", "type_efficacy", "abilities", "egg_groups", "moves", "pokemon",
              "pokemon_types", "pokemon_abilities", "pokemon_egg_groups", "pokemon_moves",
              "stats", "evolutions")  # fmt: skip
    rows: dict[str, list[dict]] = {t: [] for t in tables}
    rows["types"] = [{"id": 1, "name": "normal"}]
    build(rows, reference)
    migrate(user)
    engine = app_engine(user, reference)
    with Session(engine) as s:
        conversation_id = chat_store.create_conversation(s, "Keep this chat", "fake/model").id
        s.commit()
    engine.dispose()

    rows["types"].append({"id": 2, "name": "fighting"})
    build(rows, reference)  # a re-ingestion swaps in a whole new file

    engine = app_engine(user, reference)
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Type)) == 2
        assert s.get(Conversation, conversation_id) is not None
    engine.dispose()
    assert [f.name for f in tmp_path.iterdir() if "building" in f.name] == []


@pytest.mark.parametrize("cached", [True, False])
def test_rebuild_prepares_model_even_when_index_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, cached: bool
) -> None:
    calls = []

    def model(download: bool = False):
        calls.append(download)
        if not cached and not download:
            raise embedding.SemanticUnavailable("Missing model cache")
        return object()

    monkeypatch.setattr(embedding, "_model", model)
    embedding.prepare_model()
    assert calls == ([False] if cached else [False, True])


def test_fuse_rankings_rewards_agreement_and_respects_weights() -> None:
    from app.retrieval.semantic import fuse_rankings

    # 2 is ranked by both lists, so it beats each list's lone #1.
    assert fuse_rankings(([1, 2], 1.0), ([3, 2], 1.0))[0] == 2
    # A down-weighted list can't override the other list's leader on its own.
    assert fuse_rankings(([1, 2], 1.0), ([2, 1], 0.5))[0] == 1
    assert fuse_rankings(([5], 1.0), ([5], 0.5)) == [5]


def test_keywords_rank_what_a_pokemon_is_above_what_it_is_weak_to(indexed: Session) -> None:
    # "ground" is Diglett's type but only a weakness of Pikachu and Raichu ("Weak to ground").
    # The identity column outweighs the rest, so the Ground type leads (regression:
    # "psychic spoon bender" had lost the Abra line to Pokémon merely weak to Psychic).
    found = semantic._by_keywords(indexed, "ground", ())
    assert found[0] == 50
    assert set(found) >= {25, 26}


def test_documents_split_into_identity_and_details() -> None:
    doc = "Abra, the Psi Pokémon. Psychic type. Weak to bug, ghost, dark. Pokédex: It teleports."
    identity, details = documents.split_identity(doc)
    assert identity == "Abra, the Psi Pokémon. Psychic type."
    assert details.startswith("Weak to bug") and "psychic" not in details.lower()
    assert documents.split_identity("No type line here.") == ("No type line here.", "")
