"""Battle engine (pure, no database) and the battle API against the seeded test DB."""

import random

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.battle import engine
from app.battle.data import MoveInfo, Species, World
from app.db import get_session
from app.main import app
from app.retrieval.derived import StatLine

NORMAL, ELECTRIC, GROUND, WATER, FIRE = 1, 13, 5, 11, 10
WORLD = World(
    efficacy={
        (ELECTRIC, GROUND): 0.0,
        (ELECTRIC, WATER): 2.0,
        (GROUND, ELECTRIC): 2.0,
        (WATER, FIRE): 2.0,
    },
    type_names={
        NORMAL: "normal",
        ELECTRIC: "electric",
        GROUND: "ground",
        WATER: "water",
        FIRE: "fire",
    },
    type_ids={
        "normal": NORMAL,
        "electric": ELECTRIC,
        "ground": GROUND,
        "water": WATER,
        "fire": FIRE,
    },
)


def move(name: str, type_id: int, power: int | None = None, **kw) -> MoveInfo:
    return MoveInfo(
        name=name,
        type_id=type_id,
        type_name=WORLD.type_names[type_id],
        damage_class=kw.pop("damage_class", "special" if power else "status"),
        power=power,
        accuracy=kw.pop("accuracy", 100),
        pp=kw.pop("pp", 15),
        category=kw.pop("category", "damage" if power else None),
        **kw,
    )


THUNDERBOLT = move(
    "thunderbolt", ELECTRIC, 90, category="damage-ailment", ailment="paralysis", ailment_chance=10
)
EARTHQUAKE = move("earthquake", GROUND, 100, damage_class="physical")
THUNDER_WAVE = move("thunder-wave", ELECTRIC, accuracy=90, category="ailment", ailment="paralysis")
QUICK_ATTACK = move("quick-attack", NORMAL, 40, damage_class="physical", priority=1)
SURF = move("surf", WATER, 90)


def species(
    name: str, types: tuple[int, ...], base: tuple[int, ...], learnset: tuple[MoveInfo, ...]
) -> Species:
    return Species(
        id=hash(name) % 1000,
        name=name,
        type_ids=types,
        type_names=tuple(WORLD.type_names[t] for t in types),
        base=StatLine(*base),
        learnset=learnset,
    )


PIKACHU = species(
    "pikachu", (ELECTRIC,), (35, 55, 40, 50, 50, 90), (THUNDERBOLT, THUNDER_WAVE, QUICK_ATTACK)
)
DIGLETT = species("diglett", (GROUND,), (10, 55, 25, 35, 45, 95), (EARTHQUAKE,))
VAPOREON = species("vaporeon", (WATER,), (130, 65, 60, 110, 95, 65), (SURF,))


def fighter(
    side: int, s: Species, moves: list[MoveInfo], level: int = 50, ai: str = "smart"
) -> engine.Fighter:
    return engine.make_fighter(side, s, level, "trained", ai, moves)


def test_level_stats_follow_the_formula() -> None:
    stats = engine.level_stats(PIKACHU, 50, "trained")  # IV 31, EV 84 (21 stat points / 4)
    assert stats["hp"] == (2 * 35 + 31 + 21) * 50 // 100 + 60 == 121
    assert stats["speed"] == (2 * 90 + 31 + 21) * 50 // 100 + 5 == 121
    assert (
        engine.level_stats(PIKACHU, 50, "maxed")["speed"]
        > stats["speed"]
        > engine.level_stats(PIKACHU, 50, "wild")["speed"]
    )


def test_same_seed_same_battle_and_seeds_differ() -> None:
    a = engine.simulate(
        fighter(0, PIKACHU, [THUNDERBOLT]), fighter(1, VAPOREON, [SURF]), WORLD, seed=3
    )
    b = engine.simulate(
        fighter(0, PIKACHU, [THUNDERBOLT]), fighter(1, VAPOREON, [SURF]), WORLD, seed=3
    )
    assert a.events == b.events and a.winner == b.winner
    outcomes = {
        tuple(
            e["text"]
            for e in engine.simulate(
                fighter(0, PIKACHU, [THUNDERBOLT]), fighter(1, VAPOREON, [SURF]), WORLD, s
            ).events
        )
        for s in range(10)
    }
    assert len(outcomes) > 1  # random rolls, crits and paralysis vary with the seed


def test_type_immunity_and_ground_win() -> None:
    # A faster Pikachu gets to move: Thunderbolt can't touch a Ground type.
    fast = engine.simulate(
        fighter(0, PIKACHU, [THUNDERBOLT], level=60, ai="strongest"),
        fighter(1, DIGLETT, [EARTHQUAKE], level=30),
        WORLD,
        1,
    )
    assert any(e["type"] == "immune" and "doesn't affect Diglett" in e["text"] for e in fast.events)
    # At equal levels, Diglett outspeeds and wins with Earthquake.
    even = engine.simulate(
        fighter(0, PIKACHU, [THUNDERBOLT]), fighter(1, DIGLETT, [EARTHQUAKE]), WORLD, 1
    )
    assert even.winner == 1


def test_priority_moves_go_first_and_speed_decides_otherwise() -> None:
    battle = engine.Battle(
        fighter(0, PIKACHU, [QUICK_ATTACK]), fighter(1, DIGLETT, [EARTHQUAKE]), WORLD, 1
    )
    assert battle.order([QUICK_ATTACK, EARTHQUAKE]) == [0, 1]  # priority beats Diglett's speed
    assert battle.order([THUNDERBOLT, EARTHQUAKE]) == [1, 0]  # Diglett (95) outspeeds Pikachu (90)


def test_paralysis_halves_speed_and_electric_types_cant_be_paralyzed() -> None:
    battle = engine.Battle(
        fighter(0, PIKACHU, [THUNDER_WAVE]), fighter(1, VAPOREON, [SURF]), WORLD, 1
    )
    pikachu, vaporeon = battle.fighters
    speed = vaporeon.stat("speed")
    battle.inflict(pikachu, vaporeon, THUNDER_WAVE, always=True)
    assert vaporeon.status == "paralysis" and vaporeon.stat("speed") == speed / 2
    battle.inflict(vaporeon, pikachu, THUNDER_WAVE, always=True)
    assert pikachu.status is None


def test_thunder_wave_fails_on_ground_types() -> None:
    battle = engine.Battle(
        fighter(0, PIKACHU, [THUNDER_WAVE]), fighter(1, DIGLETT, [EARTHQUAKE]), WORLD, 1
    )
    battle.inflict(battle.fighters[0], battle.fighters[1], THUNDER_WAVE, always=True)
    assert battle.fighters[1].status is None and battle.events[-1]["type"] == "immune"


def test_damage_formula_with_stab_and_effectiveness() -> None:
    battle = engine.Battle(
        fighter(0, PIKACHU, [THUNDERBOLT]), fighter(1, VAPOREON, [SURF]), WORLD, 1
    )
    pikachu, vaporeon = battle.fighters
    battle.rng = random.Random(0)
    roll = random.Random(0).uniform(0.85, 1.0)
    damage = battle.damage(pikachu, vaporeon, THUNDERBOLT, crit=False, effectiveness=2.0)
    a, d = pikachu.stats["special_attack"], vaporeon.stats["special_defense"]
    expected = int(((2 * 50 / 5 + 2) * 90 * a / d / 50 + 2) * roll * 2.0 * 1.5)
    assert damage == expected


def test_recoil_double_ko_goes_to_the_attacker() -> None:
    double_edge = move("double-edge", NORMAL, 120, damage_class="physical", drain=-33)
    battle = engine.Battle(
        fighter(0, PIKACHU, [double_edge]), fighter(1, DIGLETT, [EARTHQUAKE]), WORLD, 1
    )
    pikachu, diglett = battle.fighters
    pikachu.hp, diglett.hp = 1, 1
    battle.damage_move(pikachu, diglett, double_edge, moved_first=True)
    result = battle.check_end()
    assert result is not None and result.winner == 0


def test_auto_moves_prefer_hits_that_land_and_skip_ohko() -> None:
    fissure = move("fissure", GROUND, None, accuracy=30, category="ohko", damage_class="physical")
    digger = species(
        "dugtrio", (GROUND,), (35, 100, 50, 50, 70, 120), (EARTHQUAKE, fissure, QUICK_ATTACK)
    )
    picked = engine.auto_moves(fighter(0, digger, []), fighter(1, PIKACHU, [THUNDERBOLT]), WORLD)
    assert picked[0] == EARTHQUAKE and fissure not in picked


def test_battle_api_round_trip(session: Session) -> None:
    app.dependency_overrides[get_session] = lambda: session
    try:
        client = TestClient(app)
        body = {
            "left": {"pokemon": "pikachu"},
            "right": {"pokemon": "diglett"},
            "seed": 5,
            "runs": 20,
        }
        first = client.post("/battle/simulate", json=body).json()
        again = client.post("/battle/simulate", json=body).json()
        assert first == again  # reproducible from its inputs, nothing stored
        assert [s["name"] for s in first["sides"]] == ["pikachu", "diglett"]
        assert first["sides"][0]["moves"][0]["name"] == "thunderbolt"
        assert (
            first["summary"]["runs"] == 20
            and sum(first["summary"]["wins"]) + first["summary"]["draws"] == 20
        )
        assert first["events"][0]["type"] == "start" and first["events"][-1]["type"] in (
            "win",
            "draw",
        )
        prepared = client.post("/battle/prepare", json=body).json()
        assert prepared["sides"][1]["stats"]["hp"] == first["sides"][1]["stats"]["hp"]
        missing = client.post("/battle/simulate", json={**body, "left": {"pokemon": "missingno"}})
        assert missing.status_code == 404

        # The free pre-fight read is the compare_matchup lookup, no LLM.
        predict = client.get(
            "/battle/predict", params={"pokemon": "pikachu", "opponent": "diglett"}
        )
        assert predict.status_code == 200
        assert predict.json()["opponent_best_hit"]["multiplier"] == 2  # Ground hits Electric
        miss = client.get("/battle/predict", params={"pokemon": "missingno", "opponent": "diglett"})
        assert miss.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_struggle_only_sides_are_flagged() -> None:
    from app.battle import service

    transform = move("transform", NORMAL)  # in the engine's not-simulated list
    ditto = species("ditto", (NORMAL,), (48, 48, 48, 48, 48, 48), (transform,))
    left = engine.make_fighter(0, ditto, 50, "trained", "smart", [])
    right = engine.make_fighter(1, PIKACHU, 50, "trained", "smart", [])
    left.moves = engine.auto_moves(left, right, WORLD)
    right.moves = engine.auto_moves(right, left, WORLD)
    assert [m.name for m in left.moves] == ["struggle"]
    (warning,) = service._warnings([left, right])
    assert warning.startswith("Ditto can only use Struggle") and "Transform" in warning
