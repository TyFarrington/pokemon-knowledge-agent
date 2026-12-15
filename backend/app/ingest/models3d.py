"""Animated 3D models (.glb) from the fan-made Pokémon 3D API (github.com/Pokemon-3D-api).

The index is fetched once and cached on disk like PokéAPI responses, so re-runs are offline and
deterministic. The models themselves stay on GitHub; only their URLs go into reference.db. Pokémon
3D assets are property of Nintendo/Creatures/GAME FREAK: personal, non-commercial use only.
"""

import hashlib
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

INDEX_URL = "https://pokemon-3d-api.onrender.com/v1/pokemon"
CACHE_FILE = Path(__file__).resolve().parents[2] / ".cache" / "pokemon3d" / "index.json"
AVAILABLE_FILE = CACHE_FILE.parent / "available.json"


def load_index(cache_file: Path = CACHE_FILE, timeout: float = 90.0) -> dict[int, dict[str, str]]:
    """Dex id -> {form name: model URL}. Empty (with a warning) if the API can't be reached and
    nothing is cached: 3D models are optional, ingestion still succeeds without them."""
    if not cache_file.exists():
        try:
            # The API is on a free host that sleeps; the first request can take ~30 s.
            response = httpx.get(INDEX_URL, timeout=timeout, follow_redirects=True)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            print(f"3D model index unavailable ({exc}); continuing without models", file=sys.stderr)
            return {}
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(response.text, encoding="utf-8")
    return parse_index(json.loads(cache_file.read_text(encoding="utf-8")))


# Shiny files whose *model* is broken but whose textures are the right shiny colours (found by
# eye). The viewer renders the regular model with the shiny file's textures instead.
BROKEN_SHINY: dict[int, str] = {
    1: "Bulbasaur: an unrigged rip whose vine whips stick straight up; textures are correct",
}


# Shiny rips posed wrong but coloured right, for models whose idle is baked here: the shiny is
# the posed regular model with the shiny file's textures swapped in at ingestion (a local file,
# so it also works offline). Checked by eye on the side-by-side review page.
RETEXTURE_SHINY: dict[int, str] = {
    182: "Bellossom: the shiny rip lies on its side (root turned 90 degrees)",
    144: "Articuno: the shiny rip has no skeleton (a still mesh), so it never moved",
}


# Shiny files that exist but can't be used at all (checked by eye on a contact sheet of every
# shiny model): the wrong form, or broken textures. They're dropped, like missing files.
UNUSABLE_SHINY: dict[int, str] = {
    40: "Wigglytuff: renders plain white, no eyes",
    52: "Meowth: the file is Alolan Meowth",
    132: "Ditto: no face texture",
    143: "Snorlax: glitched, rainbow-speckled textures",
}


def check_available(urls: list[str], cache_file: Path = AVAILABLE_FILE) -> set[str]:
    """Which model files actually exist. The index lists a few that don't (Perrserker, Mr. Rime:
    every form 404s). Checked once with HEAD requests, then cached so re-runs stay offline."""
    known: dict[str, bool] = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    missing = [u for u in urls if u not in known]

    def exists(url: str) -> tuple[str, bool | None]:
        try:
            return url, httpx.head(url, timeout=30, follow_redirects=True).status_code == 200
        except httpx.HTTPError:
            return url, None  # unknown: don't cache, assume available

    with ThreadPoolExecutor(max_workers=8) as pool:
        for url, ok in pool.map(exists, missing):
            if ok is not None:
                known[url] = ok
    if missing:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(known, indent=0, sort_keys=True))
    return {u for u in urls if known.get(u, True)}


def forms_for(
    index: dict[int, dict[str, str]], dex_id: int, available: set[str] | None = None
) -> dict[str, str]:
    """One Pokémon's model forms that exist. A broken shiny model becomes a texture source."""
    forms = {
        form: url
        for form, url in index.get(dex_id, {}).items()
        if available is None or url in available
    }
    if dex_id in UNUSABLE_SHINY:
        forms.pop("shiny", None)
    if dex_id in BROKEN_SHINY and "shiny" in forms:
        forms["shiny_textures"] = forms.pop("shiny")
    return forms


def parse_index(data: Any) -> dict[int, dict[str, str]]:
    items = data["pokemon"] if isinstance(data, dict) else data
    return {p["id"]: {f["formName"]: f["model"] for f in p.get("forms", [])} for p in items}


POSED_DIR = CACHE_FILE.parent / "posed"
# AI-generated models (generate3d.py), checked by eye. Committed, unlike the caches above: they
# can't be re-downloaded, and regenerating gives a different model.
GENERATED_DIR = Path(__file__).resolve().parents[2] / "assets" / "models"
# Rips without a skeleton, re-rigged in Blender: used in place of the download.
RIGGED_DIR = GENERATED_DIR.parent / "rigged"
POSED_URL = "/media/models/{dex_id}.glb"  # served by the API (app.main), relative to API_URL


def _served_url(name: str) -> str:
    """URL for a file in POSED_DIR, with a content fingerprint (?v=) so a rebuilt file gets a new
    URL: viewers cache models (and failed loads) by URL for the whole page session."""
    digest = hashlib.sha256((POSED_DIR / f"{name}.glb").read_bytes()).hexdigest()[:10]
    return f"{POSED_URL.format(dex_id=name)}?v={digest}"


# Models whose generic idle looked wrong in review: they keep procedural motion only.
IDLE_SKIP: set[int] = set()
# How a rig's "arm" bones move in the idle, by PokéAPI body shape: arms hang relaxed (T-poses
# lowered) and swing a little, wings flap softly, fins scull. Other shapes: a subtle sway.
LIMB_STYLES = {
    "upright": "arms",
    "humanoid": "arms",
    "arms": "arms",
    "wings": "wings",
    "bug-wings": "wings",
    "fish": "fins",
    "quadruped": "legs4",
    "armor": "legs4",  # crawlers: Paras, Parasect (crabs without a skeleton need re-rigging)
    "tentacles": "tentacles",  # Omanyte, Omastar, Tentacool, Tentacruel
}
STYLE_OVERRIDES = {
    52: "arms",  # Meowth stands upright, though its shape is "quadruped"
    123: "arms",  # Scyther's arm bones are its scythes, not its wings
    212: "arms",  # Scizor: claws lowered, like Scyther
    10: "worm",  # Caterpie: segmented body, no legs (its shape is "armor")
    13: "worm",  # Weedle
    98: "crab",  # Krabby: legs shuffle one by one, claws sway
    99: "crab",  # Kingler
}
# Animated models whose only clip is a trick, not an idle (a flip, a spin, a jump out of frame):
# the clip is kept as "Trick" and a generic idle becomes the default.
RENAME_CLIPS = {
    **dict.fromkeys((133, 134, 135, 136, 196, 197, 470, 471), "Trick"),  # the Eeveelutions
    212: "Attack",  # Scizor: its only clip is a claw attack
    25: "Thunderbolt",
    15: "Attack",  # Beedrill: its only clip is a stinger attack  # Pikachu: its only clip is Thunderbolt (a flip), not an idle
}
# Of those, rips whose bind pose is turned away while the trick's first frame faces front.
FIRST_FRAME_REST = {25, 136, 196, 197, 470}  # Pikachu, Flareon, Espeon, Umbreon, Leafeon
# Animated models with no idle among their clips (only special moves): add the generic idle and
# keep their clips playable as they are (Charizard's dizzy spin, Wigglytuff's sleep and run,
# Moltres' entrance: its "appearloop" only turns a helper node, so the body never moved).
ADD_IDLE = {6, 40, 146}
# Re-rigged models whose arms hang closer to their sides than rig.ARM_REST_BELOW (degrees).
# Round, swollen bodies (skinning pinches and folds them): arms lowered only a little, and half
# the motion everywhere, so they keep their original shape.
# Not Politoed (186) any more: it was here to hide arm weights bleeding into its body, which
# confining the arms fixed (re-rig), so its limbs move fully again.
GENTLE = {143, 238, 199, 113, 35, 173, 108, 463, 866}  # + generated (fused) meshes
# Politoed (186): lower than 40° its elbows press into its round belly.
ARM_REST: dict[int, float] = {
    106: 72.0,
    97: 72.0,
    126: 68.0,
    186: 40.0,
    **dict.fromkeys(GENTLE, 25.0),
}
# Tail chains with their own motion: "flow" (hair/fire waving side to side, Rapidash) or "fan"
# (many tails curled up and out, swaying in step so they never cross: Ninetales).
TAIL_STYLE: dict[int, str] = {
    78: "flow",
    38: "fan",
    60: "flow",
    863: "sweep",
}  # 60: Poliwag's flappy tail
# Less whole-body bob for four-legged models that looked like they were rocking.
CALM_BODY = {77, 78}  # Ponyta, Rapidash
# Short two-legged models that shuffle their feet in place.
# True: hip, knee and ankle step; "whole": the whole leg swings from the hip as one piece.
SHUFFLE_FEET: dict[int, bool | str] = {
    60: True,
    114: True,
    866: "whole",
}  # Poliwag, Tangela, Mr. Rime
# Bird wings (shape "wings") flap up and down with a smaller forward/back sweep ("up"); these
# flap up and down only.
FLAP: dict[int, str] = {
    142: "up_only",
    83: "",
    42: "bat",
    169: "bat",
}  # Aerodactyl; Farfetch'd holds its leek in a wing
# Four-legged steps made bigger (knee and hoof lift higher): Ponyta picks up its legs.
STEP_SCALE: dict[int, float] = {77: 2.2}
# Rips posed with the mouth hanging open: (lower jaw, upper jaw) bones closed in the rest pose.
CLOSE_JAW: dict[int, tuple[str, str]] = {83: ("lowerbeak", "upperbeak")}  # Farfetch'd
# A baby standing in front of its mother in the rip: model-space shift that puts it in the
# pouch (measured in Blender: pouch lip ~1.7 high, ~1.9 forward; the baby's hips were 2.04
# high, 3.11 forward), with its arms rested over the pouch's edge.
POUCH: dict[int, tuple[float, float, float]] = {}
# Game rigs re-posed by hand in Blender and saved to assets/rigged/ (the pose is their new rest
# pose; their own arm pose is kept): Kangaskhan's baby in the pouch (tools/blender/pouch.py
# --shift 0,0.24,-1.8 --tuck 75 --lean 12 --arms 60 --export).
POSED_IN_BLENDER = {115}
# Re-rigged mouths that open and close (degrees): Golbat's LowerJaw.
JAW: dict[int, float] = {
    42: -5.0
}  # Golbat: lower half slides up to close its open mouth (lever pivot far behind)
# Hinged shells that open and shut (degrees): Shellder's Lid.
LID: dict[int, float] = {90: -10.0}
# Arm and leg motion scaled up, so each limb visibly moves on its own (Perrserker).
LIMB_SCALE: dict[int, float] = {863: 3.0}
# See-through texture bands the games colour with a shader, painted to match their surroundings.
# Value: (materials, colour the game paints there, or None to blend in the surrounding colours).
FILL_ALPHA_BAND: dict[int, tuple[set[str], tuple[int, int, int] | None]] = {
    83: ({"Body"}, None),  # Farfetch'd: a blank strip on the neck; its design has no neck band
}
# Textures cut tightly on a black background (dark lines along every seam): padded.
PAD_TEXTURE: dict[int, set[str]] = {131: {"Body"}}  # Lapras
# Texture colours repainted (material, from RGB, to RGB): Farfetch'd's mouth lining, which sits
# beside its eyes once the bill is closed, painted head colour so the face reads solid.
RECOLOR: dict[int, tuple[str, "tuple[int, int, int] | str", tuple[int, int, int]]] = {
    83: ("Body", "reddish", (181, 163, 156)),
}  # Farfetch'd: the band around its eyes
# Long chains that flow like ribbons (rig._ribbon) instead of the usual soft whip: opt-in, so
# wing membranes, vines and whiskers elsewhere keep their own motion.
FLOWING = {700, 465}  # Sylveon's ribbons, Tangrowth's vine arms
# Chains that are rigid objects, not soft appendages: they move as one piece (by root bone).
STIFF_CHAINS: dict[int, frozenset[str]] = {
    9: frozenset({"lfeelera", "rfeelera"})
}  # Blastoise's cannons
# Wings built as bone chains (by root bone): they flap as one piece instead of rippling.
WING_CHAINS: dict[int, frozenset[str]] = {
    6: frozenset({"lfeeler1", "rfeeler1"}),  # Charizard
    169: frozenset({"lfeelerw1", "rfeelerw1"}),  # Crobat's lower wings
}
# Tongues that wave loose like a noodle in an S-curve (rig._wavy_tongue) instead of flopping.
TONGUE_STYLE: dict[int, str] = {186: "wavy"}  # Politoed
# Bones that are part of a wing's root beside its shoulder or arm: they flap with it instead of
# flicking on their own (by bone name).
WING_ROOTS: dict[int, frozenset[str]] = {
    145: frozenset({"lfeelere", "rfeelere"}),  # Zapdos: the upper wing spikes hang off the spine
}
# Arms kept exactly as the rip holds them (no relaxing): Magmortar's cannons point forward.
KEEP_ARM_POSE = {467, 242, 866, 863}  # Blissey: its little arms are part of its round shape
# Fire materials the rips keep only as greyscale masks (the games colour them with a shader):
# coloured at ingestion by rig.tint_flames. Found by scanning every model for grey textures.
FLAME_MATERIALS: dict[int, set[str]] = {
    6: {"Material_15", "Material_16"},  # Charizard's tail flame
    78: {"FireCoreA", "FireStenA"},  # Rapidash's mane and tail
    126: {"FireCoreA_mat", "FireStenA_mat"},  # Magmar's tail and back flames
}
# Unrigged models (no skeleton) whose parts can still move as whole meshes: keys are
# node indices or material names, "*" is every other part. Values are rig.NodeMotion fields.
NODE_IDLES: dict[int, dict[str, dict[str, float]]] = {
    92: {  # Gastly: the gas aura swells and turns around a floating body
        "4": {"bob": 0.04, "breathe": 0.10, "spin": 6.0},
        "5": {"bob": 0.04, "breathe": 0.08, "spin": -5.0, "phase": 1.0},
        "*": {"bob": 0.04},
    },
    # Koffing and Weezing: each gas puff (split into its own piece in Blender: tools/blender/
    # gas.py) billows on its own: swells and shrinks, turns and rocks, drifts, out of step.
    109: {
        **{
            f"Puff{k + 1}": {
                "bob": 0.05,
                "breathe": 0.18,
                "spin": 14.0,
                "tilt": 6.0,
                "period": (2.0, 3.0)[k % 2],
                "phase": 1.7 * k,
            }
            for k in range(4)
        },
        "*": {"bob": 0.04},
    },
    110: {
        **{
            f"Puff{k + 1}": {
                "bob": 0.05,
                "breathe": 0.2,
                "spin": 12.0,
                "tilt": 6.0,
                "period": (3.0, 2.0)[k % 2],
                "phase": 2.1 * k,
            }
            for k in range(2)
        },
        "body": {"bob": 0.035, "breathe": 0.03},
        "*": {"bob": 0.035},
    },
    865: {  # Sirfetch'd: cut into solid parts in Blender (tools/blender/regions.py)
        "Sword": {"tilt": 5.0, "period": 3.0},  # the leek sways at the shoulder
        "Shield": {
            "tilt": 4.0,
            "bob": 0.01,
            "period": 3.0,
            "phase": 1.5,
        },  # shield rocks, out of step
        "FootL": {"tilt": 3.0, "period": 2.0},
        "FootR": {"tilt": 3.0, "period": 2.0, "phase": 3.14},
        "Body": {"breathe": 0.012, "period": 3.0},
    },
    101: {"*": {"breathe": 0.015, "tilt": 3.0, "period": 3.5}},  # Electrode rocks like a ball
    140: {"*": {"breathe": 0.015, "tilt": 1.5, "period": 3.0}},  # Kabuto shifts under its shell
    82: {  # Magneton: the three bodies and their magnet sockets float together; magnets wobble
        **{n: {"bob": 0.03, "period": 3.0} for n in ("0", "1", "10", "19")},
        **{
            n: {"tilt": 6.0, "period": 2.5, "phase": 0.9 * k}
            for k, n in enumerate(("5", "9", "14", "18", "23", "27"))
        },
    },
    102: {  # Exeggcute: six eggs (split in Blender, tools/blender/split.py), each wobbling on its own
        f"Part{k + 1}": {"tilt": 4.0, "breathe": 0.01, "period": 1.8 + 0.25 * k, "phase": 1.3 * k}
        for k in range(6)
    },
}


def limb_style(dex_id: int, shape: str | None) -> str:
    return STYLE_OVERRIDES.get(dex_id) or LIMB_STYLES.get(shape or "", "default")


def build_posed(
    index: dict[int, dict[str, str]],
    dex_ids: list[int] | None = None,
    available: set[str] | None = None,
    shapes: dict[int, str | None] | None = None,
) -> dict[int, dict[str, str | None]]:
    """Write fixed copies of models (see rig.py) and return dex id -> {"regular": url, and
    "shiny": url, or None to drop a shiny that doesn't match}. Missing "shiny" keeps the original.
    Covers generated models, the posed snakes, and a generic idle for every rigged model in
    `dex_ids` that has no animation. Rebuilt every ingestion (cheap); downloads are cached.

    Idempotent: every file is rebuilt from its source, and the texture fixes at the end run once
    on the files this run wrote, never on files left from other runs (re-padding a file again
    and again had grown Lapras from 2 MB to 18 MB)."""
    from app.ingest import rig  # numpy/pygltflib only needed here

    # dex id -> form -> file name in POSED_DIR (None: drop the shiny); URLs are made at the end.
    served: dict[int, dict[str, str | None]] = {}
    # Generated models for Pokémon no 3D source has (no shiny version).
    for path in sorted(GENERATED_DIR.glob("*.glb")) if GENERATED_DIR.exists() else []:
        if path.stem.isdigit() and not (RIGGED_DIR / path.name).exists():  # rigged: idle below
            POSED_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, POSED_DIR / path.name)
            served[int(path.stem)] = {"regular": path.stem}
    for dex_id, snake in rig.SNAKES.items():
        forms = index.get(dex_id, {})
        original = _download(forms.get("regular"), f"{dex_id}.glb")
        if original is None:
            continue
        rig.pose_snake(original, POSED_DIR / f"{dex_id}.glb", snake)
        served[dex_id] = {"regular": str(dex_id)}
        shiny = _download(forms.get("shiny"), f"{dex_id}-shiny.glb")
        if shiny is not None and rig.swap_textures(
            POSED_DIR / f"{dex_id}.glb", shiny, POSED_DIR / f"{dex_id}-shiny.glb"
        ):
            served[dex_id]["shiny"] = f"{dex_id}-shiny"
        else:
            served[dex_id]["shiny"] = None  # the original shiny is an unposed pole
    idled = 0
    for dex_id in dex_ids or []:
        if dex_id in served or dex_id in IDLE_SKIP:
            continue
        forms = forms_for(index, dex_id, available)
        style = limb_style(dex_id, (shapes or {}).get(dex_id))
        original = _download(forms.get("regular"), f"{dex_id}.glb")
        posed = POSED_DIR / f"{dex_id}.glb"
        rerigged = RIGGED_DIR / f"{dex_id}.glb"
        if dex_id in NODE_IDLES:
            motions = {k: rig.NodeMotion(**v) for k, v in NODE_IDLES[dex_id].items()}
            bake = lambda src, dst, m=motions: rig.bake_node_idle(src, dst, m)
        else:
            options = {
                "style": style,
                "keep_as": RENAME_CLIPS.get(dex_id),
                "keep_clips": dex_id in ADD_IDLE,
                "first_frame_rest": dex_id in FIRST_FRAME_REST,
                "arm_rest": ARM_REST.get(dex_id, rig.ARM_REST_BELOW)
                if rerigged.exists() and style == "arms" and dex_id not in POSED_IN_BLENDER
                else None,
                "relax": dex_id not in KEEP_ARM_POSE,
                "flowing": dex_id in FLOWING,
                "stiff": STIFF_CHAINS.get(dex_id, frozenset()),
                "wings": WING_CHAINS.get(dex_id, frozenset()),
                "wing_roots": WING_ROOTS.get(dex_id, frozenset()),
                "tongue_style": TONGUE_STYLE.get(dex_id, ""),
                "gentle": dex_id in GENTLE,
                "tail_style": TAIL_STYLE.get(dex_id, ""),
                "calm": dex_id in CALM_BODY,
                "shuffle": SHUFFLE_FEET.get(dex_id, False),
                "flap": FLAP.get(dex_id, "up" if (shapes or {}).get(dex_id) == "wings" else ""),
                "step_scale": STEP_SCALE.get(dex_id, 1.0),
                "close_jaw": CLOSE_JAW.get(dex_id),
                "pouch": POUCH.get(dex_id),
                "jaw": JAW.get(dex_id, 0.0),
                "lid": LID.get(dex_id, 0.0),
                "limb_scale": LIMB_SCALE.get(dex_id, 1.0),
            }
            bake = lambda src, dst, o=options: rig.bake_idle(src, dst, **o)
        if rerigged.exists():
            original = rerigged
        if original is None or not bake(original, posed):
            continue
        served[dex_id] = {"regular": str(dex_id)}
        idled += 1
        if rerigged.exists() or dex_id in RETEXTURE_SHINY:
            # The shiny rip has no skeleton either, or is posed wrong: put its textures on the
            # posed regular model.
            shiny = _download(forms.get("shiny"), f"{dex_id}-shiny.glb")
            shiny_posed = POSED_DIR / f"{dex_id}-shiny.glb"
            if shiny is not None and rig.swap_textures(posed, shiny, shiny_posed):
                served[dex_id]["shiny"] = f"{dex_id}-shiny"
            continue
        # The shiny file is the same rig with other textures: give it the same idle.
        shiny = _download(forms.get("shiny"), f"{dex_id}-shiny.glb")
        shiny_posed = POSED_DIR / f"{dex_id}-shiny.glb"
        if shiny is not None and bake(shiny, shiny_posed):
            served[dex_id]["shiny"] = f"{dex_id}-shiny"
    if dex_ids:
        print(f"generic idle baked into {idled} rigged models", file=sys.stderr)
    for dex_id, materials in FLAME_MATERIALS.items():
        if dex_ids is not None and dex_id not in dex_ids:
            continue
        forms = forms_for(index, dex_id, available)
        urls = served.setdefault(dex_id, {})
        for form, name in (("regular", f"{dex_id}"), ("shiny", f"{dex_id}-shiny")):
            posed = POSED_DIR / f"{name}.glb"
            if form in urls:  # already a posed copy (or a dropped shiny)
                src = posed if urls[form] else None
            else:
                src = _download(forms.get(form), f"{name}.glb")
            POSED_DIR.mkdir(parents=True, exist_ok=True)
            if src is not None and rig.tint_flames(src, posed, materials):
                urls[form] = name
        if not urls:
            del served[dex_id]
    # Texture fixes, once per file written above: solid materials a rip marks as blended render
    # see-through (Farfetch'd's face); bands, colours and padding per FILL_ALPHA_BAND, RECOLOR
    # and PAD_TEXTURE.
    for dex_id, forms in served.items():
        for name in {n for n in forms.values() if n}:
            path = POSED_DIR / f"{name}.glb"
            rig.fix_alpha(path)
            if dex_id in FILL_ALPHA_BAND:
                rig.fill_alpha_band(path, *FILL_ALPHA_BAND[dex_id])
            if dex_id in RECOLOR:
                rig.recolor_texture(path, *RECOLOR[dex_id])
            if dex_id in PAD_TEXTURE:
                rig.pad_texture(path, PAD_TEXTURE[dex_id])
    # Fingerprinted only now, so a URL always names the finished file.
    return {
        dex_id: {form: _served_url(name) if name else None for form, name in forms.items()}
        for dex_id, forms in served.items()
    }


def _download(url: str | None, name: str) -> Path | None:
    """A model file, cached under .cache/pokemon3d/originals/. None if missing or unreachable."""
    if not url:
        return None
    path = CACHE_FILE.parent / "originals" / name
    if path.exists():
        return path
    try:
        response = httpx.get(url, timeout=60, follow_redirects=True)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        print(f"couldn't fetch {url} ({exc}); keeping the original model", file=sys.stderr)
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(response.content)
    return path
