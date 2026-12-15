"""One canonical semantic document per Pokémon, for embedding.

Documents describe each Pokémon in the words people search with ("fast", "bulky", "glass
cannon", "lives in caves"), derived deterministically from database facts. Vector search over
them only *discovers* candidates; answers are always re-read from the relational tables.

    uv run python -m app.semantic.documents            # print a few documents
    uv run python -m app.semantic.documents gengar     # print one
"""

import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Pokemon
from app.retrieval import derived, structured
from app.retrieval.schemas import PokemonDetail

DOCUMENT_VERSION = 1  # bump when the template changes so embeddings get rebuilt


def _label(slug: str) -> str:
    return slug.replace("-", " ")


def _stat_phrases(d: PokemonDetail) -> list[str]:
    s = d.stats
    phrases = []
    if s.speed >= 100:
        phrases.append(f"very fast ({s.speed} speed)")
    elif s.speed <= 40:
        phrases.append(f"slow ({s.speed} speed)")
    if s.attack >= 100:
        phrases.append(f"hits hard physically ({s.attack} attack)")
    if s.special_attack >= 100:
        phrases.append(f"strong special attacker ({s.special_attack} special attack)")
    if s.hp >= 100:
        phrases.append(f"very high HP ({s.hp})")
    if s.defense >= 100:
        phrases.append(f"tough physical defense ({s.defense})")
    if s.special_defense >= 100:
        phrases.append(f"tough special defense ({s.special_defense})")
    if (s.hp + s.defense + s.special_defense) / 3 < 50:
        phrases.append("frail")
    tier = (
        "very strong"
        if s.total >= 580
        else "strong"
        if s.total >= 480
        else "modest"
        if s.total >= 350
        else "weak, early-stage"
    )
    phrases.append(f"{tier} overall ({s.total} base stat total)")
    return phrases


def _evolution_phrase(d: PokemonDetail) -> str | None:
    parts = []
    if d.evolves_from:
        parts.append(f"evolves from {_label(d.evolves_from[0].from_pokemon)}")
    if d.evolves_to:
        targets = ", ".join(_label(e.to_pokemon) for e in d.evolves_to)
        parts.append(f"evolves into {targets}")
    if not parts:
        return "does not evolve"
    if d.evolves_from and not d.evolves_to:
        parts.append("final evolution")
    return "; ".join(parts)


def build_document(d: PokemonDetail) -> str:
    types = "/".join(d.types)
    lines = [f"{_label(d.name).title()}, the {d.genus or 'Pokémon'}. {types.title()} type."]
    if d.is_legendary or d.is_mythical:
        lines.append("Mythical Pokémon." if d.is_mythical else "Legendary Pokémon.")
    roles = [derived.ARCHETYPES[a].lower() for a in d.archetypes]
    if roles:
        lines.append(f"Battle role: {'; '.join(roles)}.")
    lines.append(f"Stats: {', '.join(_stat_phrases(d))}.")
    if d.matchups.weak_to:
        lines.append(f"Weak to {', '.join(d.matchups.weak_to)}.")
    if d.matchups.immune_to:
        lines.append(f"Immune to {', '.join(d.matchups.immune_to)}.")
    ability_parts = []
    for a in d.abilities:
        name = _label(a.name) + (" (hidden)" if a.is_hidden else "")
        effect = (a.short_effect or "").rstrip(".")
        ability_parts.append(f"{name}: {effect}" if effect else name)
    abilities = "; ".join(ability_parts)
    lines.append(f"Abilities: {abilities}.")
    biology = [
        f"lives in {_label(d.habitat)} habitats" if d.habitat else None,
        f"{d.color} colored" if d.color else None,
        f"{_label(d.shape)} body shape" if d.shape else None,
        f"egg groups {', '.join(_label(g) for g in d.egg_groups)}" if d.egg_groups else None,
    ]
    lines.append(f"Biology: {', '.join(b for b in biology if b)}.")
    evo = _evolution_phrase(d)
    if evo:
        lines.append(f"Evolution: {evo}.")
    if d.flavor_text:
        lines.append(f"Pokédex: {d.flavor_text}")
    return " ".join(lines)


def split_identity(document: str) -> tuple[str, str]:
    """(identity, details): build_document's first line ("Abra, the Psi Pokémon. Psychic type.")
    and everything after it, for the weighted keyword index."""
    identity, sep, details = document.partition(" type. ")
    return (identity + " type.", details) if sep else (document, "")


def build_all(session: Session) -> list[tuple[int, str]]:
    """(pokemon_id, document) for every Pokémon, in Pokédex order."""
    ids = session.scalars(select(Pokemon.id).order_by(Pokemon.id)).all()
    documents = []
    for pid in ids:
        detail = structured.get_pokemon(session, pid)
        if detail is not None:
            documents.append((pid, build_document(detail)))
    return documents


def main() -> None:
    from app.config import get_settings
    from app.db import reference_engine

    with Session(reference_engine(get_settings().reference_db)) as session:
        if len(sys.argv) > 1:
            detail = structured.get_pokemon(session, sys.argv[1])
            print(build_document(detail) if detail else f"Unknown Pokémon: {sys.argv[1]}")
            return
        documents = build_all(session)
        for _, text in documents[:3]:
            print(text, end="\n\n")
        lengths = [len(t) for _, t in documents]
        print(f"{len(documents)} documents, {min(lengths)}-{max(lengths)} chars")


if __name__ == "__main__":
    main()
