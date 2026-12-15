/**
 * Analysis helpers for the knowledge graph: filters, evolution stages and the path finder.
 * Pure functions over the graph payload, so the canvas only receives ids to show or highlight.
 */

import type { StatKey } from "@/lib/arrangements";
import type { EdgeKind, Graph, GraphEdge, GraphNode } from "@/lib/api";

// --- Evolution stage -------------------------------------------------------------------------

export const STAGES = [
  { id: 0, label: "Basic" },
  { id: 1, label: "Stage 1" },
  { id: 2, label: "Stage 2" },
] as const;

/** Steps from the base of each Pokémon's evolution line (Bulbasaur 0, Ivysaur 1, Venusaur 2). */
export function evolutionStages(graph: Graph): Map<string, number> {
  const parent = new Map<string, string>();
  for (const e of graph.edges) if (e.kind === "evolves_to") parent.set(e.target, e.source);
  const stages = new Map<string, number>();
  for (const n of graph.nodes) {
    if (n.kind !== "pokemon") continue;
    let depth = 0;
    for (let cur = parent.get(n.id); cur && depth < 5; cur = parent.get(cur)) depth++;
    stages.set(n.id, Math.min(depth, 2));
  }
  return stages;
}

// --- Filters ---------------------------------------------------------------------------------

export type Rarity = "all" | "legendary" | "regular";

export interface Filters {
  /** Pokémon with any of these types; empty = every type. */
  types: string[];
  stat: StatKey;
  min: number;
  /** Upper bound; null = no cap. */
  max: number | null;
  rarity: Rarity;
  /** Evolution stages to keep; empty = every stage. */
  stages: number[];
}

export const DEFAULT_FILTERS: Filters = { types: [], stat: "speed", min: 0, max: null, rarity: "all", stages: [] };

export const filtersActive = (f: Filters) =>
  f.types.length > 0 || f.min > 0 || f.max !== null || f.rarity !== "all" || f.stages.length > 0;

export const statOf = (n: GraphNode, k: StatKey) =>
  k === "total" ? (n.data.total ?? 0) : (n.data.stats?.[k] ?? 0);

/** Slider ceiling for a stat: the highest value in the data, rounded up to a multiple of 10. */
export function statCeiling(graph: Graph, k: StatKey): number {
  let top = 0;
  for (const n of graph.nodes) if (n.kind === "pokemon") top = Math.max(top, statOf(n, k));
  return Math.ceil(top / 10) * 10;
}

export function passesFilters(n: GraphNode, f: Filters, stages: Map<string, number>): boolean {
  if (f.types.length && !(n.data.types ?? []).some((t) => f.types.includes(t))) return false;
  const v = statOf(n, f.stat);
  if (v < f.min || (f.max !== null && v > f.max)) return false;
  const rare = Boolean(n.data.is_legendary || n.data.is_mythical);
  if (f.rarity === "legendary" && !rare) return false;
  if (f.rarity === "regular" && rare) return false;
  if (f.stages.length && !f.stages.includes(stages.get(n.id) ?? 0)) return false;
  return true;
}

/** Ids of the Pokémon a filter set keeps, or null when no filter is on (everything shows). */
export function filteredPokemon(graph: Graph, f: Filters, stages: Map<string, number>): Set<string> | null {
  if (!filtersActive(f)) return null;
  return new Set(graph.nodes.filter((n) => n.kind === "pokemon" && passesFilters(n, f, stages)).map((n) => n.id));
}

// --- Path finder -----------------------------------------------------------------------------

export interface GraphPath {
  nodes: string[];
  /** edges[i] links nodes[i] and nodes[i + 1] (in either direction). */
  edges: GraphEdge[];
}

/**
 * Shortest chain of links between two entities (breadth-first), using only the relationship
 * kinds on screen and nodes the current view shows, so the answer is always drawable.
 */
export function findPath(
  graph: Graph,
  from: string,
  to: string,
  edgeKinds: Set<EdgeKind>,
  nodeAllowed: (id: string) => boolean,
): GraphPath | null {
  if (from === to || !nodeAllowed(from) || !nodeAllowed(to)) return null;
  const adjacency = new Map<string, { next: string; edge: GraphEdge }[]>();
  const link = (a: string, b: string, edge: GraphEdge) =>
    adjacency.set(a, [...(adjacency.get(a) ?? []), { next: b, edge }]);
  for (const e of graph.edges) {
    if (!edgeKinds.has(e.kind) || !nodeAllowed(e.source) || !nodeAllowed(e.target)) continue;
    link(e.source, e.target, e);
    link(e.target, e.source, e);
  }

  const cameFrom = new Map<string, { prev: string; edge: GraphEdge }>();
  const queue = [from];
  const seen = new Set([from]);
  while (queue.length) {
    const cur = queue.shift()!;
    if (cur === to) break;
    for (const { next, edge } of adjacency.get(cur) ?? []) {
      if (seen.has(next)) continue;
      seen.add(next);
      cameFrom.set(next, { prev: cur, edge });
      queue.push(next);
    }
  }
  if (!cameFrom.has(to)) return null;

  const nodes = [to];
  const edges: GraphEdge[] = [];
  for (let cur = to; cur !== from; ) {
    const step = cameFrom.get(cur)!;
    edges.unshift(step.edge);
    nodes.unshift(step.prev);
    cur = step.prev;
  }
  return { nodes, edges };
}

// --- Search ----------------------------------------------------------------------------------

/** Entities whose name contains the query: prefix matches first, then Pokémon before the rest. */
export function searchNodes(nodes: GraphNode[], query: string, limit = 8): GraphNode[] {
  const q = query.trim().toLowerCase();
  if (!q) return [];
  const startsFirst = (n: GraphNode) => Number(!n.label.toLowerCase().startsWith(q));
  const pokemonFirst = (n: GraphNode) => Number(n.kind !== "pokemon");
  return nodes
    .filter((n) => n.label.toLowerCase().includes(q))
    .sort((a, b) => startsFirst(a) - startsFirst(b) || pokemonFirst(a) - pokemonFirst(b))
    .slice(0, limit);
}
