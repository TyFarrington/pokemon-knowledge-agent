"""Pure PokéAPI JSON -> row-dict transforms. No I/O, so they are unit-testable with fixtures."""

import re
from typing import Any

STAT_COLUMNS = {
    "hp": "hp",
    "attack": "attack",
    "defense": "defense",
    "special-attack": "special_attack",
    "special-defense": "special_defense",
    "speed": "speed",
}


def id_from_url(url: str) -> int:
    """PokéAPI resource URLs end in /<id>/."""
    return int(url.rstrip("/").rsplit("/", 1)[-1])


def _english(entries: list[dict[str, Any]], key: str) -> str | None:
    for entry in entries:
        if entry["language"]["name"] == "en":
            return entry[key]
    return None


def clean_text(value: str | None) -> str | None:
    """Flavor text contains form feeds/newlines from the original game text boxes."""
    if value is None:
        return None
    return re.sub(r"\s+", " ", value).strip()


def pokemon_row(pokemon: dict[str, Any], species: dict[str, Any]) -> dict[str, Any]:
    artwork = pokemon["sprites"].get("other", {}).get("official-artwork", {})
    chain = species.get("evolution_chain")
    return {
        "id": pokemon["id"],
        "name": pokemon["name"],
        "genus": _english(species["genera"], "genus"),
        "flavor_text": clean_text(_english(species["flavor_text_entries"], "flavor_text")),
        "height_dm": pokemon["height"],
        "weight_hg": pokemon["weight"],
        "evolution_chain_id": id_from_url(chain["url"]) if chain else None,
        "artwork_url": artwork.get("front_default"),
        "source_url": f"https://pokeapi.co/api/v2/pokemon/{pokemon['id']}/",
        "color": _name(species.get("color")),
        "shape": _name(species.get("shape")),
        "habitat": _name(species.get("habitat")),
        "growth_rate": _name(species.get("growth_rate")),
        "capture_rate": species.get("capture_rate"),
        "base_happiness": species.get("base_happiness"),
        "is_legendary": bool(species.get("is_legendary")),
        "is_mythical": bool(species.get("is_mythical")),
        **media_columns(pokemon),
    }


def media_columns(pokemon: dict[str, Any]) -> dict[str, str | None]:
    """Sprite and cry URLs from a PokéAPI /pokemon response (3D models are added separately)."""
    sprites = pokemon.get("sprites", {})
    other = sprites.get("other", {})
    showdown = other.get("showdown", {})
    home = other.get("home", {})
    gen1 = sprites.get("versions", {}).get("generation-i", {}).get("red-blue", {})
    cries = pokemon.get("cries") or {}
    return {
        "sprite_front_animated": showdown.get("front_default"),
        "sprite_back_animated": showdown.get("back_default"),
        "sprite_front_animated_shiny": showdown.get("front_shiny"),
        "sprite_back_animated_shiny": showdown.get("back_shiny"),
        "sprite_home": home.get("front_default"),
        "sprite_home_shiny": home.get("front_shiny"),
        "sprite_gen1": gen1.get("front_transparent") or gen1.get("front_default"),
        "cry_url": cries.get("latest"),
        "cry_legacy_url": cries.get("legacy"),
    }


def model_columns(models: dict[str, str]) -> dict[str, str | None]:
    """3D model URLs for one Pokémon from the Pokémon 3D API index ({form name: url})."""
    return {
        "model_3d_url": models.get("regular"),
        "model_3d_shiny_url": models.get("shiny"),
        # Shiny drawn as the regular model with this file's textures (its own model is broken).
        "model_3d_shiny_textures_url": models.get("shiny_textures"),
    }


def _name(ref: dict[str, Any] | None) -> str | None:
    return ref["name"] if ref else None


def egg_group_rows(species: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"id": id_from_url(g["url"]), "name": g["name"]} for g in species["egg_groups"]]


def type_rows(pokemon: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "pokemon_id": pokemon["id"],
            "slot": t["slot"],
            "type_id": id_from_url(t["type"]["url"]),
            "type_name": t["type"]["name"],
        }
        for t in pokemon["types"]
    ]


def ability_rows(pokemon: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "pokemon_id": pokemon["id"],
            "ability_id": id_from_url(a["ability"]["url"]),
            "slot": a["slot"],
            "is_hidden": a["is_hidden"],
        }
        for a in pokemon["abilities"]
    ]


def stats_row(pokemon: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = {"pokemon_id": pokemon["id"]}
    for s in pokemon["stats"]:
        column = STAT_COLUMNS.get(s["stat"]["name"])
        if column:
            row[column] = s["base_stat"]
    missing = set(STAT_COLUMNS.values()) - row.keys()
    if missing:
        raise ValueError(f"Pokémon {pokemon['id']} missing stats: {sorted(missing)}")
    return row


def ability_row(ability: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": ability["id"],
        "name": ability["name"],
        "short_effect": clean_text(_english(ability["effect_entries"], "short_effect")),
        "effect": clean_text(_english(ability["effect_entries"], "effect")),
    }


def _pick_detail(details: list[dict[str, Any]]) -> dict[str, Any]:
    """PokéAPI lists one evolution condition per game era; prefer the item-based one
    (Leafeon: Leaf Stone) over older location-based ones, else the first."""
    if not details:
        return {}
    return next((d for d in details if d.get("item")), details[0])


def _trigger(detail: dict[str, Any]) -> str | None:
    """PokéAPI's trigger, made specific where it hides the real condition."""
    trigger = (detail.get("trigger") or {}).get("name")
    if trigger != "level-up":
        return trigger
    if detail.get("known_move_type"):
        return f"knows-{detail['known_move_type']['name']}-move"
    if detail.get("min_happiness") or detail.get("min_affection"):
        return "friendship"
    if detail.get("location"):
        return "special-location"
    return trigger


def evolution_edges(chain: dict[str, Any], known_ids: set[int]) -> list[dict[str, Any]]:
    """Walk an evolution-chain tree into directed edges.

    Only edges whose BOTH endpoints are in `known_ids` are kept: the FK constraints require
    it, and the MVP graph only contains ingested Pokémon (e.g. Golbat -> Crobat #169 is dropped).
    """
    edges: list[dict[str, Any]] = []

    def walk(node: dict[str, Any]) -> None:
        from_id = id_from_url(node["species"]["url"])
        for child in node["evolves_to"]:
            to_id = id_from_url(child["species"]["url"])
            if from_id in known_ids and to_id in known_ids:
                detail = _pick_detail(child["evolution_details"])
                edges.append(
                    {
                        "from_pokemon_id": from_id,
                        "to_pokemon_id": to_id,
                        "trigger": _trigger(detail),
                        "min_level": detail.get("min_level"),
                        # Item used (Thunder Stone) or held during the trade (Metal Coat).
                        "item": (detail.get("item") or detail.get("held_item") or {}).get("name"),
                    }
                )
            walk(child)

    walk(chain["chain"])
    return edges


# PokéAPI damage_relations key -> multiplier when THIS type attacks.
_ATTACK_RELATIONS = {"double_damage_to": 2.0, "half_damage_to": 0.5, "no_damage_to": 0.0}


def efficacy_rows(type_: dict[str, Any]) -> list[dict[str, Any]]:
    """Attacking-side matchups for one type (the defending side is covered by other types)."""
    return [
        {
            "attacking_type_id": type_["id"],
            "defending_type_id": id_from_url(target["url"]),
            "multiplier": multiplier,
        }
        for key, multiplier in _ATTACK_RELATIONS.items()
        for target in type_["damage_relations"][key]
    ]


def move_row(move: dict[str, Any]) -> dict[str, Any]:
    effect = clean_text(_english(move["effect_entries"], "short_effect"))
    if effect and move.get("effect_chance") is not None:
        effect = effect.replace("$effect_chance", str(move["effect_chance"]))
    return {
        "id": move["id"],
        "name": move["name"],
        "type_id": id_from_url(move["type"]["url"]),
        "damage_class": move["damage_class"]["name"],
        "power": move["power"],
        "accuracy": move["accuracy"],
        "pp": move["pp"],
        "short_effect": effect,
        **move_mechanics(move),
    }


def move_mechanics(move: dict[str, Any]) -> dict[str, Any]:
    """Battle mechanics from a PokéAPI /move response (its `meta` block, priority, target)."""
    meta = move.get("meta") or {}
    ailment = _name(meta.get("ailment"))
    return {
        "priority": move.get("priority") or 0,
        "target": _name(move.get("target")),
        "effect_category": _name(meta.get("category")),
        "ailment": None if ailment in (None, "none") else ailment,
        **{
            key: meta.get(key)
            for key in (
                "ailment_chance",
                "flinch_chance",
                "crit_rate",
                "drain",
                "healing",
                "min_hits",
                "max_hits",
                "min_turns",
                "max_turns",
                "stat_chance",
            )
        },
        "stat_changes": [
            {"stat": c["stat"]["name"], "change": c["change"]} for c in move.get("stat_changes", [])
        ],
    }


def learnset_rows(pokemon: dict[str, Any], version_groups: set[str]) -> list[dict[str, Any]]:
    """One row per (move, learn method) within `version_groups`; keeps the lowest level."""
    rows: dict[tuple[int, str], dict[str, Any]] = {}
    for entry in pokemon["moves"]:
        move_id = id_from_url(entry["move"]["url"])
        for detail in entry["version_group_details"]:
            if detail["version_group"]["name"] not in version_groups:
                continue
            method = detail["move_learn_method"]["name"]
            level = detail["level_learned_at"] or None
            key = (move_id, method)
            current = rows.get(key)
            if current is None or (level is not None and (current["level"] or 99) > level):
                rows[key] = {
                    "pokemon_id": pokemon["id"],
                    "move_id": move_id,
                    "method": method,
                    "level": level,
                }
    return sorted(rows.values(), key=lambda r: (r["method"], r["level"] or 0, r["move_id"]))


GEN1_SOURCE = "red-blue-yellow"
GEN1_VERSION_GROUPS = {"red-blue", "yellow"}
# PokéAPI numbers moves in release order: 1-165 are the Gen 1 moves (165 is Struggle).
LAST_GEN1_MOVE_ID = 165
# Release order, for finding a Pokémon's first games. Unknown (newer) groups sort last.
VERSION_GROUP_ORDER = (
    "red-blue",
    "yellow",
    "gold-silver",
    "crystal",
    "ruby-sapphire",
    "emerald",
    "firered-leafgreen",
    "colosseum",
    "xd",
    "diamond-pearl",
    "platinum",
    "heartgold-soulsilver",
    "black-white",
    "black-2-white-2",
    "x-y",
    "omega-ruby-alpha-sapphire",
    "sun-moon",
    "ultra-sun-ultra-moon",
    "lets-go-pikachu-lets-go-eevee",
    "sword-shield",
    "brilliant-diamond-and-shining-pearl",
    "legends-arceus",
    "scarlet-violet",
)
MIN_FALLBACK_MOVES = 4  # a fallback learnset smaller than this tries the next games


def gen1_learnset(pokemon: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    """The Pokémon's Red/Blue/Yellow learnset. A family member that isn't in those games
    (Espeon, Scizor, Annihilape…) gets the Gen 1 moves it learns in its first games instead,
    moving on to later games while that leaves fewer than four moves (Legends: Arceus has tiny
    learnsets). Returns the rows and their source version group (None: no moves anywhere)."""
    rows = learnset_rows(pokemon, GEN1_VERSION_GROUPS)
    if rows:
        return rows, GEN1_SOURCE
    groups = {
        d["version_group"]["name"] for e in pokemon["moves"] for d in e["version_group_details"]
    }
    rank = {g: i for i, g in enumerate(VERSION_GROUP_ORDER)}
    best: tuple[list[dict[str, Any]], str | None] = ([], None)
    for group in sorted(groups, key=lambda g: (rank.get(g, len(rank)), g)):
        found = [r for r in learnset_rows(pokemon, {group}) if r["move_id"] < LAST_GEN1_MOVE_ID]
        distinct = len({r["move_id"] for r in found})
        if distinct >= MIN_FALLBACK_MOVES:
            return found, group
        if distinct > len({r["move_id"] for r in best[0]}):
            best = (found, group)
    return best


def chain_species_ids(chain: dict[str, Any]) -> set[int]:
    """Every species id in an evolution-chain tree."""
    ids: set[int] = set()

    def walk(node: dict[str, Any]) -> None:
        ids.add(id_from_url(node["species"]["url"]))
        for child in node["evolves_to"]:
            walk(child)

    walk(chain["chain"])
    return ids
