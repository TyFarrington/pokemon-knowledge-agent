"""Graph retrieval derived from relational data — no graph database.

Node ids are `<kind>:<key>`: pokemon:25, type:fire, ability:static, move:thunderbolt,
egg_group:monster, habitat:forest, color:yellow, shape:upright, archetype:glass-cannon.

Stored relationships (foreign keys):
  has_type, has_ability, evolves_to, learns, move_type, in_egg_group,
  lives_in, has_color, has_shape, super_effective / not_very_effective / no_effect (type -> type)
Derived relationships (computed from stored data, see `derived.py`):
  weak_to / resists / immune_to (pokemon -> type), counters (pokemon -> pokemon),
  has_archetype (pokemon -> archetype), similar_stats (pokemon <-> pokemon)

The whole graph is built from reference.db and traversed in memory, which is far simpler than
recursive SQL. Building it takes ~0.8 s (the derived counters and stat-similarity pairs), so the
result is kept until the data changes (see `_built`); it is still derived from the database.
"""

import os
import threading
from collections import deque
from typing import Any, Literal, get_args

from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db import has_own_writes
from app.models import (
    Ability,
    EggGroup,
    Evolution,
    Move,
    Pokemon,
    PokemonAbility,
    PokemonEggGroup,
    PokemonMove,
    Type,
)
from app.retrieval import derived
from app.retrieval.structured import normalize_name

NodeKind = Literal[
    "pokemon", "type", "ability", "move", "egg_group", "habitat", "color", "shape", "archetype"
]
EdgeKind = Literal[
    "has_type",
    "has_ability",
    "evolves_to",
    "learns",
    "move_type",
    "in_egg_group",
    "lives_in",
    "has_color",
    "has_shape",
    "super_effective",
    "not_very_effective",
    "no_effect",
    "weak_to",
    "resists",
    "immune_to",
    "counters",
    "has_archetype",
    "similar_stats",
]
NODE_KINDS: tuple[NodeKind, ...] = get_args(NodeKind)
EDGE_KINDS: tuple[EdgeKind, ...] = get_args(EdgeKind)
MAX_DEPTH = 3
COUNTERS_PER_POKEMON = 3
SIMILAR_PER_POKEMON = 2

_TRAIT_EDGES: dict[str, EdgeKind] = {
    "habitat": "lives_in",
    "color": "has_color",
    "shape": "has_shape",
}
_TYPE_CHART_EDGES: dict[float, EdgeKind] = {
    2.0: "super_effective",
    0.5: "not_very_effective",
    0.0: "no_effect",
}


class GraphNode(BaseModel):
    id: str
    label: str
    kind: NodeKind
    data: dict[str, Any] = {}


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    kind: EdgeKind
    data: dict[str, Any] = {}


class Graph(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    focus: str | None = None


def _label(slug: str) -> str:
    return slug.replace("-", " ").title()


class _Builder:
    def __init__(self) -> None:
        self.nodes: dict[str, GraphNode] = {}
        self.edges: dict[str, GraphEdge] = {}

    def node(self, kind: NodeKind, key: str | int, label: str, **data: Any) -> str:
        node_id = f"{kind}:{key}"
        if node_id not in self.nodes:
            self.nodes[node_id] = GraphNode(id=node_id, label=label, kind=kind, data=data)
        return node_id

    def edge(self, kind: EdgeKind, source: str, target: str, **data: Any) -> None:
        edge_id = f"{source}-{kind}->{target}"
        self.edges[edge_id] = GraphEdge(
            id=edge_id, source=source, target=target, kind=kind, data=data
        )

    def graph(self) -> "Graph":
        return Graph(nodes=list(self.nodes.values()), edges=list(self.edges.values()))


def _build(session: Session) -> Graph:
    b = _Builder()
    data = derived.load_battle_data(session)

    # Types and the type chart.
    for name in sorted(data.type_names.values()):
        b.node("type", name, _label(name))
    for attack, defend, mult in derived.type_pairs(data):
        b.edge(
            _TYPE_CHART_EDGES[mult],
            f"type:{data.type_names[attack]}",
            f"type:{data.type_names[defend]}",
            multiplier=mult,
        )

    # Pokémon, with traits as derived nodes.
    archetype_names = derived.ARCHETYPES
    for p in session.scalars(select(Pokemon).order_by(Pokemon.id)):
        stats = data.stats[p.id]
        roles = derived.archetypes(stats)
        pid = b.node(
            "pokemon",
            p.id,
            _label(p.name),
            dex_id=p.id,
            name=p.name,
            types=[data.type_names[t] for t in data.pokemon_types.get(p.id, [])],
            total=stats.total,
            # Individual base stats power the UI's stat-map arrangement (axes chosen by the user).
            stats=dict(zip(derived.STAT_ORDER, stats.vector, strict=True)),
            artwork_url=p.artwork_url,
            is_legendary=p.is_legendary,
            is_mythical=p.is_mythical,
            archetypes=roles,
        )
        for type_id in data.pokemon_types.get(p.id, []):
            b.edge("has_type", pid, f"type:{data.type_names[type_id]}")
        for trait, edge_kind in _TRAIT_EDGES.items():
            value = getattr(p, trait)
            if value:
                b.edge(edge_kind, pid, b.node(trait, value, _label(value)))  # type: ignore[arg-type]
        for role in roles:
            b.edge(
                "has_archetype",
                pid,
                b.node("archetype", role, _label(role), description=archetype_names[role]),
            )

        # Derived battle relationships.
        for type_name, mult in derived.defensive_profile(data, p.id).items():
            kind: EdgeKind = "weak_to" if mult > 1 else "immune_to" if mult == 0 else "resists"
            b.edge(kind, pid, f"type:{type_name}", multiplier=mult)
        for c in derived.counters(data, p.id, COUNTERS_PER_POKEMON):
            b.edge(
                "counters",
                f"pokemon:{c.pokemon_id}",
                pid,
                offense=c.offense.multiplier,
                defense=c.threat.multiplier,
                best_move=c.offense.move,
                threat_move=c.threat.move,
                deals_pct=c.offense.damage_pct,
                takes_pct=c.threat.damage_pct,
            )

    for a, c, sim in derived.all_similar_pairs(data, SIMILAR_PER_POKEMON):
        b.edge(
            "similar_stats",
            f"pokemon:{a}",
            f"pokemon:{c}",
            shape=sim.shape_label,
            total_diff=sim.total_diff,
        )

    # Abilities.
    for ability_name, effect in session.execute(
        select(Ability.name, Ability.short_effect).order_by(Ability.name)
    ):
        b.node("ability", ability_name, _label(ability_name), short_effect=effect)
    for pid, ability_name, hidden in session.execute(
        select(PokemonAbility.pokemon_id, Ability.name, PokemonAbility.is_hidden)
        .join(Ability, Ability.id == PokemonAbility.ability_id)
        .order_by(PokemonAbility.pokemon_id, PokemonAbility.slot)
    ):
        b.edge("has_ability", f"pokemon:{pid}", f"ability:{ability_name}", is_hidden=hidden)

    # Egg groups.
    for pid, group in session.execute(
        select(PokemonEggGroup.pokemon_id, EggGroup.name)
        .join(EggGroup, EggGroup.id == PokemonEggGroup.egg_group_id)
        .order_by(PokemonEggGroup.pokemon_id, EggGroup.name)
    ):
        b.edge("in_egg_group", f"pokemon:{pid}", b.node("egg_group", group, _label(group)))

    # Moves and learnsets (one edge per Pokémon/move; methods collected on the edge).
    move_type: dict[int, str] = {}
    for move in session.scalars(select(Move).order_by(Move.name)):
        type_name = data.type_names[move.type_id]
        move_type[move.id] = type_name
        mid = b.node(
            "move",
            move.name,
            _label(move.name),
            type=type_name,
            damage_class=move.damage_class,
            power=move.power,
        )
        b.edge("move_type", mid, f"type:{type_name}")
    learn_methods: dict[tuple[int, str], list[str]] = {}
    for pid, move_name, method in session.execute(
        select(PokemonMove.pokemon_id, Move.name, PokemonMove.method)
        .join(Move, Move.id == PokemonMove.move_id)
        .order_by(PokemonMove.pokemon_id, Move.name, PokemonMove.method)
    ):
        learn_methods.setdefault((pid, move_name), []).append(method)
    for (pid, move_name), methods in learn_methods.items():
        b.edge("learns", f"pokemon:{pid}", f"move:{move_name}", methods=methods)

    # Evolutions.
    for evo in session.scalars(
        select(Evolution).order_by(Evolution.from_pokemon_id, Evolution.to_pokemon_id)
    ):
        b.edge(
            "evolves_to",
            f"pokemon:{evo.from_pokemon_id}",
            f"pokemon:{evo.to_pokemon_id}",
            trigger=evo.trigger,
            min_level=evo.min_level,
            item=evo.item,
        )

    return b.graph()


_cache: tuple[tuple[str, int, int], Graph] | None = None
# Serialised responses for that graph, by filter: validating and dumping ~9k models takes
# ~0.25 s per request otherwise.
_json_cache: dict[tuple[frozenset[str], frozenset[str]], bytes] = {}
_cache_lock = threading.Lock()


def _reference_version(session: Session) -> tuple[str, int, int]:
    """reference.db's identity: ingestion swaps in a new file and embedding rewrites it, so its
    path, modification time and size change whenever the Pokémon data does."""
    rows = session.execute(text("SELECT name, file FROM pragma_database_list"))
    files = {name: file for name, file in rows}
    path = files.get("ref") or files.get("main") or ""  # "main" when opened on its own
    if not path:  # in-memory
        return ("", 0, 0)
    stat = os.stat(path)
    return (path, stat.st_mtime_ns, stat.st_size)


def _built(session: Session) -> tuple[Graph, bool]:
    """The graph for the current data, built once and reused until reference.db changes, and
    whether it is the shared cached copy.

    A transaction holding its own uncommitted writes (tests seed data that way) isn't reflected in
    the file yet, so it always gets a fresh build. Callers must not mutate the returned graph: it
    is shared."""
    global _cache
    if has_own_writes(session):
        return _build(session), False
    key = _reference_version(session)
    with _cache_lock:
        if _cache is None or _cache[0] != key:
            _cache = (key, _build(session))
            _json_cache.clear()
        return _cache[1], True


def _filter(
    graph: Graph, node_kinds: set[NodeKind] | None, edge_kinds: set[EdgeKind] | None
) -> Graph:
    nodes = [n for n in graph.nodes if not node_kinds or n.kind in node_kinds]
    kept = {n.id for n in nodes}
    edges = [
        e
        for e in graph.edges
        if (not edge_kinds or e.kind in edge_kinds) and e.source in kept and e.target in kept
    ]
    return Graph(nodes=nodes, edges=edges, focus=graph.focus)


def resolve_node_id(session: Session, entity: str) -> str | None:
    """Accept 'pokemon:25', 'type:fire', 'move:surf', a dex number, or a bare name.

    Bare names are tried as Pokémon, then type, ability, move, then any other node kind.
    """
    entity = entity.strip()
    kind, sep, key = entity.partition(":")
    if sep and kind.lower() in NODE_KINDS:
        entity_kind: str | None = kind.lower()
        entity_key = key
    else:
        entity_kind, entity_key = None, entity

    if entity_kind in (None, "pokemon"):
        if entity_key.isdigit():
            if session.get(Pokemon, int(entity_key)):
                return f"pokemon:{int(entity_key)}"
        else:
            pid = session.scalar(
                select(Pokemon.id).where(Pokemon.name == normalize_name(entity_key))
            )
            if pid is not None:
                return f"pokemon:{pid}"
        if entity_kind == "pokemon":
            return None

    slug = normalize_name(entity_key)
    lookups = {
        "type": select(Type.id).where(Type.name == slug),
        "ability": select(Ability.id).where(Ability.name == slug),
        "move": select(Move.id).where(Move.name == slug),
        "egg_group": select(EggGroup.id).where(EggGroup.name == slug),
        "habitat": select(Pokemon.id).where(Pokemon.habitat == slug).limit(1),
        "color": select(Pokemon.id).where(Pokemon.color == slug).limit(1),
        "shape": select(Pokemon.id).where(Pokemon.shape == slug).limit(1),
    }
    for kind_name, stmt in lookups.items():
        if entity_kind in (None, kind_name) and session.scalar(stmt) is not None:
            return f"{kind_name}:{slug}"
    if entity_kind in (None, "archetype") and slug in derived.ARCHETYPES:
        return f"archetype:{slug}"
    return None


def full_graph(
    session: Session,
    node_kinds: set[NodeKind] | None = None,
    edge_kinds: set[EdgeKind] | None = None,
) -> Graph:
    return _filter(_built(session)[0], node_kinds, edge_kinds)


def full_graph_json(
    session: Session,
    node_kinds: set[NodeKind] | None = None,
    edge_kinds: set[EdgeKind] | None = None,
) -> bytes:
    """`full_graph` as JSON, serialised once per data version and filter."""
    graph, shared = _built(session)
    if not shared:
        return _filter(graph, node_kinds, edge_kinds).model_dump_json().encode()
    key = (frozenset(node_kinds or ()), frozenset(edge_kinds or ()))
    with _cache_lock:
        cached = _json_cache.get(key)
    if cached is None:
        cached = _filter(graph, node_kinds, edge_kinds).model_dump_json().encode()
        with _cache_lock:
            _json_cache[key] = cached
    return cached


def neighborhood(
    session: Session,
    entity: str,
    depth: int = 1,
    edge_kinds: set[EdgeKind] | None = None,
) -> Graph | None:
    """Entities within `depth` hops of `entity`, following edges in either direction."""
    focus = resolve_node_id(session, entity)
    if focus is None:
        return None
    depth = max(1, min(depth, MAX_DEPTH))
    graph = _filter(_built(session)[0], None, edge_kinds)

    adjacency: dict[str, list[str]] = {}
    for e in graph.edges:
        adjacency.setdefault(e.source, []).append(e.target)
        adjacency.setdefault(e.target, []).append(e.source)

    seen = {focus}
    frontier = deque([(focus, 0)])
    while frontier:
        node, dist = frontier.popleft()
        if dist == depth:
            continue
        for nxt in adjacency.get(node, []):
            if nxt not in seen:
                seen.add(nxt)
                frontier.append((nxt, dist + 1))

    return Graph(
        nodes=[n for n in graph.nodes if n.id in seen],
        edges=[e for e in graph.edges if e.source in seen and e.target in seen],
        focus=focus,
    )


def evolution_graph(session: Session, pokemon: str) -> Graph | None:
    """The evolution chain containing `pokemon`, as nodes + evolves_to edges only."""
    return neighborhood(session, pokemon, depth=MAX_DEPTH, edge_kinds={"evolves_to"})
