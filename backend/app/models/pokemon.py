from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Computed,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import ReferenceBase as Base


class Type(Base):
    __tablename__ = "types"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(32), unique=True)


class Ability(Base):
    __tablename__ = "abilities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    short_effect: Mapped[str | None] = mapped_column(Text)
    effect: Mapped[str | None] = mapped_column(Text)  # full in-game mechanics description


class Pokemon(Base):
    """One row per Pokémon; `id` is the National Pokédex number (PokéAPI id)."""

    __tablename__ = "pokemon"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    genus: Mapped[str | None] = mapped_column(String(64))
    flavor_text: Mapped[str | None] = mapped_column(Text)
    height_dm: Mapped[int] = mapped_column(SmallInteger)
    weight_hg: Mapped[int] = mapped_column(Integer)
    evolution_chain_id: Mapped[int | None] = mapped_column(Integer, index=True)
    artwork_url: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(Text)

    # Media (presentation only; URLs, never the files). PokéAPI sprites/cries and the fan-made
    # Pokémon 3D API: personal, non-commercial use.
    sprite_front_animated: Mapped[str | None] = mapped_column(Text)  # Showdown GIF
    sprite_back_animated: Mapped[str | None] = mapped_column(Text)
    sprite_front_animated_shiny: Mapped[str | None] = mapped_column(Text)
    sprite_back_animated_shiny: Mapped[str | None] = mapped_column(Text)
    sprite_home: Mapped[str | None] = mapped_column(Text)  # Pokémon HOME render (portraits)
    sprite_home_shiny: Mapped[str | None] = mapped_column(Text)
    sprite_gen1: Mapped[str | None] = mapped_column(Text)  # Red/Blue sprite
    cry_url: Mapped[str | None] = mapped_column(Text)
    cry_legacy_url: Mapped[str | None] = mapped_column(Text)
    model_3d_url: Mapped[str | None] = mapped_column(Text)  # animated .glb
    model_3d_shiny_url: Mapped[str | None] = mapped_column(Text)
    model_3d_shiny_textures_url: Mapped[str | None] = mapped_column(
        Text
    )  # see models3d.BROKEN_SHINY

    # Species traits (PokéAPI /pokemon-species). Single-valued, so columns rather than tables;
    # the graph derives trait nodes (color:yellow, habitat:sea, ...) from them.
    color: Mapped[str | None] = mapped_column(String(32), index=True)
    shape: Mapped[str | None] = mapped_column(String(32), index=True)
    habitat: Mapped[str | None] = mapped_column(String(32), index=True)
    growth_rate: Mapped[str | None] = mapped_column(String(32))
    capture_rate: Mapped[int | None] = mapped_column(SmallInteger)
    base_happiness: Mapped[int | None] = mapped_column(SmallInteger)
    is_legendary: Mapped[bool] = mapped_column(Boolean, server_default=false())
    is_mythical: Mapped[bool] = mapped_column(Boolean, server_default=false())

    # "red-blue-yellow", or the first games' version group (e.g. "gold-silver") for Pokémon
    # that aren't in the Gen 1 games: their Gen 1 moves from there. See ingest.transform.
    learnset_source: Mapped[str | None] = mapped_column(String(64))

    types: Mapped[list["PokemonType"]] = relationship(
        back_populates="pokemon", order_by="PokemonType.slot", cascade="all, delete-orphan"
    )
    abilities: Mapped[list["PokemonAbility"]] = relationship(
        back_populates="pokemon", order_by="PokemonAbility.slot", cascade="all, delete-orphan"
    )
    stats: Mapped["Stats"] = relationship(back_populates="pokemon", cascade="all, delete-orphan")


class PokemonType(Base):
    __tablename__ = "pokemon_types"
    __table_args__ = (
        UniqueConstraint("pokemon_id", "type_id"),
        CheckConstraint("slot IN (1, 2)", name="slot_range"),
    )

    pokemon_id: Mapped[int] = mapped_column(
        ForeignKey("pokemon.id", ondelete="CASCADE"), primary_key=True
    )
    slot: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    type_id: Mapped[int] = mapped_column(ForeignKey("types.id"), index=True)

    pokemon: Mapped[Pokemon] = relationship(back_populates="types")
    type: Mapped[Type] = relationship()


class PokemonAbility(Base):
    __tablename__ = "pokemon_abilities"

    pokemon_id: Mapped[int] = mapped_column(
        ForeignKey("pokemon.id", ondelete="CASCADE"), primary_key=True
    )
    ability_id: Mapped[int] = mapped_column(
        ForeignKey("abilities.id"), primary_key=True, index=True
    )
    slot: Mapped[int] = mapped_column(SmallInteger)
    is_hidden: Mapped[bool] = mapped_column(Boolean, default=False)

    pokemon: Mapped[Pokemon] = relationship(back_populates="abilities")
    ability: Mapped[Ability] = relationship()


class Stats(Base):
    """Base stats, one wide row per Pokémon so filters/rankings are plain column queries."""

    __tablename__ = "stats"

    pokemon_id: Mapped[int] = mapped_column(
        ForeignKey("pokemon.id", ondelete="CASCADE"), primary_key=True
    )
    hp: Mapped[int] = mapped_column(SmallInteger)
    attack: Mapped[int] = mapped_column(SmallInteger)
    defense: Mapped[int] = mapped_column(SmallInteger)
    special_attack: Mapped[int] = mapped_column(SmallInteger)
    special_defense: Mapped[int] = mapped_column(SmallInteger)
    speed: Mapped[int] = mapped_column(SmallInteger)
    total: Mapped[int] = mapped_column(
        SmallInteger,
        Computed(
            "hp + attack + defense + special_attack + special_defense + speed", persisted=True
        ),
    )

    pokemon: Mapped[Pokemon] = relationship(back_populates="stats")


class Evolution(Base):
    """Directed edge: `from_pokemon` evolves into `to_pokemon`."""

    __tablename__ = "evolutions"
    __table_args__ = (CheckConstraint("from_pokemon_id <> to_pokemon_id", name="no_self_edge"),)

    from_pokemon_id: Mapped[int] = mapped_column(
        ForeignKey("pokemon.id", ondelete="CASCADE"), primary_key=True
    )
    to_pokemon_id: Mapped[int] = mapped_column(
        ForeignKey("pokemon.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    trigger: Mapped[str | None] = mapped_column(String(32))
    min_level: Mapped[int | None] = mapped_column(SmallInteger)
    item: Mapped[str | None] = mapped_column(String(64))


class TypeEfficacy(Base):
    """Damage multiplier when `attacking_type` hits `defending_type`. Only non-1x pairs stored."""

    __tablename__ = "type_efficacy"
    __table_args__ = (CheckConstraint("multiplier IN (0, 0.5, 2)", name="multiplier_values"),)

    attacking_type_id: Mapped[int] = mapped_column(ForeignKey("types.id"), primary_key=True)
    defending_type_id: Mapped[int] = mapped_column(
        ForeignKey("types.id"), primary_key=True, index=True
    )
    multiplier: Mapped[float] = mapped_column(Numeric(2, 1, asdecimal=False))


class EggGroup(Base):
    __tablename__ = "egg_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(32), unique=True)


class PokemonEggGroup(Base):
    __tablename__ = "pokemon_egg_groups"

    pokemon_id: Mapped[int] = mapped_column(
        ForeignKey("pokemon.id", ondelete="CASCADE"), primary_key=True
    )
    egg_group_id: Mapped[int] = mapped_column(
        ForeignKey("egg_groups.id"), primary_key=True, index=True
    )


class Move(Base):
    __tablename__ = "moves"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    type_id: Mapped[int] = mapped_column(ForeignKey("types.id"), index=True)
    damage_class: Mapped[str] = mapped_column(String(16))  # physical | special | status
    power: Mapped[int | None] = mapped_column(SmallInteger)
    accuracy: Mapped[int | None] = mapped_column(SmallInteger)
    pp: Mapped[int | None] = mapped_column(SmallInteger)
    short_effect: Mapped[str | None] = mapped_column(Text)

    # Mechanics for the battle engine (PokéAPI move "meta"). Chances are percentages; 0 = always.
    priority: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    target: Mapped[str | None] = mapped_column(String(32))  # user | selected-pokemon | ...
    effect_category: Mapped[str | None] = mapped_column(String(32))  # damage+ailment, ohko, ...
    ailment: Mapped[str | None] = mapped_column(String(32))  # paralysis | sleep | ... | None
    ailment_chance: Mapped[int | None] = mapped_column(SmallInteger)
    flinch_chance: Mapped[int | None] = mapped_column(SmallInteger)
    crit_rate: Mapped[int | None] = mapped_column(SmallInteger)  # extra crit stages
    drain: Mapped[int | None] = mapped_column(SmallInteger)  # % of damage healed (< 0: recoil)
    healing: Mapped[int | None] = mapped_column(SmallInteger)  # % of max HP healed
    min_hits: Mapped[int | None] = mapped_column(SmallInteger)
    max_hits: Mapped[int | None] = mapped_column(SmallInteger)
    min_turns: Mapped[int | None] = mapped_column(SmallInteger)
    max_turns: Mapped[int | None] = mapped_column(SmallInteger)
    stat_chance: Mapped[int | None] = mapped_column(SmallInteger)
    stat_changes: Mapped[list[dict]] = mapped_column(JSON, server_default="[]")  # [{stat, change}]


class PokemonMove(Base):
    """Gen 1 (Red/Blue/Yellow) learnset. A move can be learnable by several methods."""

    __tablename__ = "pokemon_moves"

    pokemon_id: Mapped[int] = mapped_column(
        ForeignKey("pokemon.id", ondelete="CASCADE"), primary_key=True
    )
    move_id: Mapped[int] = mapped_column(ForeignKey("moves.id"), primary_key=True, index=True)
    method: Mapped[str] = mapped_column(String(32), primary_key=True)  # level-up | machine | ...
    level: Mapped[int | None] = mapped_column(SmallInteger)
