/**
 * "Arrange by" layouts for the knowledge graph. Pure functions: graph data in, target positions
 * (plus guide labels like axes and group headers) out. The canvas animates nodes to them.
 */

import type { Graph, GraphNode } from "@/lib/api";
import { NODE_META, STAT_LABELS, TYPE_COLORS, titleCase } from "@/lib/pokemon-style";

export type Arrangement = "network" | "wheel" | "stats" | "families";
export type StatKey = "hp" | "attack" | "defense" | "special_attack" | "special_defense" | "speed" | "total";

export const ARRANGEMENTS: { id: Arrangement; label: string; hint: string }[] = [
  { id: "network", label: "Network", hint: "Clusters by connection" },
  { id: "wheel", label: "Type wheel", hint: "Each Pokémon between its types" },
  { id: "stats", label: "Stat map", hint: "Plot two stats against each other" },
  { id: "families", label: "Families", hint: "Evolution trees, grouped by type" },
];

export const STAT_KEYS: { id: StatKey; label: string }[] = [
  ...Object.entries(STAT_LABELS).map(([id, label]) => ({ id: id as StatKey, label })),
  { id: "total", label: "Total" },
];

export type Point = { x: number; y: number };

export interface Guide {
  id: string;
  label: string;
  position: Point;
  tone: "axis" | "tick" | "header" | "group";
  color?: string;
  /** Type whose symbol is drawn beside the label (group headers). */
  icon?: string;
  /** The node kind this header names: it shows only while some node of that kind does. */
  kind?: GraphNode["kind"];
}

export interface ArrangementResult {
  positions: Map<string, Point>;
  guides: Guide[];
  /** Guide-to-guide lines (axes). */
  lines: { id: string; source: string; target: string }[];
}

// Canonical type order; neighbours on the wheel are the usual type-chart order.
const TYPE_ORDER = Object.keys(TYPE_COLORS);

const pokemonOf = (graph: Graph) => graph.nodes.filter((n) => n.kind === "pokemon");
const radiusOf = (n: GraphNode) => (30 + Math.max(0, (n.data.total ?? 300) - 200) / 14) / 2 + 4;

/** Spread overlapping points apart (spatial hash, a few passes). Mutates and returns `points`. */
export function relaxPoints(points: { id: string; x: number; y: number; r: number }[], pad = 8, passes = 40) {
  const cell = 2 * Math.max(...points.map((p) => p.r)) + pad;
  for (let pass = 0; pass < passes; pass++) {
    const grid = new Map<string, number[]>();
    points.forEach((p, i) => {
      const key = `${Math.floor(p.x / cell)},${Math.floor(p.y / cell)}`;
      grid.set(key, [...(grid.get(key) ?? []), i]);
    });
    let moved = false;
    points.forEach((a, i) => {
      const cx = Math.floor(a.x / cell);
      const cy = Math.floor(a.y / cell);
      for (let gx = cx - 1; gx <= cx + 1; gx++) {
        for (let gy = cy - 1; gy <= cy + 1; gy++) {
          for (const j of grid.get(`${gx},${gy}`) ?? []) {
            if (j <= i) continue;
            const b = points[j];
            let dx = b.x - a.x;
            let dy = b.y - a.y;
            let d = Math.hypot(dx, dy);
            const min = a.r + b.r + pad;
            if (d >= min) continue;
            if (d < 0.01) {
              // Stable nudge for exact duplicates.
              dx = Math.cos(i * 2.399);
              dy = Math.sin(i * 2.399);
              d = 1;
            }
            const push = (min - d) / 2;
            a.x -= (dx / d) * push;
            a.y -= (dy / d) * push;
            b.x += (dx / d) * push;
            b.y += (dy / d) * push;
            moved = true;
          }
        }
      }
    });
    if (!moved) break;
  }
  return points;
}

function relaxed(targets: Map<string, Point>, nodes: GraphNode[], pad = 8): Map<string, Point> {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const points = [...targets].map(([id, p]) => ({
    id,
    x: p.x,
    y: p.y,
    r: byId.get(id)?.kind === "type" ? 50 : radiusOf(byId.get(id)!), // types: large wheel symbols
  }));
  relaxPoints(points, pad);
  return new Map(points.map((p) => [p.id, { x: p.x, y: p.y }]));
}

/**
 * Order the 18 types around the wheel so types that share many dual-type Pokémon sit close
 * together (Grass next to Poison, Normal next to Flying): pair clusters then stay near the rim
 * instead of crossing the middle. Local search by swaps from the canonical order; deterministic.
 */
function wheelOrder(pairs: Map<string, number>): string[] {
  const order = [...TYPE_ORDER];
  const n = order.length;
  const cost = () => {
    const at = new Map(order.map((t, i) => [t, i]));
    let total = 0;
    for (const [key, w] of pairs) {
      const [a, b] = key.split("|");
      const d = Math.abs(at.get(a)! - at.get(b)!);
      total += w * (1 - Math.cos((2 * Math.PI * Math.min(d, n - d)) / n)); // ~ squared chord length
    }
    return total;
  };
  let best = cost();
  for (let improved = true; improved; ) {
    improved = false;
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        [order[i], order[j]] = [order[j], order[i]];
        const c = cost();
        if (c < best - 1e-9) {
          best = c;
          improved = true;
        } else {
          [order[i], order[j]] = [order[j], order[i]];
        }
      }
    }
  }
  return order;
}

/**
 * Types on a circle. Single-type Pokémon cluster around their type's symbol; dual-type Pokémon
 * cluster by type pair, between their two symbols, with equal links to both. The order PokéAPI
 * lists a dual type's types in carries no meaning, so neither type is treated as "home"
 * (Gen 1 has no Pokémon listed Flying-first; all 20 Flying Pokémon are dual types).
 */
export function typeWheel(graph: Graph): ArrangementResult {
  const R = 1300;
  const HOLE = 72; // keep single-type spirals clear of the type symbol itself
  const CELL = 56; // spacing between neighbouring Pokémon in a cluster
  const PAIR_INSET = 0.76; // pair clusters sit inside the ring of single-type clusters
  const GOLDEN = Math.PI * (3 - Math.sqrt(5));

  const clusters = new Map<string, GraphNode[]>(); // "fire" or "fire|flying" (sorted)
  for (const p of pokemonOf(graph)) {
    const types = (p.data.types ?? []).filter((t) => t in TYPE_COLORS);
    if (types.length === 0) continue;
    const key = [...types].sort().join("|");
    clusters.set(key, [...(clusters.get(key) ?? []), p]);
  }
  const pairs = new Map([...clusters].filter(([k]) => k.includes("|")).map(([k, v]) => [k, v.length]));

  const typePos = new Map<string, Point>();
  wheelOrder(pairs).forEach((t, i) => {
    const a = -Math.PI / 2 + (i / TYPE_ORDER.length) * Math.PI * 2;
    typePos.set(t, { x: R * Math.cos(a), y: R * Math.sin(a) });
  });
  const targets = new Map<string, Point>();
  for (const [t, p] of typePos) targets.set(`type:${t}`, p);

  const byDex = (p: GraphNode, q: GraphNode) => (p.data.dex_id ?? 0) - (q.data.dex_id ?? 0);
  for (const [key, members] of clusters) {
    const [a, b] = key.split("|").map((t) => typePos.get(t)!);
    const center = b
      ? { x: ((a.x + b.x) / 2) * PAIR_INSET, y: ((a.y + b.y) / 2) * PAIR_INSET }
      : a;
    const hole = b ? 0 : HOLE;
    // Sunflower spiral: evenly packed, innermost spots first, in Pokédex order.
    [...members].sort(byDex).forEach((p, i) => {
      const r = Math.sqrt(hole * hole + ((i + 0.5) * CELL * CELL) / Math.PI);
      const angle = i * GOLDEN;
      targets.set(p.id, { x: center.x + r * Math.cos(angle), y: center.y + r * Math.sin(angle) });
    });
  }

  const nodes = graph.nodes.filter((n) => targets.has(n.id));
  return { positions: relaxed(targets, nodes, 6), guides: [], lines: [] };
}

/** Scatter plot of two stats. Positions are approximate after de-overlapping. */
export function statMap(graph: Graph, xKey: StatKey, yKey: StatKey): ArrangementResult {
  const W = 2600;
  const H = 1700;
  const stat = (n: GraphNode, k: StatKey) =>
    k === "total" ? (n.data.total ?? 0) : (n.data.stats?.[k] ?? 0);
  const pokemon = pokemonOf(graph);
  const range = (k: StatKey) => {
    const vals = pokemon.map((p) => stat(p, k));
    const lo = Math.floor(Math.min(...vals) / 10) * 10;
    const hi = Math.ceil(Math.max(...vals) / 10) * 10;
    return { lo, hi: hi === lo ? lo + 10 : hi };
  };
  const rx = range(xKey);
  const ry = range(yKey);
  const sx = (v: number) => ((v - rx.lo) / (rx.hi - rx.lo)) * W;
  const sy = (v: number) => H - ((v - ry.lo) / (ry.hi - ry.lo)) * H;

  const targets = new Map<string, Point>();
  for (const p of pokemon) targets.set(p.id, { x: sx(stat(p, xKey)), y: sy(stat(p, yKey)) });

  const label = (k: StatKey) => STAT_KEYS.find((s) => s.id === k)?.label ?? k;
  const guides: Guide[] = [
    { id: "guide:origin", label: "", position: { x: -60, y: H + 60 }, tone: "axis" },
    { id: "guide:x-end", label: `${label(xKey)} →`, position: { x: W + 60, y: H + 60 }, tone: "axis" },
    { id: "guide:y-end", label: `↑ ${label(yKey)}`, position: { x: -60, y: -60 }, tone: "axis" },
  ];
  const ticks = 5;
  for (let i = 0; i <= ticks; i++) {
    const vx = Math.round(rx.lo + ((rx.hi - rx.lo) * i) / ticks);
    const vy = Math.round(ry.lo + ((ry.hi - ry.lo) * i) / ticks);
    guides.push({ id: `guide:xt${i}`, label: String(vx), position: { x: sx(vx), y: H + 110 }, tone: "tick" });
    guides.push({ id: `guide:yt${i}`, label: String(vy), position: { x: -130, y: sy(vy) }, tone: "tick" });
  }
  return {
    positions: relaxed(targets, pokemon, 2),
    guides,
    lines: [
      { id: "guide:x-axis", source: "guide:origin", target: "guide:x-end" },
      { id: "guide:y-axis", source: "guide:origin", target: "guide:y-end" },
    ],
  };
}

/** Evolution families as left-to-right trees, grouped by the base form's primary type. */
export function families(graph: Graph): ArrangementResult {
  const pokemon = pokemonOf(graph);
  const byId = new Map(pokemon.map((p) => [p.id, p]));
  const children = new Map<string, string[]>();
  const hasParent = new Set<string>();
  for (const e of graph.edges) {
    if (e.kind !== "evolves_to" || !byId.has(e.source) || !byId.has(e.target)) continue;
    children.set(e.source, [...(children.get(e.source) ?? []), e.target]);
    hasParent.add(e.target);
  }
  const dex = (id: string) => byId.get(id)?.data.dex_id ?? 0;
  const roots = pokemon.filter((p) => !hasParent.has(p.id)).sort((a, b) => dex(a.id) - dex(b.id));

  const COL = 170;
  const ROW = 92;
  const BLOCK_WIDTH = 1150; // families wrap inside a type's block at this width
  const HEADER = 110; // space above a block's first row for its type header
  const GAP = { x: 170, y: 150 }; // between blocks

  // Lay out one family relative to (0,0); returns its size. Branches become a tree; a Pokémon with
  // many leaf evolutions (Eevee) gets them in a ring around it instead of a tall column.
  const FAN_MIN = 5;
  const layoutFamily = (root: string, out: Map<string, Point>) => {
    let nextY = 0; // top of the next free row
    let maxX = 0;
    let maxY = 0;
    const put = (id: string, p: Point) => {
      out.set(id, p);
      maxX = Math.max(maxX, p.x);
      maxY = Math.max(maxY, p.y);
    };
    const place = (id: string, x: number): number => {
      const kids = (children.get(id) ?? []).sort((a, b) => dex(a) - dex(b));
      if (kids.length === 0) {
        const y = nextY;
        nextY += ROW;
        put(id, { x, y });
        return y;
      }
      if (kids.length >= FAN_MIN && kids.every((k) => !children.get(k)?.length)) {
        const r = Math.max(COL * 0.8, (kids.length * 62) / (2 * Math.PI));
        const center = { x: x + r, y: nextY + r };
        put(id, center);
        kids.forEach((k, i) => {
          const a = -Math.PI / 2 + (i / kids.length) * Math.PI * 2;
          put(k, { x: center.x + r * Math.cos(a), y: center.y + r * Math.sin(a) });
        });
        nextY += 2 * r + ROW;
        return center.y;
      }
      const ys = kids.map((k) => place(k, x + COL));
      const y = (Math.min(...ys) + Math.max(...ys)) / 2;
      put(id, { x, y });
      return y;
    };
    place(root, 0);
    return { width: maxX, height: maxY };
  };

  const groups = new Map<string, string[]>();
  for (const r of roots) {
    const t = r.data.types?.[0] ?? "normal";
    groups.set(t, [...(groups.get(t) ?? []), r.id]);
  }

  // 1. Each type's families become a block: families flow left to right, wrapping at BLOCK_WIDTH.
  type Block = { type: string; width: number; height: number; positions: Map<string, Point> };
  const blocks: Block[] = [];
  for (const t of TYPE_ORDER) {
    const rootsHere = groups.get(t);
    if (!rootsHere) continue;
    const positions = new Map<string, Point>();
    let x = 0;
    let y = HEADER;
    let rowHeight = 0;
    let width = 0;
    for (const root of rootsHere) {
      const local = new Map<string, Point>();
      const size = layoutFamily(root, local);
      if (x > 0 && x + size.width > BLOCK_WIDTH) {
        x = 0;
        y += rowHeight + ROW;
        rowHeight = 0;
      }
      for (const [id, p] of local) positions.set(id, { x: x + p.x, y: y + p.y });
      width = Math.max(width, x + size.width);
      x += size.width + COL;
      rowHeight = Math.max(rowHeight, size.height);
    }
    blocks.push({ type: t, width, height: y + rowHeight, positions });
  }

  // 2. Masonry: pick a column count that gives a roughly screen-shaped (16:10) result, then drop
  // each block into the currently shortest column.
  const area = blocks.reduce((sum, b) => sum + (b.width + GAP.x) * (b.height + GAP.y), 0);
  const columnWidth = Math.max(...blocks.map((b) => b.width)) + GAP.x;
  const columns = Math.max(1, Math.round(Math.sqrt(area * 1.6) / columnWidth));
  const heights = new Array<number>(columns).fill(0);

  const positions = new Map<string, Point>();
  const guides: Guide[] = [];
  for (const b of blocks) {
    const col = heights.indexOf(Math.min(...heights));
    const ox = col * columnWidth;
    const oy = heights[col];
    for (const [id, p] of b.positions) positions.set(id, { x: ox + p.x, y: oy + p.y });
    guides.push({
      id: `guide:header-${b.type}`,
      label: titleCase(b.type),
      position: { x: ox - 10, y: oy + 10 },
      tone: "header",
      color: TYPE_COLORS[b.type],
      icon: b.type,
    });
    heights[col] += b.height + GAP.y;
  }
  return { positions, guides, lines: [] };
}

// Trait groups on the network's shelf, each in a reading order that keeps related values
// together (water egg groups side by side, colors along the spectrum, bodies from simple to
// complex). Values missing from a list sort after it, alphabetically.
const SHELF: { kind: GraphNode["kind"]; order: string[] }[] = [
  {
    kind: "habitat",
    order: ["grassland", "forest", "waters-edge", "sea", "cave", "mountain", "rough-terrain", "urban", "rare"],
  },
  {
    kind: "egg_group",
    order: [
      "monster", "ground", "bug", "flying", "fairy", "plant", "humanshape", "water1", "water2",
      "water3", "mineral", "indeterminate", "dragon", "ditto", "no-eggs",
    ], // prettier-ignore
  },
  {
    kind: "shape",
    order: [
      "ball", "blob", "squiggle", "fish", "tentacles", "arms", "legs", "upright", "humanoid",
      "quadruped", "wings", "bug-wings", "heads", "armor",
    ], // prettier-ignore
  },
  {
    kind: "color",
    order: ["red", "pink", "yellow", "brown", "green", "blue", "purple", "white", "gray", "black"],
  },
  {
    kind: "archetype",
    order: [
      "speedster", "physical-sweeper", "special-sweeper", "glass-cannon", "physical-wall",
      "special-wall", "hp-tank", "all-rounder", "developing",
    ], // prettier-ignore
  },
];
const SHELF_COLS = 4;
const SHELF_CELL = { x: 78, y: 72 };
const SHELF_HEADER = 52; // header line to the first row
const SHELF_GAP = { x: 90, y: 56 };
const SHELF_MARGIN = 200; // between the shelf and the network

/**
 * The network layout leaves egg groups, habitats, body shapes, colors and battle roles out (each
 * links to dozens of Pokémon), so on their own they'd scatter in a loose grid. Instead, shelve
 * them beside the network in labeled blocks, one per kind, stacked into columns no taller than
 * the network itself. `placed` holds the network's current positions.
 */
export function traitShelf(graph: Graph, placed: Map<string, Point>): ArrangementResult {
  const shelved = new Set(SHELF.map((s) => s.kind));
  const kindOf = new Map(graph.nodes.map((n) => [n.id, n.kind]));
  let x1 = Infinity, y1 = Infinity, y2 = -Infinity; // prettier-ignore
  for (const [id, p] of placed) {
    const kind = kindOf.get(id);
    if (!kind || shelved.has(kind)) continue;
    x1 = Math.min(x1, p.x);
    y1 = Math.min(y1, p.y);
    y2 = Math.max(y2, p.y);
  }
  if (!Number.isFinite(x1)) return { positions: new Map(), guides: [], lines: [] };

  const blocks = SHELF.map(({ kind, order }) => {
    const rank = (key: string) => (order.includes(key) ? order.indexOf(key) : order.length);
    const ids = graph.nodes
      .filter((n) => n.kind === kind)
      .map((n) => n.id)
      .sort((a, b) => {
        const ka = a.slice(kind.length + 1), kb = b.slice(kind.length + 1); // prettier-ignore
        return rank(ka) - rank(kb) || ka.localeCompare(kb);
      });
    return { kind, ids, height: SHELF_HEADER + Math.ceil(ids.length / SHELF_COLS) * SHELF_CELL.y };
  }).filter((b) => b.ids.length > 0);

  // Fill columns top to bottom, starting a new one once the network's height is used up.
  const columns: (typeof blocks)[] = [[]];
  let used = 0;
  for (const b of blocks) {
    if (used > 0 && used + b.height > y2 - y1) {
      columns.push([]);
      used = 0;
    }
    columns[columns.length - 1].push(b);
    used += b.height + SHELF_GAP.y;
  }

  const columnWidth = (SHELF_COLS - 1) * SHELF_CELL.x + SHELF_GAP.x + 60;
  const left = x1 - SHELF_MARGIN - columns.length * columnWidth;
  const positions = new Map<string, Point>();
  const guides: Guide[] = [];
  columns.forEach((column, c) => {
    const ox = left + c * columnWidth;
    let oy = y1;
    for (const b of column) {
      guides.push({
        id: `guide:shelf-${b.kind}`,
        label: NODE_META[b.kind].plural,
        position: { x: ox - 18, y: oy },
        tone: "group",
        color: NODE_META[b.kind].color,
        kind: b.kind,
      });
      b.ids.forEach((id, i) => {
        positions.set(id, {
          x: ox + (i % SHELF_COLS) * SHELF_CELL.x,
          y: oy + SHELF_HEADER + Math.floor(i / SHELF_COLS) * SHELF_CELL.y,
        });
      });
      oy += b.height + SHELF_GAP.y;
    }
  });
  return { positions, guides, lines: [] };
}

/** Which node kinds each arrangement shows (others are hidden while it's active). */
export function showsKind(arrangement: Arrangement, kind: GraphNode["kind"]): boolean {
  if (arrangement === "network") return true;
  if (arrangement === "wheel") return kind === "pokemon" || kind === "type";
  return kind === "pokemon";
}
