from typing import Literal

from pydantic import BaseModel, ConfigDict

StatName = Literal["hp", "attack", "defense", "special_attack", "special_defense", "speed", "total"]


class StatBlock(BaseModel):
    hp: int
    attack: int
    defense: int
    special_attack: int
    special_defense: int
    speed: int
    total: int


class PokemonSummary(BaseModel):
    id: int
    name: str
    types: list[str]
    stats: StatBlock


class AbilityRef(BaseModel):
    name: str
    is_hidden: bool
    short_effect: str | None
    effect: str | None = None  # full description (exact chances, edge cases)


class EvolutionStep(BaseModel):
    from_pokemon: str
    to_pokemon: str
    trigger: str | None
    min_level: int | None
    item: str | None


class Matchups(BaseModel):
    """Damage multipliers *against* a Pokémon, from the type chart across both its types."""

    weak_to: dict[str, float]
    resists: dict[str, float]
    immune_to: list[str]


class CounterRef(BaseModel):
    name: str
    types: list[str]
    offense: float  # counter's best multiplier vs the target
    defense: float  # target's best multiplier vs the counter (lower = safer)
    # The moves behind those numbers. None: that side has no Gen 1 learnset, so it was judged
    # by its own types.
    best_move: str | None = None
    threat_move: str | None = None
    best_move_type: str | None = None
    threat_move_type: str | None = None
    # Rough share of the defender's HP one hit takes (level 50, no EVs/items/abilities).
    # Estimates for comparing matchups, not exact damage.
    deals_pct: float | None = None
    takes_pct: float | None = None


class MatchupHit(BaseModel):
    move: str | None  # None: no Gen 1 learnset, an 80-power move of its own type stands in
    move_type: str | None
    multiplier: float
    damage_pct: float  # rough share of the defender's HP per hit (level-50 estimate)
    hits_to_ko: int | None  # None when it does no damage


class HeadToHead(BaseModel):
    """Both directions of a one-on-one, from database stats, types and Gen 1 learnsets."""

    pokemon: str
    opponent: str
    pokemon_id: int
    opponent_id: int
    pokemon_types: list[str]
    opponent_types: list[str]
    pokemon_best_hit: MatchupHit  # pokemon -> opponent
    opponent_best_hit: MatchupHit  # opponent -> pokemon
    pokemon_speed: int
    opponent_speed: int
    # Each side's own (same-type) attacking types against the other: what it resists or not.
    pokemon_stab_vs_opponent: dict[str, float]
    opponent_stab_vs_pokemon: dict[str, float]


class SimilarRef(BaseModel):
    """Described in words on purpose: a ranking score is not a confidence and isn't shown."""

    name: str
    shape: str  # "near-identical spread" | "very similar spread" | ...
    power: str  # "about as strong" | "stronger by 120 base stat total" | ...
    total_diff: int  # its base stat total minus the compared Pokémon's


class LearnedMove(BaseModel):
    name: str
    type: str
    damage_class: str
    power: int | None
    accuracy: int | None = None  # None: never misses / not applicable
    pp: int | None = None
    short_effect: str | None = None
    method: str
    level: int | None


class PokemonMedia(BaseModel):
    """Presentation assets (URLs). Never facts: the agent's tools leave these out."""

    model_config = ConfigDict(from_attributes=True)

    artwork_url: str | None = None
    sprite_front_animated: str | None = None
    sprite_back_animated: str | None = None
    sprite_front_animated_shiny: str | None = None
    sprite_back_animated_shiny: str | None = None
    sprite_home: str | None = None
    sprite_home_shiny: str | None = None
    sprite_gen1: str | None = None
    cry_url: str | None = None
    cry_legacy_url: str | None = None
    model_3d_url: str | None = None
    model_3d_shiny_url: str | None = None
    model_3d_shiny_textures_url: str | None = None  # shiny = regular model + these textures


class PokemonListItem(BaseModel):
    """One Pokédex row: enough to list, search, filter and sort without the full entry."""

    id: int
    name: str
    types: list[str]
    stats: StatBlock
    is_legendary: bool
    is_mythical: bool
    portrait: str | None  # HOME render, else official artwork
    sprite: str | None  # animated front sprite


class PokemonDetail(BaseModel):
    id: int
    name: str
    genus: str | None
    flavor_text: str | None
    height_m: float
    weight_kg: float
    types: list[str]
    abilities: list[AbilityRef]
    stats: StatBlock
    evolves_from: list[EvolutionStep]
    evolves_to: list[EvolutionStep]
    artwork_url: str | None
    source_url: str
    color: str | None
    shape: str | None
    habitat: str | None
    growth_rate: str | None
    capture_rate: int | None
    is_legendary: bool
    is_mythical: bool
    egg_groups: list[str]
    archetypes: list[str]
    matchups: Matchups
    counters: list[CounterRef]
    similar: list[SimilarRef]
    moves: list[LearnedMove]
    learnset_source: str | None = None  # "red-blue-yellow" or the first games' version group
    learnset_note: str | None = None  # the same, in one sentence
    media: PokemonMedia | None = None


class MoveDetail(BaseModel):
    name: str
    type: str
    damage_class: str
    power: int | None
    accuracy: int | None
    pp: int | None
    short_effect: str | None
    learned_by: list[PokemonSummary]


class AbilityDetail(BaseModel):
    name: str
    short_effect: str | None
    pokemon: list[PokemonSummary]


class TypeDetail(BaseModel):
    name: str
    pokemon: list[PokemonSummary]


class EvolutionChain(BaseModel):
    chain_id: int
    pokemon: list[PokemonSummary]
    steps: list[EvolutionStep]


class StatAggregate(BaseModel):
    stat: StatName
    type: str | None
    count: int
    average: float
    minimum: int
    maximum: int


class TypeCount(BaseModel):
    type: str
    count: int
