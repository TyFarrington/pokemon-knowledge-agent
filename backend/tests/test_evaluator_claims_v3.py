"""claims-v3: numbered move lists, several Pokémon as one subject, flinch, and no
duplicate or list-number claims. Seeded test database (Bulbasaur line, Pikachu/Raichu, Diglett)."""

import pytest
from sqlalchemy.orm import Session

from app.evaluator import claims as claims_module
from app.evaluator.engine import Evaluator
from app.evaluator.facts import Facts


@pytest.fixture
def ev(session: Session) -> Evaluator:
    return Evaluator(Facts.from_reference(session))


def verdicts(ev: Evaluator, text: str) -> list[tuple[str, str | None, str]]:
    """(kind, subject, canonical status) for every claim in `text`."""
    return [
        (c.kind, c.subject, ev.judge(c, Facts(source="evidence"), False).status)
        for c in ev.claims(text)
    ]


def test_a_numbered_move_list_under_a_heading_is_checked_against_the_learnset(
    ev: Evaluator,
) -> None:
    text = (
        "## Recommended Moves for Pikachu:\n"
        "From its learnset, Pikachu should use:\n"
        "1. **Thunderbolt** (Electric-type) - its best move\n"
        "2. **Vine Whip** or **Dig** - coverage, though risky\n"
        "## Other picks:\n"
        "- **Bulbasaur** - The classic Grass/Poison type starter\n"
    )
    got = verdicts(ev, text)
    assert ("learns", "pikachu", "supported") in got  # Thunderbolt
    assert ("move_attr", "thunderbolt", "supported") in got  # (Electric-type)
    assert got.count(("learns", "pikachu", "contradicted")) == 2  # Vine Whip, Dig
    # The next heading closes the move list: Bulbasaur's line isn't read as Pikachu's move.
    assert ("types", "bulbasaur", "supported") in got
    assert all(subject != "pikachu" or kind != "learns" for kind, subject, _ in got[-1:])


def test_a_list_number_cut_off_by_the_splitter_is_not_a_claim(ev: Evaluator) -> None:
    got = verdicts(ev, "Facts:\n1. Pikachu is an Electric-type Pokémon.\n2. Raichu is Electric.")
    assert got == [("types", "pikachu", "supported"), ("types", "raichu", "supported")]


def test_several_pokemon_given_one_typing_are_checked_one_by_one(ev: Evaluator) -> None:
    assert verdicts(ev, "- **Pikachu/Raichu** - Electric types that love berries") == [
        ("types", "pikachu", "supported"),
        ("types", "raichu", "supported"),
    ]
    # One wrong member stands out instead of the whole line going unread.
    assert verdicts(ev, "- **Bulbasaur/Diglett** - Grass/Poison types of the forest") == [
        ("types", "bulbasaur", "supported"),
        ("types", "diglett", "contradicted"),
    ]
    assert verdicts(ev, "Pikachu and Raichu are both Electric types.") == [
        ("types", "pikachu", "supported"),
        ("types", "raichu", "supported"),
    ]


def test_flinch_claims_are_checked_against_the_moves_flinch_chance(ev: Evaluator) -> None:
    ev.canonical.moves["thunderbolt"]["flinch"] = False
    ev.canonical.moves["dig"]["flinch"] = True
    assert verdicts(ev, "Thunderbolt has a chance to make the target flinch.") == [
        ("move_attr", "thunderbolt", "contradicted")
    ]
    assert verdicts(ev, "Thunderbolt can't make the target flinch.") == [
        ("move_attr", "thunderbolt", "supported")
    ]
    assert verdicts(ev, "Dig has a 30% chance to make the target flinch.") == [
        ("move_attr", "dig", "supported")
    ]
    # No flinch data for a move: unknown, never a guess.
    ev.canonical.moves["vine-whip"]["flinch"] = None
    assert verdicts(ev, "Vine Whip can make the target flinch.") == [
        ("move_attr", "vine-whip", "unknown")
    ]


def test_the_same_claim_from_the_same_sentence_counts_once(
    ev: Evaluator, monkeypatch: pytest.MonkeyPatch
) -> None:
    extractor = ev.extractor
    original = claims_module.Extractor._sentence

    def twice(self, sentence, span, ctx, form=None):  # type: ignore[no-untyped-def]
        out = original(self, sentence, span, ctx, form)
        return out + out  # a clause read twice

    monkeypatch.setattr(claims_module.Extractor, "_sentence", twice)
    assert [(c.kind, c.subject) for c in extractor.extract("Pikachu is Electric-type.")] == [
        ("types", "pikachu")
    ]
