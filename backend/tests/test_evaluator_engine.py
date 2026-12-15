"""claim extraction, canonical checks, grounding and the engine, on the seeded test
database (Bulbasaur line, Pikachu/Raichu, Diglett). Fake model only: no provider, no paid calls."""

import asyncio
import copy
import uuid

import pytest
from sqlalchemy.orm import Session

from app.agent.loop import ChatMessage, run_agent
from app.evaluator.engine import EVALUATOR_VERSION, Evaluator
from app.evaluator.facts import Facts
from app.evaluator.trace import ListSink, ToolStep, TraceLimits, TraceRef
from tests.test_agent_loop import FakeModel, _text, _tool


@pytest.fixture
def ev(session: Session) -> Evaluator:
    return Evaluator(Facts.from_reference(session))


def verdict(ev: Evaluator, text: str) -> list[tuple[str, str]]:
    return [(c.kind, ev.judge(c, Facts(source="evidence"), False).status) for c in ev.claims(text)]


def trace_for(
    session: Session, answer: str, *calls: tuple[str, str], limits: TraceLimits | None = None
):
    rounds = (
        [[_tool(i, f"c{i}", name, args) for i, (name, args) in enumerate(calls)]] if calls else []
    )
    sink = ListSink()

    async def go() -> None:
        history = [ChatMessage(role="user", content="question")]
        async for _ in run_agent(
            history,
            session,
            "fake/model",
            4,
            FakeModel(*rounds, [_text(answer)]),
            sink=sink,
            ref=TraceRef(trace_id=uuid.uuid4()),
            limits=limits,
        ):
            pass

    asyncio.run(go())
    return sink.traces[0]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Pikachu is Electric-type.", [("types", "supported")]),
        ("Pikachu is Grass-type.", [("types", "contradicted")]),
        ("Bulbasaur is Grass/Poison-type.", [("types", "supported")]),
        ("Bulbasaur is Grass-type.", [("types", "supported")]),  # one of its types: true
        ("Raichu has a base Speed of 110.", [("stat", "supported")]),
        ("Raichu's base Speed is 100.", [("stat", "contradicted")]),
        (
            "Pikachu evolves into Raichu with a Thunder Stone.",
            [("evolves_to", "supported"), ("evolution_method", "supported")],
        ),
        (
            "Pikachu evolves into Raichu at level 30.",
            [("evolves_to", "supported"), ("evolution_method", "contradicted")],
        ),
        ("Ivysaur evolves from Bulbasaur.", [("evolves_from", "supported")]),
        ("Venusaur evolves into Raichu.", [("evolves_to", "contradicted")]),
        ("Diglett can have Static.", [("ability", "contradicted")]),
        ("Pikachu can have Static.", [("ability", "supported")]),
        (
            "Pikachu can learn Thunderbolt from a TM.",
            [("learns", "supported"), ("learn_method", "supported")],
        ),
        ("Diglett can learn Thunderbolt in Red/Blue/Yellow.", [("learns", "contradicted")]),
        (
            "Bulbasaur learns Vine Whip by level-up at level 7.",
            [("learns", "supported"), ("learn_method", "supported")],
        ),
        ("Electric has no effect on Ground.", [("type_chart", "supported")]),
        ("Electric is super effective against Ground.", [("type_chart", "contradicted")]),
        ("Diglett is immune to Electric moves.", [("matchup_relation", "supported")]),
        ("Pikachu is faster than Raichu.", [("compare", "contradicted")]),
        ("Pikachu lives in the forest habitat.", [("habitat", "supported")]),
        ("Garchomp isn't in this knowledge base.", [("scope", "supported")]),
        ("Pikachu is in this knowledge base.", [("scope", "supported")]),
    ],
)
def test_claims_are_extracted_and_checked_against_reference_data(
    ev: Evaluator, text: str, expected: list
) -> None:
    assert verdict(ev, text) == expected


def test_unrecognised_factual_sentences_count_as_unknown_never_dropped(ev: Evaluator) -> None:
    assert verdict(ev, "Pikachu is the most popular Pokémon in fan polls.") == [
        ("unparsed", "unknown")
    ]
    assert verdict(ev, "Let me know if you want more.") == []  # no entity, no number: not a claim
    # A bullet without final punctuation is still a line, so it isn't silently lost.
    claims = ev.claims("Raichu:\n- Speed: 110\n- Attack: 999")
    assert [(c.kind, c.args.get("value")) for c in claims] == [("stat", 110), ("stat", 999)]


def test_markdown_and_follow_up_pronouns(ev: Evaluator) -> None:
    claims = ev.claims("**Raichu** is **Electric**-type. It has a base Speed of 110.")
    assert [(c.kind, c.subject) for c in claims] == [("types", "raichu"), ("stat", "raichu")]
    assert [
        c.subject for c in ev.claims("And it has a base Speed of 90.", subject_hint="pikachu")
    ] == ["pikachu"]


def test_names_match_loosely(ev: Evaluator) -> None:
    for text in ("Vine Whip", "vine-whip", "VINE WHIP", "Vine-Whip"):
        claims = ev.claims(f"Bulbasaur can learn {text} in Red/Blue/Yellow.")
        assert claims[0].args["move"] == "vine-whip"


def test_answer_grounded_in_the_turns_evidence(session: Session, ev: Evaluator) -> None:
    answer = "Pikachu is Electric-type. Diglett has a base Speed of 95."
    result = ev.evaluate(trace_for(session, answer, ("get_pokemon", '{"pokemon": "pikachu"}')))
    pikachu, diglett = result.claims
    assert (pikachu.status, pikachu.grounding) == ("supported", "grounded")
    assert (diglett.status, diglett.grounding) == (
        "supported",
        "not_grounded",
    )  # true, never retrieved
    assert result.counts["true_ungrounded"] == 1 and result.cai is not None
    assert (
        result.evaluator_version == EVALUATOR_VERSION and result.score_formula_version == "cai-v1"
    )


def test_grounded_in_faulty_evidence_is_still_false(session: Session, ev: Evaluator) -> None:
    trace = trace_for(
        session, "Pikachu has a base Speed of 99.", ("get_pokemon", '{"pokemon": "pikachu"}')
    )
    bad = copy.deepcopy(trace)
    steps = []
    for s in bad.steps:
        if isinstance(s, ToolStep):
            s = s.model_copy(
                update={"result": {**s.result, "stats": {**s.result["stats"], "speed": 99}}}
            )
        steps.append(s)
    [claim] = ev.evaluate(bad.model_copy(update={"steps": steps})).claims
    assert (claim.status, claim.grounding) == ("contradicted", "grounded")


def test_lost_evidence_makes_grounding_unassessable_and_cai_na(
    session: Session, ev: Evaluator
) -> None:
    trace = trace_for(
        session,
        "Pikachu is Electric-type.",
        ("get_pokemon", '{"pokemon": "pikachu"}'),
        limits=TraceLimits(tool_result_bytes=50),
    )
    result = ev.evaluate(trace)
    [claim] = result.claims
    assert claim.status == "supported"  # truth is still checkable against reference.db
    assert claim.grounding == "unassessable"  # the evidence was cut: absence proves nothing
    assert result.cai is None and {"trace_incomplete", "grounding_unassessable"} <= set(
        result.na_reasons
    )


def test_nothing_evaluated_is_na(session: Session, ev: Evaluator) -> None:
    result = ev.evaluate(trace_for(session, "Happy to help with anything else."))
    assert (
        result.counts["n"] == 0 and result.cai is None and "no_factual_claims" in result.na_reasons
    )


def test_the_result_carries_no_raw_tool_output(session: Session, ev: Evaluator) -> None:
    result = ev.evaluate(
        trace_for(session, "Pikachu is Electric-type.", ("get_pokemon", '{"pokemon": "pikachu"}'))
    )
    dumped = result.model_dump_json()
    assert "evolution_family" not in dumped and "flavor_text" not in dumped
    assert result.trace_id is not None and result.canonical_data_version


def test_truth_must_come_from_reference_data(session: Session) -> None:
    with pytest.raises(ValueError):
        Evaluator(Facts(source="evidence"))


def test_canonical_version_is_the_data_fingerprint(session: Session) -> None:
    facts = Facts.from_reference(session)
    assert facts.version and len(facts.version) == 64
    assert Facts.from_reference(session).version == facts.version  # deterministic


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A bold or markdown heading names the Pokémon; "Label: value" lines below state its facts.
        ("**Raichu**\n- **Speed:** 110", [("stat", "supported")]),
        ("**Raichu**\n- **Speed**: 100", [("stat", "contradicted")]),
        ("Pikachu:\n- **Type:** Grass", [("types", "contradicted")]),
        ("### Pikachu's details\n- **Ability:** Static", [("ability", "supported")]),
        ("Here is Pikachu:\n- **Moves:** Thunderbolt", [("learns", "supported")]),
        ("Here is Ivysaur:\n- **Evolves from:** Bulbasaur", [("evolves_from", "supported")]),
        # A table read by its header row, the subject from its Pokémon column.
        ("| Pokémon | Type |\n|---|---|\n| Bulbasaur | Grass/Poison |", [("types", "supported")]),
        ("| Pokémon | Speed |\n|---|---|\n| Raichu | 100 |", [("stat", "contradicted")]),
        # Values listed under a field heading.
        ("### Diglett: Weak to\n- Electric", [("matchup_relation", "contradicted")]),
        ("Pikachu's abilities:\n- Static", [("ability", "supported")]),
    ],
)
def test_structured_answers_are_read(ev: Evaluator, text: str, expected: list) -> None:
    assert verdict(ev, text) == expected


def test_structured_reading_stays_conservative(ev: Evaluator) -> None:
    # A heading names a subject but states nothing itself.
    assert verdict(ev, "**Pikachu**") == []
    # A value with more written after it might be qualified: counted, not read as a list.
    assert verdict(ev, "Pikachu:\n- **Weak to:** Ground (in most cases)") == [
        ("unparsed", "unknown")
    ]
    # A bullet under a heading that isn't a field stays an unparsed claim, never dropped.
    assert verdict(ev, "Some Pokémon:\n- Pikachu") == [("unparsed", "unknown")]
    # Prose after a field list closes it: this sentence isn't read as another weakness.
    claims = ev.claims("### Diglett: Weak to\n- Electric\n\nDiglett is fast.\n- Electric")
    assert [c.kind for c in claims] == ["matchup_relation", "unparsed", "unparsed"]
