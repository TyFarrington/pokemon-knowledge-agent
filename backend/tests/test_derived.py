"""Pure-function tests for derived relationships (no database)."""

from app.retrieval import derived as d

FIRE, WATER, GRASS, GROUND, FLYING, ELECTRIC = 1, 2, 3, 4, 5, 6

CHART = {
    (WATER, FIRE): 2.0,
    (WATER, GROUND): 2.0,
    (GRASS, WATER): 2.0,
    (GRASS, GROUND): 2.0,
    (GRASS, FLYING): 0.5,
    (ELECTRIC, WATER): 2.0,
    (ELECTRIC, FLYING): 2.0,
    (ELECTRIC, GROUND): 0.0,
    (GROUND, ELECTRIC): 2.0,
    (GROUND, FLYING): 0.0,
    (FIRE, GRASS): 2.0,
}


def _data() -> d.BattleData:
    data = d.BattleData(
        type_names={
            FIRE: "fire",
            WATER: "water",
            GRASS: "grass",
            GROUND: "ground",
            FLYING: "flying",
            ELECTRIC: "electric",
        },
        efficacy=CHART,
        names={1: "squirtle", 2: "pikachu", 3: "diglett", 4: "pidgey", 5: "quagsire"},
        chains={1: 10, 2: 20, 3: 30, 4: 40, 5: 50},
    )
    data.pokemon_types = {1: [WATER], 2: [ELECTRIC], 3: [GROUND], 4: [FLYING], 5: [WATER, GROUND]}
    data.stats = {
        1: d.StatLine(44, 48, 65, 50, 64, 43),
        2: d.StatLine(35, 55, 40, 50, 50, 90),
        3: d.StatLine(10, 55, 25, 35, 45, 95),
        4: d.StatLine(40, 45, 40, 35, 35, 56),
        5: d.StatLine(95, 85, 85, 65, 65, 35),
    }
    return data


def test_dual_type_multipliers_compound() -> None:
    profile = d.defensive_profile(_data(), 5)  # Water/Ground
    assert profile["grass"] == 4.0
    assert profile["electric"] == 0.0  # 2x (vs water) * 0x (vs ground)


def test_counters_prefer_safe_super_effective_attackers() -> None:
    ranked = d.counters(_data(), 2)  # vs Pikachu (Electric); nobody here has a learnset
    # Both Ground types hit 2x and are immune to Electric; Quagsire's bulk and Attack win the race.
    assert [c.pokemon_id for c in ranked] == [5, 3]
    assert all(c.offense.multiplier == 2.0 and c.threat.multiplier == 0.0 for c in ranked)
    assert all(c.offense.move is None and c.threat.damage_pct == 0.0 for c in ranked)


def test_counters_exclude_same_family() -> None:
    data = _data()
    data.chains[3] = data.chains[2]  # pretend Diglett is in Pikachu's family
    assert 3 not in [c.pokemon_id for c in d.counters(data, 2)]


def test_target_coverage_moves_count_against_counters() -> None:
    data = _data()
    data.pokemon_types[6] = [GROUND]  # Sandshrew: Ground, would hit Pikachu 2x
    data.names[6], data.chains[6] = "sandshrew", 60
    data.stats[6] = d.StatLine(50, 75, 85, 20, 30, 40)
    # Pikachu learns Grass Knot (Grass): 2x on Ground, so it threatens every Ground counter.
    data.attacks[2] = {
        ELECTRIC: d.Attack("thunderbolt", ELECTRIC, 90, "special", True),
        GRASS: d.Attack("grass-knot", GRASS, 80, "special", False),
    }
    ranked = {c.pokemon_id: c for c in d.counters(data, 2)}
    assert ranked[6].threat.move == "grass-knot" and ranked[6].threat.multiplier == 2.0
    # Quagsire (Water/Ground) is 4x weak to Grass: the threat shows it.
    assert ranked[5].threat.multiplier == 4.0 and ranked[5].threat.damage_pct > 0


def test_counters_pick_the_most_damaging_move_not_just_the_best_type() -> None:
    data = _data()
    data.attacks[3] = {  # Diglett vs Squirtle (Water): weak Grass coverage vs strong Ground STAB
        GRASS: d.Attack("absorb", GRASS, 20, "special", False),
        GROUND: d.Attack("earthquake", GROUND, 100, "physical", True),
    }
    hit = d.best_hit(data, 3, 1)
    assert hit.move == "earthquake" and hit.multiplier == 1.0  # 2x Absorb does less damage


def test_legendaries_are_left_out_unless_asked() -> None:
    data = _data()
    data.legendary = {5}
    assert 5 not in [c.pokemon_id for c in d.counters(data, 2)]
    assert 5 in [c.pokemon_id for c in d.counters(data, 2, include_legendary=True)]


def test_archetypes() -> None:
    assert d.archetypes(d.StatLine(10, 55, 25, 35, 45, 95)) == ["developing"]  # Diglett
    assert "hp-tank" in d.archetypes(d.StatLine(250, 5, 5, 35, 105, 50))
    assert "special-wall" in d.archetypes(d.StatLine(250, 5, 5, 35, 105, 50))
    assert d.archetypes(d.StatLine(40, 45, 40, 35, 35, 56)) == ["developing"]
    assert d.archetypes(d.StatLine(100, 100, 100, 100, 100, 100)) == ["all-rounder"]  # Mew
    alakazam = d.archetypes(d.StatLine(55, 50, 45, 135, 95, 120))
    assert set(alakazam) == {"special-sweeper", "speedster"}
    dugtrio = d.archetypes(d.StatLine(35, 100, 50, 50, 70, 120))
    assert set(dugtrio) == {"physical-sweeper", "glass-cannon", "speedster"}


def test_similar_stats_skips_family_and_self() -> None:
    data = _data()
    similar = [s.pokemon_id for s in d.similar_stats(data, 2, limit=4)]
    assert 2 not in similar
    data.chains[3] = data.chains[2]
    assert 3 not in [s.pokemon_id for s in d.similar_stats(data, 2, limit=4)]


def test_similar_stats_weighs_power_not_just_shape() -> None:
    data = _data()
    # Same spread as Pikachu at ~1.4x the power (Persian-like) vs. a near-identical weaker one.
    data.names |= {6: "big-twin", 7: "close-twin"}
    data.chains |= {6: 60, 7: 70}
    data.stats[6] = d.StatLine(49, 77, 56, 70, 70, 126)  # Pikachu x1.4: total 448
    data.stats[7] = d.StatLine(36, 54, 41, 50, 49, 88)  # total 318
    first, *_ = d.similar_stats(data, 2, limit=2)
    assert first.pokemon_id == 7 and first.power_label == "about as strong"
    big = next(s for s in d.similar_stats(data, 2, limit=6) if s.pokemon_id == 6)
    assert big.shape_label == "near-identical spread"
    assert big.power_label == "stronger by 128 base stat total"


def test_flat_spreads_only_match_flat_spreads() -> None:
    assert d._shape((100,) * 6, (48,) * 6) == 1.0  # Mew vs Ditto
    assert d._shape((100,) * 6, (35, 55, 40, 50, 50, 90)) == 0.0


def test_all_similar_pairs_are_undirected_and_unique() -> None:
    pairs = d.all_similar_pairs(_data(), per_pokemon=2)
    keys = [(a, b) for a, b, _ in pairs]
    assert all(a < b for a, b in keys)
    assert len(keys) == len(set(keys))


def test_equal_damage_goes_to_the_first_move_alphabetically() -> None:
    # Pikachu vs Pidgey: two neutral, non-STAB 90-power special moves deal the same damage. The
    # pick must not depend on the order the learnset came back from the database.
    zap = d.Attack("thunderbolt", ELECTRIC, 90, "special", False)
    burn = d.Attack("flamethrower", FIRE, 90, "special", False)
    picks = set()
    for order in ([zap, burn], [burn, zap]):
        data = _data()
        data.pokemon_types[2] = [GRASS]  # neither move gets the same-type bonus
        data.efficacy = {}  # and both are neutral
        data.attacks[2] = {a.type_id: a for a in order}
        picks.add(d.best_hit(data, 2, 4).move)
    assert picks == {"flamethrower"}
