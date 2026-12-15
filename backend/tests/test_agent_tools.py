import json

from sqlalchemy.orm import Session

from app.agent import tools


def test_specs_are_valid_function_schemas() -> None:
    specs = tools.tool_specs()
    names = [s["function"]["name"] for s in specs]
    assert len(names) == len(set(names))
    for spec in specs:
        params = spec["function"]["parameters"]
        assert params["type"] == "object"
        assert "title" not in json.dumps(params)


def test_every_tool_has_a_capability() -> None:
    assert {t.capability for t in tools.TOOLS} <= {"structured", "graph", "semantic"}


def test_get_pokemon_returns_entities(session: Session) -> None:
    result = tools.execute(session, "get_pokemon", '{"pokemon": "Pikachu"}')
    assert result.ok and result.entities == ["pokemon:25"]
    assert result.content["matchups"]["weak_to"] == {"ground": 2.0}
    assert "artwork_url" not in result.content


def test_get_pokemon_is_complete_in_one_call(session: Session) -> None:
    from app.models import Ability

    session.get(Ability, 9).effect = "Contact has a 30% chance to paralyze the attacker."
    session.flush()
    c = tools.execute(session, "get_pokemon", {"pokemon": "pikachu"}).content

    (static,) = c["abilities"]
    assert static["effect"].startswith("Contact has a 30%") and "short_effect" not in static
    # The whole family with how each stage evolves, so no get_evolution_chain call is needed.
    family = c["evolution_family"]
    assert [p["name"] for p in family["pokemon"]] == ["pikachu", "raichu"]
    assert family["steps"][0]["item"] == "thunder-stone"
    # Every move as a table row with accuracy and PP; effects keyed by move name.
    moves = c["moves"]
    assert list(moves["columns"]) == list(tools.MOVE_COLUMNS)
    (row,) = moves["rows"]
    assert dict(zip(moves["columns"], row, strict=True)) == {
        "name": "thunderbolt",
        "type": "electric",
        "class": "special",
        "power": 90,
        "accuracy": None,
        "pp": None,
        "method": "machine",
        "level": None,
    }
    assert "evolves_to" not in c and "counters_note" in c
    assert "media" not in c  # presentation URLs are noise for the model


def test_search_accepts_dict_arguments(session: Session) -> None:
    result = tools.execute(
        session, "search_pokemon", {"types": ["electric"], "sort_by": "speed", "limit": 1}
    )
    assert result.ok and [p["name"] for p in result.content["pokemon"]] == ["raichu"]


def test_get_entity_kinds(session: Session) -> None:
    move = tools.execute(session, "get_entity", {"kind": "move", "name": "Thunderbolt"})
    assert move.ok and move.entities[0] == "move:thunderbolt"
    role = tools.execute(session, "get_entity", {"kind": "archetype", "name": "developing"})
    assert role.ok and "pokemon:50" in role.entities


def test_counters_and_effectiveness(session: Session) -> None:
    counters = tools.execute(session, "get_counters", {"pokemon": "pikachu"})
    assert [c["name"] for c in counters.content["counters"]] == ["diglett"]
    eff = tools.execute(
        session, "type_effectiveness", {"attacking_type": "electric", "defending_types": ["ground"]}
    )
    assert eff.content["multiplier"] == 0.0


def test_graph_neighborhood_is_compact(session: Session) -> None:
    result = tools.execute(
        session,
        "graph_neighborhood",
        {"entity": "pikachu", "relationships": ["evolves_to"]},
    )
    assert result.ok and result.content["focus"] == "pokemon:25"
    assert result.content["edges"] == [
        {
            "source": "pokemon:25",
            "kind": "evolves_to",
            "target": "pokemon:26",
            "trigger": "use-item",
            "min_level": None,
            "item": "thunder-stone",
        }
    ]


def test_bad_calls_become_correctable_errors(session: Session) -> None:
    unknown = tools.execute(session, "drop_tables", "{}")
    assert not unknown.ok and "Unknown tool" in unknown.content
    invalid = tools.execute(session, "search_pokemon", '{"limit": 999}')
    assert not invalid.ok and "Invalid arguments" in invalid.content
    garbled = tools.execute(session, "get_pokemon", "{not json")
    assert not garbled.ok
    missing = tools.execute(session, "get_pokemon", {"pokemon": "missingno"})
    assert not missing.ok and "missingno" in missing.for_model()


def test_compare_matchup_reports_both_sides(session: Session) -> None:
    result = tools.execute(
        session, "compare_matchup", {"pokemon": "diglett", "opponent": "pikachu"}
    )
    assert result.ok and result.entities == ["pokemon:50", "pokemon:25"]
    c = result.content
    assert c["pokemon_best_hit"]["move"] == "dig" and c["pokemon_best_hit"]["multiplier"] == 2.0
    assert c["pokemon_best_hit"]["hits_to_ko"] >= 1
    # Pikachu's Thunderbolt can't touch Diglett.
    assert c["opponent_best_hit"]["move"] == "thunderbolt"
    assert (
        c["opponent_best_hit"]["damage_pct"] == 0.0 and c["opponent_best_hit"]["hits_to_ko"] is None
    )
    assert c["opponent_stab_vs_pokemon"] == {"electric": 0.0}
    assert c["pokemon_speed"] == 95 and c["opponent_speed"] == 90

    missing = tools.execute(
        session, "compare_matchup", {"pokemon": "diglett", "opponent": "pikachuu"}
    )
    assert not missing.ok and "pikachuu" in missing.content and "pikachu" in missing.content


def test_simulate_battle_runs_the_engine(session: Session) -> None:
    args = {"pokemon": "pikachu", "opponent": "diglett", "runs": 20, "seed": 3}
    result = tools.execute(session, "simulate_battle", args)
    assert result.ok and result.entities == ["pokemon:25", "pokemon:50"]
    c = result.content
    rates = c["result"]["win_rate_pct"]
    # Diglett is immune to Thunderbolt, Pikachu's only move; Dig is super effective.
    assert rates["diglett"] > rates["pikachu"]
    assert rates["diglett"] + rates["pikachu"] + 100 * c["result"]["draws"] / 20 == 100
    sample = c["sample_battle"]
    assert (
        sample["seed"] == 3
        and sample["log"]
        and all(line.startswith("T") for line in sample["log"])
    )
    if sample["winner"] == "diglett":
        assert sample["ko_move"] == "dig" and 0 < sample["winner_hp_left_pct"] <= 100
    assert c["watch_url"] == "/battle?left=25&right=50&llv=50&rlv=50&seed=3"
    assert [s["moves_chosen_by"] for s in c["sides"]] == ["engine (best four it learns)"] * 2
    # Reproducible from its inputs, like the Battle tab.
    assert tools.execute(session, "simulate_battle", args).content == c


def test_simulate_battle_levels_moves_and_missing_names(session: Session) -> None:
    result = tools.execute(
        session,
        "simulate_battle",
        {
            "pokemon": "Diglett",
            "opponent": "pikachu",
            "level": 30,
            "opponent_level": 70,
            "moves": ["Dig", "Surf"],
        },
    )
    assert result.ok
    c = result.content
    assert [s["level"] for s in c["sides"]] == [30, 70]
    assert c["sides"][0]["moves"] == ["dig"] and c["sides"][0]["moves_chosen_by"] == "user"
    assert c["ignored_moves"] == {"diglett": ["surf"]}  # Diglett can't learn Surf here
    assert c["watch_url"].endswith("llv=30&rlv=70&seed=1&lmv=dig")

    missing = tools.execute(
        session, "simulate_battle", {"pokemon": "pikachuu", "opponent": "diglett"}
    )
    assert not missing.ok and "pikachu" in missing.content

    bad = tools.execute(
        session, "simulate_battle", {"pokemon": "pikachu", "opponent": "diglett", "runs": 5000}
    )
    assert not bad.ok and "runs" in bad.content


def test_tool_catalog_lists_every_agent_tool_for_the_settings_panel() -> None:
    from fastapi.testclient import TestClient

    from app.agent.tools import TOOLS
    from app.main import app

    body = TestClient(app).get("/agent/tools").json()
    assert [t["name"] for t in body] == [t.name for t in TOOLS]
    gengar = next(t for t in body if t["name"] == "get_pokemon")
    assert gengar["capability"] == "structured" and gengar["parameters"] == ["pokemon"]
    assert all(t["description"] for t in body)
