"""The agent's tools: a fixed, explicit list over the retrieval layer (no dynamic registry).

Each tool has a Pydantic argument model (validated before anything touches the database), a
handler returning JSON-serialisable data, and the capability it belongs to. Specs are emitted in
the OpenAI function-calling format, which LiteLLM translates for every provider.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy.orm import Session

from app.battle import service as battle_service
from app.retrieval import derived, graph, semantic, structured
from app.retrieval.graph import EDGE_KINDS, EdgeKind
from app.retrieval.schemas import StatName
from app.semantic.embedding import SemanticUnavailable

Capability = Literal["structured", "graph", "semantic"]
Training = Literal["wild", "trained", "maxed"]
BattleAI = Literal["strongest", "smart", "random"]
MAX_GRAPH_NODES = 60


class ToolResult(BaseModel):
    ok: bool
    content: Any
    # Graph node ids (pokemon:94, type:ghost…) the result is about, for UI chips/links.
    entities: list[str] = []

    def for_model(self) -> str:
        payload = self.content if self.ok else {"error": self.content}
        return json.dumps(payload, default=str, separators=(",", ":"))  # no padding whitespace


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    capability: Capability
    args: type[BaseModel]
    run: Callable[[Session, Any], ToolResult]

    def spec(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": _clean_schema(self.args.model_json_schema()),
            },
        }


def _clean_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Drop Pydantic's titles; some providers reject or mis-handle them."""
    if isinstance(schema, dict):
        return {k: _clean_schema(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list):
        return [_clean_schema(v) for v in schema]
    return schema


def _missing(
    kind: str,
    name: str,
    session: Session | None = None,
    lookup: structured.NameKind | None = None,
) -> ToolResult:
    message = (
        f"No {kind} named '{name}' in the knowledge base (Gen 1 and their evolution families)."
    )
    close = structured.suggest_names(session, lookup, name) if session and lookup else []
    if close:
        message += (
            f" Closest names: {', '.join(close)}. If one is clearly meant, use it and say so."
        )
    else:
        message += " Check spelling, or use search_pokemon to discover names."
    return ToolResult(ok=False, content=message)


# --- Argument models ---------------------------------------------------------------------------


class PokemonArg(BaseModel):
    pokemon: str = Field(description="Pokémon name (e.g. 'gengar', 'Mr. Mime') or Pokédex number")


class SearchArgs(BaseModel):
    types: list[str] = Field(
        default=[], description="Types it must have, all of them (e.g. ['water', 'ice'])"
    )
    ability: str | None = Field(default=None, description="Ability it can have")
    move: str | None = Field(default=None, description="Move it can learn in Red/Blue/Yellow")
    egg_group: str | None = None
    habitat: str | None = Field(
        default=None, description="e.g. cave, forest, sea, mountain, grassland"
    )
    color: str | None = None
    shape: str | None = None
    min_stats: dict[StatName, int] = Field(
        default={}, description="Lower bounds, e.g. {'speed': 100}"
    )
    max_stats: dict[StatName, int] = Field(default={}, description="Upper bounds, e.g. {'hp': 50}")
    sort_by: StatName | None = Field(
        default=None, description="Rank by this stat ('total' = base stat total)"
    )
    descending: bool = True
    limit: int = Field(default=10, ge=1, le=50)


class SemanticArgs(BaseModel):
    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ] = Field(
        description="Natural-language description, e.g. 'bulky water Pokémon' or 'a spooky cave dweller'"
    )
    limit: int = Field(default=5, ge=1, le=20)


class EntityArgs(BaseModel):
    kind: Literal["type", "ability", "move", "archetype"]
    name: str = Field(description="e.g. 'ghost', 'levitate', 'thunderbolt', 'glass-cannon'")


class EffectivenessArgs(BaseModel):
    attacking_type: str
    defending_types: list[str] = Field(min_length=1, max_length=2)


class RankedArgs(PokemonArg):
    limit: int = Field(default=5, ge=1, le=20)


class CounterArgs(RankedArgs):
    include_legendary: bool = Field(
        default=False, description="Also consider legendary/mythical Pokémon"
    )


class MatchupArgs(PokemonArg):
    opponent: str = Field(description="The other Pokémon, by name or Pokédex number")


class SimulateArgs(MatchupArgs):
    level: int = Field(
        default=50,
        ge=1,
        le=100,
        description="Level of the first Pokémon, and of the opponent unless opponent_level is set",
    )
    opponent_level: int | None = Field(default=None, ge=1, le=100)
    moves: list[str] = Field(
        default=[],
        max_length=4,
        description="Up to 4 moves for the first Pokémon; empty = the engine picks its best four",
    )
    opponent_moves: list[str] = Field(default=[], max_length=4)
    # Battle tab options; set only when the user names them (e.g. a fight sent from that tab).
    training: Training = Field(default="trained", description="Both sides unless opponent_training")
    opponent_training: Training | None = None
    ai: BattleAI = Field(default="smart", description="Both sides unless opponent_ai")
    opponent_ai: BattleAI | None = None
    runs: int = Field(
        default=100,
        ge=10,
        le=battle_service.MAX_RUNS,
        description="Battles behind the win rate (100 matches the Battle tab)",
    )
    seed: int = Field(
        default=1, ge=0, le=2**31 - 1, description="Which sample battle to show; reproducible"
    )


class StatSummaryArgs(BaseModel):
    stat: StatName
    type: str | None = Field(default=None, description="Restrict to Pokémon of this type")


class NoArgs(BaseModel):
    pass


class NeighborhoodArgs(BaseModel):
    entity: str = Field(
        description="'pokemon:94', 'type:fire', 'move:surf', or a bare name like 'gengar'"
    )
    depth: int = Field(default=1, ge=1, le=graph.MAX_DEPTH)
    relationships: list[EdgeKind] = Field(
        default=[], description="Only follow these relationship kinds; empty = all"
    )


# --- Handlers ----------------------------------------------------------------------------------


MOVE_COLUMNS = ("name", "type", "class", "power", "accuracy", "pp", "method", "level")


def _get_pokemon(session: Session, a: PokemonArg) -> ToolResult:
    """The complete entry, so one lookup answers most follow-ups about this Pokémon. Moves are
    sent as a table (one header, one row per move) rather than repeating keys per move: same
    data, about a third smaller."""
    detail = structured.get_pokemon(session, a.pokemon)
    if detail is None:
        return _missing("Pokémon", a.pokemon, session, "pokemon")
    content = detail.model_dump(
        exclude={
            "artwork_url",
            "source_url",
            "moves",
            "evolves_from",
            "evolves_to",
            "media",
            "learnset_source",  # in moves.note, in words
            "learnset_note",
        }
    )
    for ability in content["abilities"]:
        if ability["effect"]:  # the full text covers everything the one-liner says
            ability.pop("short_effect")
    family = structured.get_evolution_chain(session, detail.id)
    content["evolution_family"] = family.model_dump() if family else None
    content["counters_note"] = "Top 5 non-legendary counters; get_counters lists more."
    content["moves"] = {
        "columns": MOVE_COLUMNS,
        "rows": [
            [m.name, m.type, m.damage_class, m.power, m.accuracy, m.pp, m.method, m.level]
            for m in detail.moves
        ],
        "effects": {m.name: m.short_effect for m in detail.moves if m.short_effect},
        "note": f"{detail.learnset_note} By method (level-up with its level, machine = TM/HM, "
        "egg, tutor, special events). accuracy null = never misses.",
    }
    return ToolResult(ok=True, content=content, entities=[f"pokemon:{detail.id}"])


def _search(session: Session, a: SearchArgs) -> ToolResult:
    results = structured.search_pokemon(
        session,
        types=a.types,
        ability=a.ability,
        move=a.move,
        egg_group=a.egg_group,
        habitat=a.habitat,
        color=a.color,
        shape=a.shape,
        min_stats=a.min_stats,
        max_stats=a.max_stats,
        sort_by=a.sort_by,
        descending=a.descending,
        limit=a.limit,
    )
    return ToolResult(
        ok=True,
        content={"count": len(results), "pokemon": [r.model_dump() for r in results]},
        entities=[f"pokemon:{r.id}" for r in results],
    )


def _semantic_search(session: Session, a: SemanticArgs) -> ToolResult:
    try:
        results = semantic.search(session, a.query, a.limit)
    except SemanticUnavailable as exc:
        return ToolResult(ok=False, content=str(exc))
    return ToolResult(
        ok=True,
        content={
            "query": results.query,
            "explanation": "Semantically related candidates, ranked by description. All facts below "
            "are freshly read from the database; candidates may not satisfy every requested constraint. "
            "Use search_pokemon for exact filters. Rank is not factual confidence.",
            "pokemon": [
                p.model_dump(exclude={"artwork_url", "source_url", "moves"})
                for p in results.pokemon
            ],
        },
        entities=[f"pokemon:{p.id}" for p in results.pokemon],
    )


def _get_entity(session: Session, a: EntityArgs) -> ToolResult:
    if a.kind == "archetype":
        slug = structured.normalize_name(a.name)
        if slug not in derived.ARCHETYPES:
            return _missing("battle role", a.name)
        members = structured.pokemon_by_archetype(session, slug)
        return ToolResult(
            ok=True,
            content={
                "name": slug,
                "description": derived.ARCHETYPES[slug],
                "pokemon": [m.model_dump() for m in members],
            },
            entities=[f"archetype:{slug}", *(f"pokemon:{m.id}" for m in members[:12])],
        )
    lookup = {
        "type": structured.get_type,
        "ability": structured.get_ability,
        "move": structured.get_move,
    }
    result = lookup[a.kind](session, a.name)
    if result is None:
        return _missing(a.kind, a.name, session, a.kind)
    members = getattr(result, "pokemon", None) or getattr(result, "learned_by", [])
    return ToolResult(
        ok=True,
        content=result.model_dump(),
        entities=[f"{a.kind}:{result.name}", *(f"pokemon:{m.id}" for m in members[:12])],
    )


def _effectiveness(session: Session, a: EffectivenessArgs) -> ToolResult:
    value = structured.type_effectiveness(session, a.attacking_type, a.defending_types)
    if value is None:
        return ToolResult(ok=False, content="Unknown type name. Use one of the 18 battle types.")
    names = [structured.normalize_name(t) for t in [a.attacking_type, *a.defending_types]]
    return ToolResult(
        ok=True,
        content={"attacking": names[0], "defending": names[1:], "multiplier": value},
        entities=[f"type:{t}" for t in names],
    )


def _counters(session: Session, a: CounterArgs) -> ToolResult:
    p = structured.get_pokemon(session, a.pokemon)
    if p is None:
        return _missing("Pokémon", a.pokemon, session, "pokemon")
    found = structured.get_counters(session, a.pokemon, a.limit, a.include_legendary)
    return ToolResult(
        ok=True,
        content={
            "target": p.name,
            "explanation": "Each side uses its most damaging move from what it learns in "
            "Red/Blue/Yellow. best_move/offense: the counter's hit on the target; "
            "threat_move/defense: the target's hit back (lower is safer). deals_pct/takes_pct: "
            "rough share of HP per hit (level 50, no EVs, items or abilities), an estimate for "
            "comparing matchups, not exact damage. A null move means that Pokémon has no Gen 1 "
            "learnset, so an 80-power move of its own type stands in. Legendaries are left out "
            "unless include_legendary is set.",
            "counters": [c.model_dump() for c in found],
        },
        entities=[f"pokemon:{p.id}"],
    )


def _matchup(session: Session, a: MatchupArgs) -> ToolResult:
    result = structured.get_matchup(session, a.pokemon, a.opponent)
    if result is None:
        missing = a.pokemon if structured.get_pokemon(session, a.pokemon) is None else a.opponent
        return _missing("Pokémon", missing, session, "pokemon")
    content = result.model_dump()
    content["note"] = (
        "best_hit = most damaging Red/Blue/Yellow move against the other. damage_pct and "
        "hits_to_ko are rough level-50 estimates (no EVs, items, abilities or crits), for "
        "comparing, not exact. The faster Pokémon moves first. A null move means no Gen 1 "
        "learnset: an 80-power move of its own type stands in."
    )
    return ToolResult(
        ok=True,
        content=content,
        entities=[f"pokemon:{result.pokemon_id}", f"pokemon:{result.opponent_id}"],
    )


MAX_LOG_LINES = 40


def _battle_log(events: list[battle_service.BattleEvent]) -> list[str]:
    """The sample fight as short lines ("T2 Pikachu used Thunderbolt!"); long fights keep their
    opening and ending."""
    lines = [f"T{e.turn} {e.text}" for e in events if e.type not in ("turn", "start", "switch_in")]
    if len(lines) <= MAX_LOG_LINES:
        return lines
    head, tail = MAX_LOG_LINES // 2, MAX_LOG_LINES // 2 - 1
    return [*lines[:head], f"… {len(lines) - head - tail} lines omitted …", *lines[-tail:]]


def _sample_details(
    events: list[battle_service.BattleEvent], names: list[str], winner: int | None
) -> dict[str, Any]:
    """What decided the sample fight: the move that landed the KO and how much HP the winner had
    left. Read from the engine's events, never estimated."""
    hp: dict[int, float] = {}
    last_move: dict[int, str] = {}
    ko_move = None
    for e in events:
        if e.side is not None and "hp" in e.data and e.data.get("max_hp"):
            hp[e.side] = round(100 * e.data["hp"] / e.data["max_hp"], 1)
        if e.type == "move" and e.side is not None:
            last_move[e.side] = e.data.get("move", "")
        if e.type == "faint" and e.side is not None and ko_move is None:
            ko_move = last_move.get(1 - e.side)  # None: fainted to poison, recoil, etc.
    return {
        "winner": names[winner] if winner is not None else None,
        "ko_move": ko_move,
        "winner_hp_left_pct": hp.get(winner) if winner is not None else None,
    }


def _watch_url(response: battle_service.BattleResponse, user_moves: list[bool]) -> str:
    left, right = response.sides
    params = [
        f"left={left.id}",
        f"right={right.id}",
        f"llv={left.level}",
        f"rlv={right.level}",
        f"seed={response.seed}",
    ]
    # Only moves the user chose; otherwise the Battle tab picks the same automatic four.
    for key, side, chosen in (("lmv", left, user_moves[0]), ("rmv", right, user_moves[1])):
        if chosen:
            params.append(f"{key}=" + ",".join(m.name for m in side.moves))
    # Training and AI only when they differ from the Battle tab's defaults.
    for prefix, side in (("l", left), ("r", right)):
        if side.training != "trained":
            params.append(f"{prefix}tr={side.training}")
        if side.ai != "smart":
            params.append(f"{prefix}ai={side.ai}")
    return "/battle?" + "&".join(params)


def _simulate(session: Session, a: SimulateArgs) -> ToolResult:
    for name in (a.pokemon, a.opponent):
        if structured.get_pokemon(session, name) is None:
            return _missing("Pokémon", name, session, "pokemon")
    wanted = [[structured.normalize_name(m) for m in ms] for ms in (a.moves, a.opponent_moves)]
    request = battle_service.BattleRequest(
        left=battle_service.SideSetup(
            pokemon=a.pokemon, level=a.level, moves=wanted[0], training=a.training, ai=a.ai
        ),
        right=battle_service.SideSetup(
            pokemon=a.opponent,
            level=a.opponent_level or a.level,
            moves=wanted[1],
            training=a.opponent_training or a.training,
            ai=a.opponent_ai or a.ai,
        ),
        seed=a.seed,
        runs=a.runs,
    )
    response = battle_service.battle(session, request)
    names = [s.name for s in response.sides]
    summary = response.summary
    # The engine ignores moves a Pokémon can't use; with none left it picks its own four.
    user_moves = [
        bool(set(w) & {m.name for m in s.moves})
        for w, s in zip(wanted, response.sides, strict=True)
    ]
    content: dict[str, Any] = {
        "sides": [
            {
                "name": s.name,
                "level": s.level,
                "types": s.types,
                "stats_at_level": s.stats,
                "moves": [m.name for m in s.moves],
                "moves_chosen_by": "user" if user_moves[i] else "engine (best four it learns)",
                "training": s.training,
                "ai": s.ai,
                "learnset": s.learnset_note,
            }
            for i, s in enumerate(response.sides)
        ],
        "result": {
            "runs": summary.runs,
            "win_rate_pct": dict(zip(names, summary.win_rate, strict=True)),
            "draws": summary.draws,
            "average_turns": summary.average_turns,
            "most_used_moves": {
                n: [m for m, _ in moves] for n, moves in zip(names, summary.top_moves, strict=True)
            },
        },
        "sample_battle": {
            "seed": response.seed,
            "turns": response.turns,
            **_sample_details(response.events, names, response.winner),
            "log": _battle_log(response.events),
        },
        "watch_url": _watch_url(response, user_moves),
        **({"warnings": response.warnings} if response.warnings else {}),
        "note": "Simulated by the app's battle engine on database stats and Red/Blue/Yellow "
        "learnsets (modern damage and type rules; no abilities or items; training and AI as "
        "listed per side). win_rate_pct is over `runs` battles; "
        "the sample is one of them and can go against the odds. watch_url replays exactly "
        "this sample and shows the same win rate in the Battle tab.",
    }
    ignored = {
        n: sorted(set(w) - {m.name for m in s.moves})
        for n, w, s in zip(names, wanted, response.sides, strict=True)
        if w and set(w) - {m.name for m in s.moves}
    }
    if ignored:
        content["ignored_moves"] = ignored
        content["ignored_note"] = (
            "Not learnable in Red/Blue/Yellow or not modelled by the engine; the side used the "
            "listed moves instead."
        )
    return ToolResult(
        ok=True, content=content, entities=[f"pokemon:{s.id}" for s in response.sides]
    )


def _similar(session: Session, a: RankedArgs) -> ToolResult:
    p = structured.get_pokemon(session, a.pokemon)
    if p is None:
        return _missing("Pokémon", a.pokemon, session, "pokemon")
    found = structured.get_similar(session, a.pokemon, a.limit)
    return ToolResult(
        ok=True,
        content={
            "pokemon": p.name,
            "explanation": "Similar stat spread (which stats are high/low) at similar overall "
            "power; its own evolution family is excluded. Described in words: there is no "
            "confidence score.",
            "similar": [s.model_dump() for s in found],
        },
        entities=[f"pokemon:{p.id}"],
    )


def _evolution(session: Session, a: PokemonArg) -> ToolResult:
    chain = structured.get_evolution_chain(session, a.pokemon)
    if chain is None:
        return _missing("Pokémon", a.pokemon, session, "pokemon")
    return ToolResult(
        ok=True,
        content=chain.model_dump(),
        entities=[f"pokemon:{p.id}" for p in chain.pokemon],
    )


def _stat_summary(session: Session, a: StatSummaryArgs) -> ToolResult:
    summary = structured.stat_summary(session, a.stat, a.type)
    if summary.count == 0:
        return _missing("type", a.type or "")
    return ToolResult(ok=True, content=summary.model_dump())


def _count_by_type(session: Session, _: NoArgs) -> ToolResult:
    return ToolResult(ok=True, content=[c.model_dump() for c in structured.count_by_type(session)])


def _neighborhood(session: Session, a: NeighborhoodArgs) -> ToolResult:
    g = graph.neighborhood(session, a.entity, a.depth, set(a.relationships) or None)
    if g is None:
        return _missing("entity", a.entity)
    nodes = g.nodes[:MAX_GRAPH_NODES]
    kept = {n.id for n in nodes}
    edges = [e for e in g.edges if e.source in kept and e.target in kept]
    return ToolResult(
        ok=True,
        content={
            "focus": g.focus,
            "truncated": len(g.nodes) > MAX_GRAPH_NODES,
            "nodes": [{"id": n.id, "label": n.label, "kind": n.kind} for n in nodes],
            "edges": [
                {"source": e.source, "kind": e.kind, "target": e.target, **e.data} for e in edges
            ],
        },
        entities=[g.focus] if g.focus else [],
    )


TOOLS: tuple[Tool, ...] = (
    Tool(
        "semantic_search",
        "Discover Pokémon matching a fuzzy description or theme, such as 'bulky water Pokémon', "
        "'a fast glass cannon', or 'similar to Gengar'. Returns ranked candidates with current "
        "database facts. Candidates are suggestions, not guaranteed matches. Use search_pokemon "
        "for exact type/stat constraints, and get_similar_stats for measured stat similarity.",
        "semantic",
        SemanticArgs,
        _semantic_search,
    ),
    Tool(
        "get_pokemon",
        "Complete Pokédex entry for one Pokémon: types, stats, abilities with full effects, its "
        "whole evolution family and how each stage evolves, damage taken from each type, "
        "counters, similar stat spreads, battle roles, biology, and every Gen 1 move with "
        "power, accuracy, PP and effect. One call covers most questions about a Pokémon.",
        "structured",
        PokemonArg,
        _get_pokemon,
    ),
    Tool(
        "search_pokemon",
        "Find Pokémon by types, ability, move, egg group, habitat, color, shape and stat bounds, "
        "optionally ranked by a stat. Use for 'which/fastest/strongest…' questions.",
        "structured",
        SearchArgs,
        _search,
    ),
    Tool(
        "get_entity",
        "Details for a type, ability, move, or battle role, with the Pokémon that have it. Battle "
        f"roles: {', '.join(derived.ARCHETYPES)}.",
        "structured",
        EntityArgs,
        _get_entity,
    ),
    Tool(
        "type_effectiveness",
        "Damage multiplier when a move of one type hits a Pokémon with the given type(s).",
        "structured",
        EffectivenessArgs,
        _effectiveness,
    ),
    Tool(
        "get_counters",
        "Pokémon that counter the given one: their best Red/Blue/Yellow move hits it "
        "super-effectively while its best move does little back (rough level-50 damage "
        "estimates). Ranked best first; legendaries only if include_legendary.",
        "structured",
        CounterArgs,
        _counters,
    ),
    Tool(
        "compare_matchup",
        "Head-to-head analysis between two Pokémon: each one's most damaging Gen 1 move against "
        "the other, type multipliers, rough damage per hit and hits to KO, and who is faster. "
        "Use for 'is X good against Y' or checking a specific counter. For 'who would win' use "
        "simulate_battle.",
        "structured",
        MatchupArgs,
        _matchup,
    ),
    Tool(
        "simulate_battle",
        "Run real 1v1 battles between two Pokémon with the app's battle engine: win rate over "
        "many battles, average length, most-used moves, and one sample battle turn by turn (the "
        "KO move, the winner's HP left) with a link that replays it. Optional levels and up to 4 "
        "moves per side. Use for 'who would win', 'X vs Y at level N', or 'with these moves'.",
        "structured",
        SimulateArgs,
        _simulate,
    ),
    Tool(
        "get_similar_stats",
        "Pokémon with the most similar base-stat spread and overall power, outside its "
        "evolution family, each described as how similar the spread is and how much "
        "stronger/weaker it is.",
        "structured",
        RankedArgs,
        _similar,
    ),
    Tool(
        "get_evolution_chain",
        "The whole evolution family of a Pokémon with how each evolution happens.",
        "structured",
        PokemonArg,
        _evolution,
    ),
    Tool(
        "stat_summary",
        "Count, average, minimum and maximum of a stat, optionally for one type.",
        "structured",
        StatSummaryArgs,
        _stat_summary,
    ),
    Tool(
        "count_by_type",
        "How many Pokémon have each type.",
        "structured",
        NoArgs,
        _count_by_type,
    ),
    Tool(
        "graph_neighborhood",
        "Relationships around any entity in the knowledge graph, as nodes and edges. Use for "
        "'how is X connected to Y' or 'what relates to X'. Relationship kinds: "
        f"{', '.join(EDGE_KINDS)}.",
        "graph",
        NeighborhoodArgs,
        _neighborhood,
    ),
)

TOOLS_BY_NAME = {t.name: t for t in TOOLS}


def tool_specs() -> list[dict[str, Any]]:
    return [t.spec() for t in TOOLS]


class ToolInfo(BaseModel):
    """What the settings panel shows about one agent tool (the same text the model sees)."""

    name: str
    description: str
    capability: Capability
    parameters: list[str]


def tool_catalog() -> list[ToolInfo]:
    return [
        ToolInfo(
            name=t.name,
            description=t.description,
            capability=t.capability,
            parameters=list(t.args.model_fields),
        )
        for t in TOOLS
    ]


def execute(session: Session, name: str, arguments: str | dict[str, Any] | None) -> ToolResult:
    """Validate and run one tool call. Bad calls come back as errors the model can correct."""
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        return ToolResult(ok=False, content=f"Unknown tool '{name}'.")
    try:
        raw = json.loads(arguments) if isinstance(arguments, str) and arguments else arguments
        args = tool.args.model_validate(raw or {})
    except (json.JSONDecodeError, ValidationError) as exc:
        return ToolResult(ok=False, content=f"Invalid arguments for {name}: {exc}")
    return tool.run(session, args)
