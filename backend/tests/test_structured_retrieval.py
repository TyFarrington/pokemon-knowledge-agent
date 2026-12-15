from sqlalchemy.orm import Session

from app.models import Move, Pokemon, PokemonMove
from app.retrieval import derived
from app.retrieval import structured as sr


def test_normalize_name_matches_pokeapi_slugs() -> None:
    assert sr.normalize_name(" Mr. Mime ") == "mr-mime"
    assert sr.normalize_name("Farfetch'd") == "farfetchd"


def test_get_pokemon_by_name_and_id(session: Session) -> None:
    by_name = sr.get_pokemon(session, "Ivysaur")
    by_id = sr.get_pokemon(session, 2)
    assert by_name is not None and by_name == by_id
    assert by_name.types == ["grass", "poison"]
    assert by_name.stats.total == 405
    assert [s.from_pokemon for s in by_name.evolves_from] == ["bulbasaur"]
    assert [s.to_pokemon for s in by_name.evolves_to] == ["venusaur"]


def test_get_pokemon_unknown_returns_none(session: Session) -> None:
    assert sr.get_pokemon(session, "missingno") is None


def test_search_filters_by_all_types(session: Session) -> None:
    names = [p.name for p in sr.search_pokemon(session, types=["grass", "poison"])]
    assert names == ["bulbasaur", "ivysaur", "venusaur"]
    assert sr.search_pokemon(session, types=["grass", "electric"]) == []


def test_search_ranks_by_stat_with_bounds(session: Session) -> None:
    fastest = sr.search_pokemon(session, sort_by="speed", limit=2)
    assert [p.name for p in fastest] == ["raichu", "diglett"]

    bulky = sr.search_pokemon(session, min_stats={"hp": 60}, max_stats={"speed": 80})
    assert [p.name for p in bulky] == ["ivysaur", "venusaur"]


def test_search_by_ability(session: Session) -> None:
    assert [p.name for p in sr.search_pokemon(session, ability="Static")] == ["pikachu", "raichu"]


def test_evolution_chain_includes_item_trigger(session: Session) -> None:
    chain = sr.get_evolution_chain(session, "raichu")
    assert chain is not None
    assert [p.name for p in chain.pokemon] == ["pikachu", "raichu"]
    assert chain.steps[0].item == "thunder-stone"


def test_type_and_ability_lookup(session: Session) -> None:
    electric = sr.get_type(session, "electric")
    assert electric is not None and [p.name for p in electric.pokemon] == ["pikachu", "raichu"]
    overgrow = sr.get_ability(session, "overgrow")
    assert overgrow is not None and len(overgrow.pokemon) == 3


def test_aggregates(session: Session) -> None:
    counts = {c.type: c.count for c in sr.count_by_type(session)}
    assert counts == {"grass": 3, "poison": 3, "electric": 2, "ground": 1}

    speed = sr.stat_summary(session, "speed", type="electric")
    assert (speed.count, speed.minimum, speed.maximum, speed.average) == (2, 90, 110, 100.0)


def test_pokemon_detail_includes_relationships(session: Session) -> None:
    pikachu = sr.get_pokemon(session, "pikachu")
    assert pikachu is not None
    assert pikachu.matchups.weak_to == {"ground": 2.0}
    assert pikachu.matchups.resists == {"electric": 0.5}
    assert [c.name for c in pikachu.counters] == ["diglett"]
    assert pikachu.egg_groups == ["fairy", "ground"]
    assert (pikachu.color, pikachu.habitat) == ("yellow", "forest")
    assert [m.name for m in pikachu.moves] == ["thunderbolt"]


def test_type_effectiveness(session: Session) -> None:
    assert sr.type_effectiveness(session, "ground", ["electric"]) == 2.0
    assert sr.type_effectiveness(session, "electric", ["ground"]) == 0.0
    assert sr.type_effectiveness(session, "ground", ["grass", "poison"]) == 1.0
    assert sr.type_effectiveness(session, "shadow", ["grass"]) is None


def test_search_by_move_and_traits(session: Session) -> None:
    assert [p.name for p in sr.search_pokemon(session, move="Thunderbolt")] == ["pikachu", "raichu"]
    assert [p.name for p in sr.search_pokemon(session, egg_group="ground")] == [
        "pikachu",
        "raichu",
        "diglett",
    ]
    assert [p.name for p in sr.search_pokemon(session, habitat="cave")] == ["diglett"]


def test_get_move_lists_learners(session: Session) -> None:
    move = sr.get_move(session, "vine whip")
    assert move is not None and move.type == "grass"
    assert [p.name for p in move.learned_by] == ["bulbasaur", "ivysaur", "venusaur"]


def test_counters_name_the_moves_and_skip_unreliable_ones(session: Session) -> None:
    # Give Pikachu Explosion (typed Poison here; only seeded types exist): it must never count as Pikachu's best hit.
    session.add(Move(id=153, name="explosion", type_id=4, damage_class="physical", power=250))
    session.flush()
    session.add(PokemonMove(pokemon_id=25, move_id=153, method="machine", level=None))
    session.flush()
    data = derived.load_battle_data(session)
    assert "explosion" not in {a.move for a in data.attacks[25].values()}

    (diglett,) = sr.get_counters(session, "pikachu")
    assert diglett.name == "diglett" and diglett.best_move == "dig"
    assert diglett.threat_move == "thunderbolt" and diglett.defense == 0.0
    assert diglett.deals_pct and diglett.deals_pct > 0 and diglett.takes_pct == 0.0


def test_list_pokemon_is_dex_ordered_with_portrait_fallback(session: Session) -> None:
    pikachu = session.get(Pokemon, 25)
    pikachu.artwork_url = "https://art/25.png"
    pikachu.sprite_front_animated = "https://anim/25.gif"
    session.flush()
    rows = sr.list_pokemon(session)
    assert [r.id for r in rows] == [1, 2, 3, 25, 26, 50]
    p = next(r for r in rows if r.id == 25)
    assert p.types == ["electric"] and p.stats.total == 320
    assert p.portrait == "https://art/25.png"  # no HOME render: official artwork
    assert p.sprite == "https://anim/25.gif"
    detail = sr.get_pokemon(session, "pikachu")
    assert detail is not None and detail.media is not None
    assert detail.media.sprite_front_animated == "https://anim/25.gif"


def test_family_and_list_endpoints(session: Session) -> None:
    from fastapi.testclient import TestClient

    from app.db import get_session
    from app.main import app

    app.dependency_overrides[get_session] = lambda: session
    try:
        client = TestClient(app)
        family = client.get("/pokemon/raichu/family").json()
        assert [p["name"] for p in family["pokemon"]] == ["pikachu", "raichu"]
        assert family["steps"][0]["item"] == "thunder-stone"
        assert client.get("/pokemon/missingno/family").status_code == 404
        assert [p["id"] for p in client.get("/pokemon").json()] == [1, 2, 3, 25, 26, 50]
    finally:
        app.dependency_overrides.clear()


def test_learnset_note_says_where_moves_come_from() -> None:
    from app.retrieval.structured import learnset_note

    assert learnset_note("red-blue-yellow", 30) == "Every move it learns in Red/Blue/Yellow."
    assert "Gold/Silver, its first games" in learnset_note("gold-silver", 16)
    assert learnset_note(None, 3) == "Every move it learns in Red/Blue/Yellow."
    assert "no moves" in learnset_note(None, 0)
