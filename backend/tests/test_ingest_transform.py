import json
import math

import pytest

from app.ingest import transform


def _species(name: str, ident: int) -> dict:
    return {"species": {"name": name, "url": f"https://pokeapi.co/api/v2/pokemon-species/{ident}/"}}


ZUBAT_CHAIN = {
    "chain": {
        **_species("zubat", 41),
        "evolves_to": [
            {
                **_species("golbat", 42),
                "evolution_details": [
                    {"trigger": {"name": "level-up"}, "min_level": 22, "item": None}
                ],
                "evolves_to": [
                    {
                        **_species("crobat", 169),
                        "evolution_details": [
                            {"trigger": {"name": "level-up"}, "min_level": None, "item": None}
                        ],
                        "evolves_to": [],
                    }
                ],
            }
        ],
    }
}


def test_id_from_url() -> None:
    assert transform.id_from_url("https://pokeapi.co/api/v2/type/10/") == 10


def test_clean_text_collapses_game_whitespace() -> None:
    assert transform.clean_text("A strange seed\fwas planted\non its back.") == (
        "A strange seed was planted on its back."
    )


def test_evolution_edges_drop_pokemon_outside_dataset() -> None:
    edges = transform.evolution_edges(ZUBAT_CHAIN, known_ids=set(range(1, 101)))
    assert edges == [
        {
            "from_pokemon_id": 41,
            "to_pokemon_id": 42,
            "trigger": "level-up",
            "min_level": 22,
            "item": None,
        }
    ]


def test_stats_row_requires_all_six_stats() -> None:
    pokemon = {"id": 1, "stats": [{"stat": {"name": "hp"}, "base_stat": 45}]}
    with pytest.raises(ValueError, match="missing stats"):
        transform.stats_row(pokemon)


def test_chain_species_ids_walks_whole_tree() -> None:
    assert transform.chain_species_ids(ZUBAT_CHAIN) == {41, 42, 169}


def test_friendship_and_held_item_evolutions() -> None:
    chain = {
        "chain": {
            **_species("onix", 95),
            "evolves_to": [
                {
                    **_species("steelix", 208),
                    "evolution_details": [
                        {"trigger": {"name": "trade"}, "held_item": {"name": "metal-coat"}}
                    ],
                    "evolves_to": [],
                },
                {
                    **_species("friend", 300),
                    "evolution_details": [{"trigger": {"name": "level-up"}, "min_happiness": 220}],
                    "evolves_to": [],
                },
            ],
        }
    }
    edges = transform.evolution_edges(chain, known_ids={95, 208, 300})
    assert [(e["trigger"], e["item"]) for e in edges] == [
        ("trade", "metal-coat"),
        ("friendship", None),
    ]


def test_prefers_item_condition_and_names_move_type_triggers() -> None:
    chain = {
        "chain": {
            **_species("eevee", 133),
            "evolves_to": [
                {
                    **_species("leafeon", 470),
                    "evolution_details": [
                        {"trigger": {"name": "level-up"}, "location": {"name": "eterna-forest"}},
                        {"trigger": {"name": "use-item"}, "item": {"name": "leaf-stone"}},
                    ],
                    "evolves_to": [],
                },
                {
                    **_species("sylveon", 700),
                    "evolution_details": [
                        {
                            "trigger": {"name": "level-up"},
                            "min_affection": 2,
                            "known_move_type": {"name": "fairy"},
                        }
                    ],
                    "evolves_to": [],
                },
            ],
        }
    }
    edges = transform.evolution_edges(chain, known_ids={133, 470, 700})
    assert [(e["trigger"], e["item"]) for e in edges] == [
        ("use-item", "leaf-stone"),
        ("knows-fairy-move", None),
    ]


def test_ability_row_keeps_short_and_full_english_effect() -> None:
    row = transform.ability_row(
        {
            "id": 9,
            "name": "static",
            "effect_entries": [
                {"language": {"name": "de"}, "short_effect": "x", "effect": "y"},
                {
                    "language": {"name": "en"},
                    "short_effect": "May paralyze on contact.",
                    "effect": "Whenever a move makes contact,\n30% chance to paralyze.",
                },
            ],
        }
    )
    assert row["short_effect"] == "May paralyze on contact."
    assert row["effect"] == "Whenever a move makes contact, 30% chance to paralyze."


def test_media_columns_pick_animated_home_gen1_and_cries() -> None:
    base = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon"
    raw = {
        "sprites": {
            "other": {
                "showdown": {
                    "front_default": f"{base}/other/showdown/25.gif",
                    "back_default": f"{base}/other/showdown/back/25.gif",
                    "front_shiny": None,
                },
                "home": {"front_default": f"{base}/other/home/25.png"},
            },
            "versions": {"generation-i": {"red-blue": {"front_default": f"{base}/gen1/25.png"}}},
        },
        "cries": {"latest": "https://x/latest/25.ogg", "legacy": None},
    }
    media = transform.media_columns(raw)
    assert media["sprite_back_animated"].endswith("/showdown/back/25.gif")
    assert media["sprite_front_animated_shiny"] is None
    assert media["sprite_gen1"].endswith("/gen1/25.png")  # falls back from front_transparent
    assert media["cry_url"] == "https://x/latest/25.ogg" and media["cry_legacy_url"] is None
    # A Pokémon without Red/Blue sprites or cries still yields every column.
    assert transform.media_columns({"sprites": {}})["sprite_gen1"] is None


def test_3d_index_maps_dex_ids_to_forms() -> None:
    from app.ingest import models3d

    index = models3d.parse_index(
        [
            {
                "id": 25,
                "forms": [
                    {"formName": "regular", "model": "r.glb"},
                    {"formName": "shiny", "model": "s.glb"},
                    {"formName": "gmax", "model": "g.glb"},
                ],
            }
        ]
    )
    assert transform.model_columns(index[25]) == {
        "model_3d_url": "r.glb",
        "model_3d_shiny_url": "s.glb",
        "model_3d_shiny_textures_url": None,
    }
    assert transform.model_columns(index.get(999, {})) == {
        "model_3d_url": None,
        "model_3d_shiny_url": None,
        "model_3d_shiny_textures_url": None,
    }


def test_broken_shiny_models_become_texture_sources() -> None:
    from app.ingest import models3d

    index = {
        1: {"regular": "r1.glb", "shiny": "s1.glb"},
        4: {"regular": "r4.glb", "shiny": "s4.glb"},
    }
    bulbasaur = transform.model_columns(models3d.forms_for(index, 1))
    assert bulbasaur["model_3d_shiny_url"] is None
    assert bulbasaur["model_3d_shiny_textures_url"] == "s1.glb"  # shiny = regular model + these
    charmander = transform.model_columns(models3d.forms_for(index, 4))
    assert charmander["model_3d_shiny_url"] == "s4.glb"
    assert charmander["model_3d_shiny_textures_url"] is None
    assert index[1]["shiny"] == "s1.glb"  # the cached index itself is untouched


def test_missing_model_files_are_dropped() -> None:
    from app.ingest import models3d

    index = {863: {"regular": "r863.glb", "shiny": "s863.glb"}, 4: {"regular": "r4.glb"}}
    assert models3d.forms_for(index, 863, available={"r4.glb"}) == {}
    assert models3d.forms_for(index, 4, available={"r4.glb"}) == {"regular": "r4.glb"}


def test_unusable_shiny_models_are_dropped() -> None:
    from app.ingest import models3d

    index = {52: {"regular": "r52.glb", "shiny": "s52.glb"}}
    assert models3d.forms_for(index, 52) == {"regular": "r52.glb"}


def test_snake_rig_poses_and_animates(tmp_path) -> None:
    """A tiny rigged snake: the fix bakes a coiled pose and adds a looping idle clip."""
    from pygltflib import GLTF2, Buffer, Node, Scene

    from app.ingest import rig

    names = ["Hips", *(f"Tail{i}" for i in range(1, 4)), "Spine1", "Spine2", "Spine3", "Head"]
    gltf = GLTF2(
        scenes=[Scene(nodes=[0])],
        nodes=[Node(name=n, rotation=[0.0, 0.0, 0.0, 1.0]) for n in names],
        buffers=[Buffer(byteLength=0)],
    )
    gltf.set_binary_blob(b"")
    src, dst = tmp_path / "snake.glb", tmp_path / "posed.glb"
    gltf.save_binary(str(src))
    snake = rig.SnakeRig(
        tail=("Hips", "Tail1", "Tail2", "Tail3"), spine=("Spine1", "Spine2", "Spine3"), head="Head"
    )
    rig.pose_snake(src, dst, snake)

    posed = GLTF2().load(str(dst))
    hips = next(n for n in posed.nodes if n.name == "Hips")
    assert abs(hips.rotation[1] - math.sin(math.pi / 4)) < 1e-6  # tail laid flat: 90° about Y
    (clip,) = posed.animations
    assert clip.name == "idle" and len(clip.channels) == len(snake.bones())
    times = posed.accessors[clip.samplers[0].input]
    assert times.max[0] == pytest.approx(snake.period * 3, abs=1 / rig.FPS)
    raw = dst.read_bytes()  # check the saved JSON: pygltflib reports a missing `min` as []
    header = json.loads(raw[20 : 20 + int.from_bytes(raw[12:16], "little")])
    rotations = header["accessors"][clip.samplers[0].output]
    assert "min" not in rotations and "max" not in rotations  # empty bounds are invalid glTF


def _learns(*entries: tuple[int, str, str, int]) -> dict:
    """A PokéAPI /pokemon payload with (move id, version group, method, level) entries."""
    return {
        "id": 999,
        "moves": [
            {
                "move": {"url": f"https://pokeapi.co/api/v2/move/{move_id}/"},
                "version_group_details": [
                    {
                        "version_group": {"name": group},
                        "move_learn_method": {"name": method},
                        "level_learned_at": level,
                    }
                ],
            }
            for move_id, group, method, level in entries
        ],
    }


def test_gen1_learnset_prefers_red_blue_yellow() -> None:
    rows, source = transform.gen1_learnset(
        _learns((33, "red-blue", "level-up", 1), (94, "gold-silver", "level-up", 30))
    )
    assert source == "red-blue-yellow" and [r["move_id"] for r in rows] == [33]


def test_later_pokemon_get_gen1_moves_from_their_first_games() -> None:
    # Espeon-like: Gold/Silver first; Psychic (94) and Swift (129) are Gen 1, Morning Sun (234)
    # isn't. Later games are ignored once the first games give four moves.
    first = [(m, "gold-silver", "level-up", 10) for m in (33, 39, 94, 129, 234)]
    rows, source = transform.gen1_learnset(_learns(*first, (63, "x-y", "machine", 0)))
    assert source == "gold-silver"
    assert sorted({r["move_id"] for r in rows}) == [33, 39, 94, 129]


def test_tiny_first_learnsets_fall_through_to_later_games() -> None:
    # Kleavor-like: Legends: Arceus gives two Gen 1 moves, Scarlet/Violet gives four.
    arceus = [(m, "legends-arceus", "level-up", 1) for m in (98, 14)]
    sv = [(m, "scarlet-violet", "level-up", 1) for m in (38, 157, 14, 36)]
    rows, source = transform.gen1_learnset(_learns(*arceus, *sv))
    assert source == "scarlet-violet" and len({r["move_id"] for r in rows}) == 4
    assert transform.gen1_learnset(_learns()) == ([], None)


def test_generic_idle_for_game_rigs(tmp_path) -> None:
    """A rigged, unanimated model gets an idle on the bones it recognises (prefixes and
    suffixes from the rips included), bending them across the axis they point along."""
    from pygltflib import GLTF2, Buffer, Node, Scene, Skin

    from app.ingest import rig

    names = ["004 Hips", "Spine1", "Head_9", "Tail1", "Tail2", "LEar", "LArm", "LThigh"]
    # Each bone's child sits along +Y, so Y is the length axis: waves must bend X or Z.
    nodes = [
        Node(name=n, rotation=[0.0, 0.0, 0.0, 1.0], translation=[0.0, 1.0, 0.0]) for n in names
    ]
    nodes[0].children = [1, 3, 7]
    nodes[1].children = [2, 5, 6]
    nodes[3].children = [4]
    gltf = GLTF2(
        scenes=[Scene(nodes=[0])],
        nodes=nodes,
        skins=[Skin(joints=list(range(len(names))))],
        buffers=[Buffer(byteLength=0)],
    )
    gltf.set_binary_blob(b"")
    src, dst = tmp_path / "rip.glb", tmp_path / "idle.glb"
    gltf.save_binary(str(src))

    assert rig.bake_idle(src, dst)
    baked = GLTF2().load(str(dst))
    (clip,) = baked.animations
    animated = {baked.nodes[c.target.node].name for c in clip.channels}
    assert animated == {"Spine1", "Head_9", "Tail1", "Tail2", "LEar", "LArm"}  # not hips or legs
    assert all("y" not in {w.axis for w in waves} for waves in rig.idle_waves(gltf).values())
    times = baked.accessors[clip.samplers[0].input]
    assert times.max[0] == pytest.approx(rig.IDLE_SECONDS, abs=1 / rig.FPS)

    # Already animated, or nothing recognisable: left alone.
    assert not rig.bake_idle(dst, tmp_path / "again.glb")
    bare = GLTF2(
        nodes=[Node(name="Body")], skins=[Skin(joints=[0])], buffers=[Buffer(byteLength=0)]
    )
    bare.set_binary_blob(b"")
    bare.save_binary(str(tmp_path / "bare.glb"))
    assert not rig.bake_idle(tmp_path / "bare.glb", tmp_path / "bare-idle.glb")


def test_bone_roles_read_go_rigs_and_wing_segments() -> None:
    """Moltres' Pokémon GO-style names and Articuno's numbered wing segments are recognised
    (both were missed, so those wings and limbs never moved)."""
    from app.ingest import rig

    assert rig.bone_role("L_UpperArm") == "arm"
    assert rig.bone_role("R_Calf") == "leg"
    assert rig.bone_role("PG_Neck") == "neck"
    assert rig.bone_role("LForeArm2") == "forearm"
    assert rig.bone_role("RHand1") == "hand"
    assert rig.bone_role("LShoulder") == "shoulder"
    assert rig.bone_role("Head_ex") is None


def _wing_rig(names: list[str], parents: dict[str, str]) -> "GLTF2":  # noqa: F821
    """A tiny rig facing +Z: each bone sits one unit out along X (left: +X) from its parent."""
    from pygltflib import GLTF2, Node, Scene, Skin

    nodes = [
        Node(name=n, rotation=[0.0, 0.0, 0.0, 1.0], translation=[0.0, 0.0, 0.0]) for n in names
    ]
    for child, par in parents.items():
        i, p = names.index(child), names.index(par)
        nodes[p].children = [*(nodes[p].children or []), i]
        nodes[i].translation = [1.0 if child.startswith("L") else -1.0, 0.0, 0.0]
    roots = [i for i, n in enumerate(names) if n not in parents]
    return GLTF2(
        scenes=[Scene(nodes=roots)], nodes=nodes, skins=[Skin(joints=list(range(len(names))))]
    )


def test_wing_segments_share_the_flap_and_second_arms_keep_out() -> None:
    """Articuno: LArm → LForeArm1 → LForeArm2 → LHand1 → LHand2 all flap, the two forearm
    segments sharing the forearm's swing. Machamp's second arm (LArm2 → LForeArm2 → LHand2)
    isn't a wing segment and stays out, as before."""
    from app.ingest import rig

    names = ["Spine1", "LArm", "LForeArm1", "LForeArm2", "LHand1", "LHand2", "LArm2", "LForeArmB2"]
    bird = _wing_rig(
        names[:6],
        {
            "LArm": "Spine1",
            "LForeArm1": "LArm",
            "LForeArm2": "LForeArm1",
            "LHand1": "LForeArm2",
            "LHand2": "LHand1",
        },
    )
    waves = rig.idle_waves(bird, "wings", flap="up")
    assert {bird.nodes[j].name for j in waves} >= {
        "LArm",
        "LForeArm1",
        "LForeArm2",
        "LHand1",
        "LHand2",
    }
    flap = lambda name: abs(waves[names.index(name)][0].amp)
    assert flap("LForeArm1") == pytest.approx(flap("LForeArm2"))
    assert flap("LForeArm1") + flap("LForeArm2") == pytest.approx(9.0)  # the forearm's swing, split

    four_arms = ["Spine1", "LArm", "LForeArm", "LHand", "LArm2", "LForeArm2", "LHand2"]
    machamp = _wing_rig(
        four_arms,
        {
            "LArm": "Spine1",
            "LForeArm": "LArm",
            "LHand": "LForeArm",
            "LArm2": "Spine1",
            "LForeArm2": "LArm2",
            "LHand2": "LForeArm2",
        },
    )
    moved = {machamp.nodes[j].name for j in rig.idle_waves(machamp, "arms")}
    assert {"LArm", "LForeArm", "LHand"} <= moved
    assert not {"LForeArm2", "LHand2"} & moved


def test_wing_without_arm_flaps_from_its_shoulder_and_wing_roots() -> None:
    """Zapdos: no arm bones; each wing hangs off LShoulder, and its upper spikes off LFeelerE
    (on the spine). Both flap together, each with the full swing, instead of a 1.5° flick."""
    from app.ingest import rig

    names = ["Spine", "LShoulder", "LFeelerE", "RShoulder", "RFeelerE"]
    zapdos = _wing_rig(names, {n: "Spine" for n in names[1:]})
    waves = rig.idle_waves(
        zapdos, "wings", flap="up", wing_roots=frozenset({"lfeelere", "rfeelere"})
    )
    for n in names[1:]:
        assert abs(waves[names.index(n)][0].amp) == pytest.approx(14.0), n
    # Without the table entry the spikes only flick (stiff, 1.5°); the shoulders still flap.
    plain = rig.idle_waves(zapdos, "wings", flap="up")
    assert abs(plain[names.index("LFeelerE")][0].amp) < 2.0
    assert abs(plain[names.index("LShoulder")][0].amp) == pytest.approx(14.0)


def test_chains_follow_every_branch_to_its_tip() -> None:
    """Sylveon's ribbons hang off one shared bone: each must come out as its own full chain
    (a regression once cut every branch to a single bone, so ribbons never whipped)."""
    from pygltflib import GLTF2, Node

    from app.ingest import rig

    # 0 FeelerF -> (1 H1 -> 2 H2 -> 3 H3) and (4 B1 -> 5 B2)
    nodes = [
        Node(name=n)
        for n in ("FeelerF", "LFeelerH1", "LFeelerH2", "LFeelerH3", "LFeelerB1", "LFeelerB2")
    ]
    nodes[0].children, nodes[1].children, nodes[2].children, nodes[4].children = (
        [1, 4],
        [2],
        [3],
        [5],
    )
    chains = rig._chains(GLTF2(nodes=nodes), list(range(6)))
    assert sorted(chains) == [[0], [1, 2, 3], [4, 5]]


def test_multi_heads_move_out_of_step_but_one_lettered_chain_is_not_enough() -> None:
    """Dugtrio's three bodies (SpineA1..HeadA, B, C) and Doduo's two necks (LNeck1..LHead,
    RNeck1..RHead) each get their own motion, without moving toward each other; Kangaskhan's single lettered chain (its baby) is
    left to _second_entity."""
    from pygltflib import GLTF2, Node, Scene

    from app.ingest import rig

    def rig_of(names: list[str]) -> GLTF2:
        return GLTF2(
            nodes=[Node(name=n) for n in names], scenes=[Scene(nodes=list(range(len(names))))]
        )

    dugtrio = rig_of(["SpineA1", "HeadA", "SpineB1", "HeadB", "SpineC1", "HeadC"])
    waves = rig._multi_heads(dugtrio, list(range(6)))
    assert set(waves) == set(range(6))
    # Leaning outward is in step (heads never close in on each other); turning is out of step.
    assert len({(waves[j][0].phase, waves[j][0].period) for j in (1, 3, 5)}) == 1
    assert len({waves[j][1].phase for j in (1, 3, 5)}) == 3
    doduo = rig_of(["LNeck1", "LNeck2", "LHead", "RNeck1", "RNeck2", "RHead"])
    assert set(rig._multi_heads(doduo, list(range(6)))) == set(range(6))
    kanga = rig_of(["Spine", "Head", "SpineB", "HeadB"])
    assert rig._multi_heads(kanga, [0, 1, 2, 3]) == {}


def test_node_idle_moves_unrigged_parts(tmp_path) -> None:
    """An unrigged model (no skeleton) still gets an idle by moving whole mesh parts: the part
    with the "smoke" material swells, everything floats."""
    import struct

    from pygltflib import (
        GLTF2,
        Accessor,
        Attributes,
        Buffer,
        BufferView,
        Material,
        Mesh,
        Node,
        Primitive,
        Scene,
    )

    from app.ingest import rig

    points = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 2, 0)
    gltf = GLTF2(
        scenes=[Scene(nodes=[0, 1])],
        nodes=[Node(name="body", mesh=0), Node(name="gas", mesh=1)],
        meshes=[
            Mesh(primitives=[Primitive(attributes=Attributes(POSITION=0), material=m)])
            for m in (0, 1)
        ],
        materials=[Material(name="body"), Material(name="smoke")],
        accessors=[
            Accessor(
                bufferView=0, componentType=5126, count=3, type="VEC3", min=[0, 0, 0], max=[1, 2, 0]
            )
        ],
        bufferViews=[BufferView(buffer=0, byteOffset=0, byteLength=len(points))],
        buffers=[Buffer(byteLength=len(points))],
    )
    gltf.set_binary_blob(points)
    src, dst = tmp_path / "gas.glb", tmp_path / "gas-idle.glb"
    gltf.save_binary(str(src))
    motions = {"smoke": rig.NodeMotion(bob=0.05, breathe=0.1), "*": rig.NodeMotion(bob=0.05)}
    assert rig.bake_node_idle(src, dst, motions)
    (clip,) = GLTF2().load(str(dst)).animations
    targets = {(c.target.node, c.target.path) for c in clip.channels}
    assert targets == {(0, "translation"), (1, "translation"), (1, "scale")}
    assert not rig.bake_node_idle(dst, tmp_path / "again.glb", motions)  # already animated


def test_3d_texture_fixes_run_once_on_this_runs_files(tmp_path, monkeypatch) -> None:
    # Re-running the fixes on files from earlier runs grew Lapras from 2 MB to 18 MB (each
    # padding pass appended another copy of its texture). Only files this run wrote are fixed,
    # once each, and each URL fingerprints the finished file.
    import hashlib

    from app.ingest import models3d, rig

    generated, posed = tmp_path / "generated", tmp_path / "posed"
    generated.mkdir()
    posed.mkdir()
    (generated / "999.glb").write_bytes(b"generated model")
    (posed / "131.glb").write_bytes(b"approved Lapras from an earlier run")
    monkeypatch.setattr(models3d, "GENERATED_DIR", generated)
    monkeypatch.setattr(models3d, "RIGGED_DIR", tmp_path / "rigged")
    monkeypatch.setattr(models3d, "POSED_DIR", posed)
    monkeypatch.setattr(models3d, "PAD_TEXTURE", {999: {"Body"}, 131: {"Body"}})
    monkeypatch.setattr(models3d, "FLAME_MATERIALS", {})
    monkeypatch.setattr(rig, "SNAKES", {})
    calls: list[tuple[str, str]] = []

    def fix(name: str):
        def apply(path, *_):
            calls.append((name, path.name))
            path.write_bytes(path.read_bytes() + f" +{name}".encode())
            return 1

        return apply

    monkeypatch.setattr(rig, "fix_alpha", fix("alpha"))
    monkeypatch.setattr(rig, "pad_texture", fix("pad"))

    served = models3d.build_posed({}, dex_ids=[])
    assert calls == [("alpha", "999.glb"), ("pad", "999.glb")]
    assert (posed / "131.glb").read_bytes() == b"approved Lapras from an earlier run"
    finished = hashlib.sha256((posed / "999.glb").read_bytes()).hexdigest()[:10]
    assert served == {999: {"regular": f"/media/models/999.glb?v={finished}"}}
