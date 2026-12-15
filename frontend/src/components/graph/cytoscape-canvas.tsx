"use client";

import cytoscape, {
  type Core,
  type EdgeSingular,
  type ElementDefinition,
  type NodeSingular,
  type StylesheetJson,
} from "cytoscape";
import fcose from "cytoscape-fcose";
import { useEffect, useEffectEvent, useMemo, useRef, useState } from "react";

import { EntityGlyph } from "@/components/graph/entity-glyph";
import { Minimap } from "@/components/graph/minimap";
import { Territories } from "@/components/graph/territories";
import type { GraphPath } from "@/lib/graph-analysis";
import { MAX_SETTLE_MS, collide, rippleStep, type Body } from "@/lib/graph-physics";
import {
  families,
  showsKind,
  statMap,
  traitShelf,
  typeWheel,
  type Arrangement,
  type ArrangementResult,
  type StatKey,
} from "@/lib/arrangements";
import type { EdgeKind, Graph, GraphNode } from "@/lib/api";
import {
  EDGE_META,
  HOLO,
  LAYOUT_EDGES,
  NODE_META,
  SPECIES_COLORS,
  prefersReducedMotion,
  readableTextOn,
  spriteUrl,
  titleCase,
  typeColor,
  typeIconUrl,
} from "@/lib/pokemon-style";
import { isTrait, traitIconUrl } from "@/lib/trait-icons";
import bakedLayout from "@/lib/graph-layout.json";

cytoscape.use(fcose);

interface Props {
  graph: Graph;
  visibleEdgeKinds: Set<EdgeKind>;
  focusId: string | null;
  onSelect: (id: string | null) => void;
  /** Floating panels covering the canvas edges (desktop only); fits keep content clear of them. */
  insetLeft: number;
  insetRight: number;
  /** Phones: the details sheet covers the bottom 62% of the canvas. */
  sheetOpen: boolean;
  arrangement: Arrangement;
  statAxes: { x: StatKey; y: StatKey };
  /** Pokémon the filters keep; null = no filter. */
  filtered: Set<string> | null;
  /** Types picked in the filters (empty = all). Other types stay visible but muted. */
  typeFilter: string[];
  /** Highlighted connection from the path finder (takes over from focus while set). */
  path: GraphPath | null;
  /** Pokémon picked for comparison (marked on the map). */
  compareIds: string[];
  /** Shift-click on a Pokémon adds it to / removes it from the comparison. */
  onCompareToggle: (id: string) => void;
  territories: boolean;
}

const DESKTOP_MIN_WIDTH = 768;

type Box = { x1: number; y1: number; w: number; h: number };
type Point = { x: number; y: number };

/** Bounding box of nodes at given (possibly future) positions, padded for node size + label. */
function boxOf(nodes: NodeSingular[], positionOf: (n: NodeSingular) => Point): Box {
  let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity; // prettier-ignore
  for (const n of nodes) {
    const { x, y } = positionOf(n);
    const kind = n.data("kind");
    if (kind === "guide") {
      // Guide labels sit to the right of their anchor (axis names, ticks, group headers):
      // include the text's estimated extent so fits never clip it.
      const font = (n.data("fontSize") as number) ?? 20;
      const icon = n.data("icon") ? 92 : 0;
      x1 = Math.min(x1, x - 8);
      x2 = Math.max(x2, x + icon + String(n.data("label") ?? "").length * font * 0.62 + 8);
      y1 = Math.min(y1, y - Math.max(font, icon) * 0.7);
      y2 = Math.max(y2, y + Math.max(font, icon) * 0.7);
      continue;
    }
    const rim = n.hasClass("rim"); // large wheel symbols with a 26px label
    const r = (kind === "type" ? (rim ? 52 : 40) : ((n.data("size") as number) ?? 0) / 2) + 6;
    x1 = Math.min(x1, x - r);
    x2 = Math.max(x2, x + r);
    y1 = Math.min(y1, y - r);
    y2 = Math.max(y2, y + r + (rim ? 40 : 14)); // label below
  }
  return { x1, y1, w: Math.max(1, x2 - x1), h: Math.max(1, y2 - y1) };
}

/** Like cy.fit, but centred in the area not covered by floating panels. */
function fitTarget(
  cy: Core,
  bb: Box,
  padding: number,
  insets: { left: number; right: number; sheet: boolean },
) {
  const width = cy.width();
  const height = cy.height();
  const { left, right } = width >= DESKTOP_MIN_WIDTH ? insets : { left: 0, right: 0 };
  // Desktop: the legend bar along the bottom edge. Phones: the details sheet, when open.
  const bottom = width >= DESKTOP_MIN_WIDTH ? 56 : insets.sheet ? height * 0.62 + 8 : 0;
  const availW = Math.max(120, width - left - right - padding * 2);
  const availH = Math.max(120, height - bottom - padding * 2);
  const zoom = Math.min(
    cy.maxZoom(),
    Math.max(cy.minZoom(), Math.min(availW / Math.max(bb.w, 1), availH / Math.max(bb.h, 1))),
  );
  return {
    zoom,
    pan: {
      x: left + padding + (availW - bb.w * zoom) / 2 - bb.x1 * zoom,
      y: padding + (availH - bb.h * zoom) / 2 - bb.y1 * zoom,
    },
  };
}

function nodeColor(n: GraphNode): string {
  const key = n.id.slice(n.kind.length + 1);
  switch (n.kind) {
    case "pokemon":
      return typeColor(n.data.types?.[0]);
    case "type":
      return typeColor(key);
    case "move":
      return typeColor(n.data.type);
    case "color":
      return SPECIES_COLORS[key] ?? NODE_META.color.color;
    default:
      return NODE_META[n.kind].color;
  }
}

function nodeSize(n: GraphNode): number {
  if (n.kind === "pokemon") return 30 + Math.max(0, (n.data.total ?? 300) - 200) / 14;
  if (n.kind === "move") return 9;
  if (n.kind === "ability") return 13;
  return 22;
}

/** All the graph's nodes, and only the edges of `edgeKinds` (more are added as lenses turn on). */
function toElements(graph: Graph, edgeKinds: Set<EdgeKind>): ElementDefinition[] {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const nodes = graph.nodes.map((n) => ({
    data: {
      id: n.id,
      label: n.label,
      kind: n.kind,
      color: nodeColor(n),
      size: nodeSize(n),
      textColor: n.kind === "type" ? readableTextOn(nodeColor(n)) : HOLO.starlight,
      ...(n.kind === "pokemon" && n.data.dex_id
        ? {
            sprite: spriteUrl(n.data.dex_id),
            types: n.data.types ?? [],
            // Split ring: first half primary type, second half secondary (or primary again).
            ring1: typeColor(n.data.types?.[0]),
            ring2: typeColor(n.data.types?.[1] ?? n.data.types?.[0]),
          }
        : {}),
      ...(n.kind === "type" ? { icon: typeIconUrl(n.id.slice("type:".length)) } : {}),
      ...(isTrait(n.kind) ? { icon: traitIconUrl(n.kind, n.id.slice(n.kind.length + 1)) } : {}),
    },
  }));
  return [...nodes, ...toEdgeElements(graph, edgeKinds, byId)];
}

function toEdgeElements(
  graph: Graph,
  kinds: Set<EdgeKind>,
  byId = new Map(graph.nodes.map((n) => [n.id, n])),
): ElementDefinition[] {
  return graph.edges
    .filter((e) => kinds.has(e.kind))
    .map((e) => {
      // Structural type spokes glow in the type's own color; everything else uses its relationship color.
      const typeEnd =
        e.kind === "has_type" || e.kind === "move_type" ? byId.get(e.target) : undefined;
      return {
        data: {
          id: e.id,
          source: e.source,
          target: e.target,
          kind: e.kind,
          color: typeEnd ? nodeColor(typeEnd) : EDGE_META[e.kind].color,
        },
      };
    });
}

function buildStyle(fontBody: string, fontDisplay: string): StylesheetJson {
  return [
    {
      selector: "node",
      style: {
        label: "data(label)",
        "font-family": fontBody,
        "font-size": 8,
        color: HOLO.starlight,
        "text-valign": "bottom",
        "text-margin-y": 4,
        "min-zoomed-font-size": 8,
        "text-outline-color": HOLO.void,
        "text-outline-width": 2,
        "text-outline-opacity": 0.9,
        width: "data(size)",
        height: "data(size)",
        "background-color": "data(color)",
        "border-width": 0,
        "underlay-color": "data(color)",
        "underlay-opacity": 0,
        "underlay-padding": 6,
        "underlay-shape": "ellipse",
        "transition-property": "opacity, underlay-opacity",
        "transition-duration": 180,
      },
    },
    {
      selector: 'node[kind = "pokemon"]',
      style: {
        "background-color": HOLO.nebula,
        "background-image": "data(sprite)",
        "background-fit": "contain",
        "background-clip": "node",
        "background-image-smoothing": "no",
        "background-image-crossorigin": "anonymous",
        // Type ring as a donut: both halves show a dual type at a glance.
        "pie-size": "100%",
        "pie-hole": "80%",
        "pie-start-angle": "90deg",
        "pie-1-background-color": "data(ring1)",
        "pie-1-background-size": 50,
        "pie-2-background-color": "data(ring2)",
        "pie-2-background-size": 50,
        "underlay-opacity": 0.09,
        "font-size": 10,
        "font-weight": 600,
        "min-zoomed-font-size": 9, // names appear once you zoom in; sprites carry the overview
      },
    },
    {
      selector: 'node[kind = "type"]',
      style: {
        width: 44,
        height: 44,
        "background-image": "data(icon)",
        "background-fit": "cover",
        "background-opacity": 0,
        "font-family": fontDisplay,
        "font-size": 13,
        "font-weight": 700,
        "min-zoomed-font-size": 7,
        "text-margin-y": 6,
        "underlay-opacity": 0.2,
        "underlay-padding": 7,
      },
    },
    {
      selector: 'node[kind = "guide"]',
      style: {
        width: 1,
        height: 1,
        "background-opacity": 0,
        label: "data(label)",
        "font-family": fontDisplay,
        "font-size": "data(fontSize)",
        "font-weight": 600,
        color: "data(guideColor)",
        "text-valign": "center",
        "text-halign": "right",
        "min-zoomed-font-size": 0,
        "underlay-opacity": 0,
        events: "no",
      },
    },
    {
      // Group headers carry their type's symbol, with the name to its right.
      selector: 'node[kind = "guide"][icon]',
      style: {
        width: 80,
        height: 80,
        "background-image": "data(icon)",
        "background-fit": "cover",
        "background-opacity": 0,
        "text-margin-x": 12,
      },
    },
    {
      selector: 'edge[kind = "guide"]',
      style: { width: 2, "line-color": "#8A90B8", opacity: 0.45, "curve-style": "straight", events: "no" },
    },
    { selector: 'node[kind = "ability"]', style: { shape: "diamond", "font-size": 7 } },
    { selector: 'node[kind = "move"]', style: { "font-size": 6, "min-zoomed-font-size": 10 } },
    {
      // Egg groups, habitats, body shapes and battle roles: a picture on a disc of the kind's color.
      selector: 'node[kind = "egg_group"], node[kind = "habitat"], node[kind = "shape"], node[kind = "archetype"]',
      style: {
        width: 30,
        height: 30,
        "background-image": "data(icon)",
        "background-fit": "cover",
        "background-opacity": 0,
        "underlay-opacity": 0.15,
        "underlay-padding": 4,
      },
    },
    {
      selector: 'node[kind = "color"]',
      style: { "border-width": 1.5, "border-color": "rgba(232,236,255,0.5)" },
    },
    { selector: 'node[kind = "archetype"]', style: { "underlay-opacity": 0.25 } },
    {
      selector: "edge",
      style: {
        width: 1,
        "line-color": "data(color)",
        opacity: 0.32,
        "curve-style": "haystack",
        "haystack-radius": 0,
        "transition-property": "opacity, width",
        "transition-duration": 180,
      },
    },
    { selector: 'edge[kind = "learns"]', style: { opacity: 0.1 } },
    { selector: 'edge[kind = "has_ability"]', style: { opacity: 0.25 } },
    {
      selector: 'edge[kind = "evolves_to"], edge[kind = "counters"]',
      style: {
        width: 2.2,
        opacity: 0.85,
        "curve-style": "bezier",
        "target-arrow-shape": "triangle",
        "target-arrow-color": "data(color)",
        "arrow-scale": 0.9,
      },
    },
    {
      selector:
        'edge[kind = "super_effective"], edge[kind = "not_very_effective"], edge[kind = "no_effect"]',
      style: {
        "curve-style": "bezier",
        "target-arrow-shape": "triangle",
        "target-arrow-color": "data(color)",
        "arrow-scale": 0.7,
        opacity: 0.55,
      },
    },
    {
      selector: 'edge[kind = "immune_to"], edge[kind = "similar_stats"]',
      style: { "line-style": "dashed", "line-dash-pattern": [4, 4] },
    },
    { selector: 'edge[kind = "no_effect"]', style: { "line-style": "dotted" } },
    { selector: "edge.quiet", style: { opacity: 0.07 } },
    {
      selector: "node.rim",
      style: {
        width: 92,
        height: 92,
        "font-size": 26,
        "min-zoomed-font-size": 0,
        "text-margin-y": 10,
        "underlay-padding": 12,
      },
    },
    { selector: ".hidden", style: { display: "none" } },
    // Types outside a type filter (and their links): present, but in the background.
    { selector: "node.muted", style: { opacity: 0.3, "underlay-opacity": 0 } },
    { selector: "edge.muted", style: { opacity: 0.08 } },
    { selector: ".faded", style: { opacity: 0.035, "underlay-opacity": 0, "text-opacity": 0 } },
    { selector: "edge.hood", style: { opacity: 0.95, width: 2 } },
    { selector: "node.hood, node.path, node.focus", style: { opacity: 1 } },
    { selector: "edge.path", style: { width: 4, opacity: 1, "z-index": 30 } },
    {
      selector: "node.path",
      style: { "underlay-opacity": 0.5, "underlay-padding": 10, "min-zoomed-font-size": 0, "z-index": 25 },
    },
    {
      selector: "node.compare",
      style: { "border-width": 3, "border-color": HOLO.magenta, "border-opacity": 0.95 },
    },
    { selector: "node.hover", style: { "underlay-opacity": 0.5 } },
    {
      selector: "node.focus",
      style: {
        "underlay-color": HOLO.cyan,
        "underlay-opacity": 0.55,
        "underlay-padding": 12,
        "border-color": HOLO.cyan,
        "z-index": 20,
      },
    },
  ];
}

function cssVar(name: string, fallback: string): string {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

// --- Collisions -------------------------------------------------------------------------------
// The physics itself is in lib/graph-physics (plain numbers, tested); these read nodes into it.

/** Collision radius: the drawn node plus room for its glow. Type pills are wide, so use half. */
function radiusOf(n: NodeSingular): number {
  if (n.data("kind") === "type") return n.hasClass("rim") ? 52 : 40; // rim: large wheel symbols
  return (n.data("size") as number) / 2 + 4;
}

/** The nodes collisions consider (shown, not faded, not guide labels), as bodies. */
function readBodies(cy: Core): { nodes: NodeSingular[]; bodies: Body[] } {
  const nodes = cy
    .nodes()
    .filter((n) => !n.hasClass("hidden") && !n.hasClass("faded") && n.data("kind") !== "guide")
    .toArray() as NodeSingular[];
  const bodies = nodes.map((n) => {
    const { x, y } = n.position();
    return { id: n.id(), x, y, r: radiusOf(n) };
  });
  return { nodes, bodies };
}

/** Move the nodes whose bodies moved (call inside cy.batch). */
function writeBodies(nodes: NodeSingular[], bodies: Body[]): void {
  bodies.forEach((b, i) => {
    const p = nodes[i].position();
    if (p.x !== b.x || p.y !== b.y) nodes[i].position({ x: b.x, y: b.y });
  });
}

/**
 * Where the time to a usable graph goes, as performance measures (DevTools > Performance >
 * Timings) and, in development, one console table. Marks are set by GraphExplorer (fetch) and
 * the build effect below.
 */
function reportGraphTimings(): void {
  const span = (name: string, start: string, end: string) => {
    try {
      return Math.round(performance.measure(name, start, end).duration);
    } catch {
      return null; // a mark is missing (e.g. a rebuild without a fetch)
    }
  };
  const timings = {
    "fetch graph": span("graph: fetch", "graph:fetch", "graph:fetched"),
    "fetched → canvas starts": span("graph: wait", "graph:fetched", "graph:build"),
    "build elements": span("graph: build", "graph:build", "graph:layout"),
    "fcose layout": span("graph: layout", "graph:layout", "graph:relax"),
    "overlap cleanup": span("graph: relax", "graph:relax", "graph:ready"),
    "navigation → ready": Math.round(performance.getEntriesByName("graph:ready").at(-1)?.startTime ?? 0),
  };
  if (process.env.NODE_ENV === "development") console.table(timings);
}

// Saved network layouts (this browser only), by what was laid out. Bump the version when the
// layout options or the overlap cleanup change, so old maps aren't reused (and in
// desktop/scripts/bake-graph-layout.cjs, which reads it, then re-bake).
const LAYOUT_CACHE = "graph-layout:v3";

// The network layout shipped with the app (desktop/scripts/bake-graph-layout.cjs), so a first
// visit opens on the same map at once instead of laying out ~7 s in the browser. Used while its
// key matches the graph; `?relayout` ignores it (that's how the bake lays out afresh).
const BAKED_LAYOUT: { key: string; positions: Record<string, number[]> } = bakedLayout;

// The type whose cluster the network layout keeps in the middle of the map.
const CENTER_TYPE = "type:fire";

/** A short fingerprint of the laid-out elements: same nodes and layout edges, same key. */
function layoutCacheKey(els: cytoscape.CollectionReturnValue): string {
  const ids = els.map((e) => e.id()).sort().join("|");
  let h = 0x811c9dc5; // FNV-1a
  for (let i = 0; i < ids.length; i++) h = Math.imul(h ^ ids.charCodeAt(i), 0x01000193);
  return `${(h >>> 0).toString(36)}:${els.length}`;
}

function loadLayout(key: string): Record<string, [number, number]> | null {
  try {
    const raw = localStorage.getItem(LAYOUT_CACHE);
    const saved = raw ? (JSON.parse(raw) as { key: string; positions: Record<string, [number, number]> }) : null;
    return saved?.key === key ? saved.positions : null;
  } catch {
    return null; // storage blocked or corrupt: lay out from scratch
  }
}

function saveLayout(key: string, cy: Core): void {
  const positions: Record<string, [number, number]> = {};
  cy.nodes().forEach((n) => {
    const { x, y } = n.position();
    positions[n.id()] = [Math.round(x * 10) / 10, Math.round(y * 10) / 10];
  });
  try {
    localStorage.setItem(LAYOUT_CACHE, JSON.stringify({ key, positions }));
  } catch {
    // storage full or blocked: the next visit lays out again
  }
}

/** A header that names a node kind (the trait shelf's "Habitats"…) shows only while that kind does. */
function syncGuides(cy: Core): void {
  cy.nodes('[kind = "guide"][forKind]').forEach((g) => {
    const shown = cy.nodes(`[kind = "${g.data("forKind")}"]`).not(".hidden").nonempty();
    g.toggleClass("hidden", !shown);
  });
}

/** One-off cleanup after layout: separate nodes the layout left overlapping. */
function relaxOverlaps(cy: Core, passes = 12): void {
  const { nodes, bodies } = readBodies(cy);
  const all = bodies.map((_, i) => i);
  for (let i = 0; i < passes; i++) {
    if (!collide(bodies, all, -1, 1, null)) break;
  }
  cy.batch(() => writeBodies(nodes, bodies));
}

/**
 * Target positions that arrange a focused node's neighbours in rings around it: entities
 * (types, abilities, traits…) on the inner ring, Pokémon on the outer ring.
 */
function egoTargets(center: Point, focusId: string, neighbours: NodeSingular[]): Map<string, Point> {
  const byLabel = (a: NodeSingular, b: NodeSingular) =>
    String(a.data("kind")).localeCompare(String(b.data("kind"))) ||
    String(a.data("label")).localeCompare(String(b.data("label")));
  const inner = neighbours.filter((n) => n.data("kind") !== "pokemon").sort(byLabel);
  const outer = neighbours.filter((n) => n.data("kind") === "pokemon").sort(byLabel);
  const ring = (count: number, spacing: number, min: number) =>
    Math.max(min, (count * spacing) / (2 * Math.PI));

  const r1 = ring(inner.length, 88, 120);
  const r2 = inner.length ? Math.max(r1 + 95, ring(outer.length, 62, 0)) : ring(outer.length, 62, 120);
  const targets = new Map<string, Point>([[focusId, center]]);
  const place = (nodes: NodeSingular[], radius: number, offset: number) =>
    nodes.forEach((n, i) => {
      const angle = -Math.PI / 2 + offset + (i / nodes.length) * Math.PI * 2;
      targets.set(n.id(), {
        x: center.x + radius * Math.cos(angle),
        y: center.y + radius * Math.sin(angle),
      });
    });
  place(inner, r1, 0);
  place(outer, r2, outer.length ? Math.PI / outer.length : 0);
  return targets;
}

export default function CytoscapeCanvas({
  graph,
  visibleEdgeKinds,
  focusId,
  onSelect,
  insetLeft,
  insetRight,
  sheetOpen,
  arrangement,
  statAxes,
  filtered,
  typeFilter,
  path,
  compareIds,
  onCompareToggle,
  territories,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const handleCompare = useEffectEvent((id: string) => onCompareToggle(id));
  const [cy, setCy] = useState<Core | null>(null);
  // Original layout positions of nodes currently pulled into a focus ring.
  const homeRef = useRef(new Map<string, Point>());
  const [hover, setHover] = useState<{ id: string; x: number; y: number; r: number } | null>(null);
  // Canvas size, so fits re-run when the window or a pushed side panel changes the room we have.
  const [size, setSize] = useState({ w: 0, h: 0 });
  const handleSelect = useEffectEvent((id: string | null) => onSelect(id));
  const nodesById = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph]);
  const prevArrangementRef = useRef<Arrangement>("network");
  const networkPosRef = useRef<Map<string, Point> | null>(null);
  // Destinations of an in-flight arrangement animation (fits use these, not mid-flight spots).
  const layoutTargetsRef = useRef<Map<string, Point> | null>(null);
  // Where every node belongs in a fixed arrangement (wheel, Families, stat map): let go of a drag
  // there and everything moved snaps back. Null on the network, where a drag's result stays.
  const snapTargetsRef = useRef<Map<string, Point> | null>(null);
  // Stops drag physics at once (set by the build effect). Rearranging must call it first: the
  // collision pass never settles on the wheel or stat map, where nodes overlap on purpose.
  const haltPhysicsRef = useRef<() => void>(() => {});

  // Edge kinds already on the canvas. Only the layout's edges and the lenses that are on are
  // built at first (~1.4k of ~9.4k elements); a lens's edges are added the first time it turns on.
  const builtKindsRef = useRef(new Set<EdgeKind>());
  const kindsToBuild = useEffectEvent(() => new Set<EdgeKind>([...LAYOUT_EDGES, ...visibleEdgeKinds]));

  // Destroyed instances: Next keeps a page you leave alive but hidden (React Activity). Hiding
  // runs this effect's cleanup, which destroys the instance; showing the page again re-runs every
  // effect *without a render*, so the others still see the destroyed one until the new instance
  // reaches state. Each effect that touches `cy` checks `cy.destroyed()` first (switching
  // quickly between tabs crashed the page in Cytoscape's batch()).
  //
  // Build + lay out once per graph payload. Lenses only toggle classes and focus only
  // temporarily rearranges the focused neighbourhood, so the map stays stable.
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    performance.mark("graph:build");
    const kinds = kindsToBuild();
    builtKindsRef.current = kinds;
    const instance = cytoscape({
      container,
      elements: toElements(graph, kinds),
      style: buildStyle(
        cssVar("--font-figtree", "system-ui, sans-serif"),
        cssVar("--font-chakra", "system-ui, sans-serif"),
      ),
      minZoom: 0.12,
      maxZoom: 2.2,
    });
    performance.mark("graph:layout");
    const layoutEls = instance.nodes().union(instance.edges().filter((e) => LAYOUT_EDGES.has(e.data("kind"))));
    // The layout (~7 s with the Fire re-centring and overlap cleanup) only depends on what it lays
    // out, which only changes when the data does: use the shipped map, else this browser's last
    // result, so visits open at once on the same map.
    const layoutKey = layoutCacheKey(layoutEls);
    const relayout = new URLSearchParams(window.location.search).has("relayout");
    const baked = !relayout && BAKED_LAYOUT.key === layoutKey ? BAKED_LAYOUT.positions : null;
    if (!baked && !relayout && process.env.NODE_ENV === "development") {
      console.warn(`graph: the shipped layout is for ${BAKED_LAYOUT.key}, not ${layoutKey}; re-bake it (pnpm bake:layout in desktop/)`);
    }
    const saved = baked ?? loadLayout(layoutKey);
    if (saved && instance.nodes().toArray().every((n) => saved[n.id()] !== undefined)) {
      instance.batch(() =>
        instance.nodes().forEach((n) => {
          const [x, y] = saved[n.id()];
          n.position({ x, y });
        }),
      );
      performance.mark("graph:relax");
    } else {
      const options = {
        name: "fcose",
        quality: "proof",
        animate: false,
        randomize: true,
        packComponents: true,
        nodeRepulsion: () => 22000,
        idealEdgeLength: () => 110,
        nodeSeparation: 110,
        gravity: 0.2,
        nodeDimensionsIncludeLabels: true,
      };
      layoutEls.layout(options as cytoscape.LayoutOptions).run();
      // Fire's Pokémon share few abilities with other types, so the forces push its cluster to
      // the rim. Swap its hub with the most central type hub, pin every hub there, and lay out
      // again from there: the Fire cluster opens in the middle with the rest settled around it.
      const hubs = layoutEls.nodes('[kind = "type"]');
      const fire = hubs.getElementById(CENTER_TYPE);
      const box = layoutEls.nodes().boundingBox();
      const mid = hubs.min((h) => Math.hypot(h.position("x") - (box.x1 + box.x2) / 2, h.position("y") - (box.y1 + box.y2) / 2)).ele;
      if (fire.nonempty() && mid.id() !== CENTER_TYPE) {
        const [from, to] = [{ ...fire.position() }, { ...mid.position() }];
        const shift = (hub: NodeSingular, dx: number, dy: number) =>
          hub.neighborhood('[kind = "pokemon"]').union(hub)
            .forEach((n) => void n.position({ x: n.position("x") + dx, y: n.position("y") + dy }));
        shift(fire, to.x - from.x, to.y - from.y);
        shift(mid, from.x - to.x, from.y - to.y);
        const pinned = hubs.map((h) => ({ nodeId: h.id(), position: { ...h.position() } }));
        layoutEls.layout({ ...options, randomize: false, fixedNodeConstraint: pinned } as cytoscape.LayoutOptions).run();
      }
      performance.mark("graph:relax");
      relaxOverlaps(instance);
      saveLayout(layoutKey, instance);
    }
    // Traits sit on their shelf beside the network (see traitShelf), not where the layout left them.
    const placed = new Map(instance.nodes().map((n) => [n.id(), { ...n.position() }]));
    for (const [id, p] of traitShelf(graph, placed).positions) instance.getElementById(id).position(p);
    performance.mark("graph:ready");
    reportGraphTimings();

    instance.on("tap", "node", (evt) => {
      const shift = (evt.originalEvent as MouseEvent | undefined)?.shiftKey;
      if (shift && evt.target.data("kind") === "pokemon") handleCompare(evt.target.id());
      else handleSelect(evt.target.id());
    });
    instance.on("tap", (evt) => {
      if (evt.target === instance) handleSelect(null);
    });
    instance.on("mouseover", "node", (evt) => {
      const node: NodeSingular = evt.target;
      if (node.hasClass("faded")) return;
      node.addClass("hover");
      container.style.cursor = "pointer";
      const p = node.renderedPosition();
      setHover({ id: node.id(), x: p.x, y: p.y, r: node.renderedOuterHeight() / 2 });
    });
    instance.on("mouseout", "node", (evt) => {
      evt.target.removeClass("hover");
      container.style.cursor = "";
      setHover(null);
    });
    instance.on("viewport", () => setHover(null));

    // Drag physics. Springs: grabbing a node tugs its visible neighbours along, weighted by how
    // connected each one is (drag a type and its Pokémon swing along; drag one Pokémon and the
    // type hubs barely move). Collisions: anything moving shoves overlapping nodes aside, and
    // bumped nodes keep pushing for a few frames, so impacts ripple and then settle (see
    // lib/graph-physics). The loop always ends: MAX_SETTLE_MS after a node is let go at the latest,
    // because while it runs Cytoscape redraws every frame and the page has no quiet moment.
    type Follower = { node: NodeSingular; from: Point; weight: number };
    let drag: { node: NodeSingular; start: Point; followers: Follower[]; held: boolean; settleBefore: number } | null = null;
    const bumped = new Map<string, number>(); // node id -> frames of push left
    let physicsFrame = 0;
    let settleBy = Infinity; // when the ripple must stop (set when the node is let go)
    const reduced = prefersReducedMotion();
    const easing = reduced ? 1 : 0.22;
    // Stop now: followers jump to where they were easing to, so a drag's result is kept as intended.
    const halt = () => {
      cancelAnimationFrame(physicsFrame);
      physicsFrame = 0;
      if (drag) {
        const { x, y } = drag.node.position();
        const [dx, dy] = [x - drag.start.x, y - drag.start.y];
        instance.batch(() => {
          for (const f of drag!.followers) f.node.position({ x: f.from.x + dx * f.weight, y: f.from.y + dy * f.weight });
        });
      }
      drag = null;
      bumped.clear();
      settleBy = Infinity;
    };
    const physicsStep = () => {
      physicsFrame = 0;
      if (!drag?.held && performance.now() > settleBy) return halt();
      let active = false;
      instance.batch(() => {
        const movers: NodeSingular[] = [];
        if (drag) {
          const { x, y } = drag.node.position();
          const dx = x - drag.start.x;
          const dy = y - drag.start.y;
          movers.push(drag.node);
          for (const f of drag.followers) {
            const tx = f.from.x + dx * f.weight;
            const ty = f.from.y + dy * f.weight;
            const cur = f.node.position();
            const nx = cur.x + (tx - cur.x) * easing;
            const ny = cur.y + (ty - cur.y) * easing;
            if (Math.abs(tx - nx) > 0.3 || Math.abs(ty - ny) > 0.3) active = true;
            f.node.position({ x: nx, y: ny });
            movers.push(f.node);
          }
        }
        const { nodes, bodies } = readBodies(instance);
        const indexOf = new Map(nodes.map((n, i) => [n.id(), i]));
        const moverIndexes = movers.flatMap((n) => indexOf.get(n.id()) ?? []);
        const pinned = drag?.held ? (indexOf.get(drag.node.id()) ?? -1) : -1;
        if (rippleStep(bodies, moverIndexes, pinned, reduced ? 1 : 0.5, bumped)) active = true;
        writeBodies(nodes, bodies);
      });
      if (!active && drag && !drag.held) drag = null;
      if (active || bumped.size > 0) physicsFrame = requestAnimationFrame(physicsStep);
      else settleBy = Infinity;
    };
    const kick = () => {
      if (!physicsFrame) physicsFrame = requestAnimationFrame(physicsStep);
    };
    instance.on("grab", "node", (evt) => {
      const node: NodeSingular = evt.target;
      const neighbours = node
        .connectedEdges()
        .not(".hidden")
        .connectedNodes()
        .not(node)
        .filter((n) => !n.hasClass("hidden"));
      // Grabbed mid-way through an arrangement change: the hand wins over the animation.
      node.union(neighbours).stop(true, false);
      // Families and the stat map place each Pokémon by its line or its stats: only the grabbed
      // node moves there, and its links stretch after it. Elsewhere its neighbours swing along
      // (drag a type on the wheel and its cluster follows). The arrangement ref holds the current one.
      const solo = prevArrangementRef.current === "families" || prevArrangementRef.current === "stats";
      const settleBefore = settleBy; // a ripple still running keeps its deadline if this is a click
      settleBy = Infinity;
      drag = {
        node,
        settleBefore,
        start: { ...node.position() },
        held: true,
        followers: (solo ? [] : neighbours.toArray()).map((el) => {
          const n = el as NodeSingular;
          return {
            node: n,
            from: { ...n.position() },
            weight: 1 / (1 + (n.connectedEdges().not(".hidden").length - 1) * 0.35),
          };
        }),
      };
    });
    // While a node is held the loop runs only while something moves; each move kicks it again,
    // so holding still (or the window losing the mouse mid-drag) costs nothing.
    instance.on("drag", "node", kick);
    instance.on("free", "node", () => {
      const rest = snapTargetsRef.current;
      if (!rest) {
        if (!drag) return;
        // A click, not a drag: nothing moved, so there is nothing to settle. Starting the loop here
        // would only keep the canvas redrawing while the click's selection is trying to show.
        const { x, y } = drag.node.position();
        const clicked = Math.hypot(x - drag.start.x, y - drag.start.y) < 0.5;
        if (clicked && !physicsFrame) {
          drag = null;
          return;
        }
        // A drag gets a fresh deadline; a click during a ripple keeps the ripple's.
        drag.held = false;
        settleBy = clicked && Number.isFinite(drag.settleBefore) ? drag.settleBefore : performance.now() + MAX_SETTLE_MS;
        kick();
        return;
      }
      // A fixed arrangement: the dragged node, what it tugged along and what it bumped spring home.
      cancelAnimationFrame(physicsFrame);
      physicsFrame = 0;
      drag = null;
      bumped.clear();
      const duration = reduced ? 0 : 420;
      instance.batch(() =>
        instance.nodes().forEach((n) => {
          const t = rest.get(n.id());
          const p = n.position();
          if (!t || (Math.abs(p.x - t.x) < 0.5 && Math.abs(p.y - t.y) < 0.5)) return;
          n.stop(true, false);
          if (duration === 0) n.position(t);
          else n.animate({ position: t }, { duration, easing: "ease-out-cubic" });
        }),
      );
    });
    haltPhysicsRef.current = halt;

    const observer = new ResizeObserver(([entry]) => {
      instance.resize();
      const { width, height } = entry.contentRect;
      setSize({ w: Math.round(width), h: Math.round(height) });
    });
    observer.observe(container);
    const home = homeRef.current;
    setCy(instance);
    return () => {
      cancelAnimationFrame(physicsFrame);
      haltPhysicsRef.current = () => {};
      observer.disconnect();
      home.clear();
      instance.destroy();
      setCy(null);
    };
  }, [graph]);

  // A lens turned on for the first time: add its edges (they stay, hidden by class, if it's
  // turned off again). Runs before the lens effect below, which then styles them.
  useEffect(() => {
    if (!cy || cy.destroyed()) return; // see "Destroyed instances" above
    const built = builtKindsRef.current;
    const missing = new Set([...visibleEdgeKinds].filter((k) => !built.has(k)));
    if (missing.size === 0) return;
    cy.add(toEdgeElements(graph, missing));
    for (const k of missing) built.add(k);
  }, [cy, graph, visibleEdgeKinds]);

  // Lenses: an edge shows when its kind is on; a non-Pokémon node shows only while it has a
  // visible edge to something still shown (so e.g. Dragon doesn't float alone under the Identity
  // lens, or once the filters drop every Dragon). The arrangement also limits kinds (e.g. the
  // stat map shows only Pokémon); filters limit Pokémon; guides are always shown.
  // A type filter mutes the other types: a dual-type Pokémon still links to its second type
  // (its ring shows the split), but that type and its links stay in the background.
  useEffect(() => {
    if (!cy || cy.destroyed()) return; // see "Destroyed instances" above
    const pokemonShown = (id: string) => !filtered || filtered.has(id);
    const keptTypes = typeFilter.length ? new Set(typeFilter.map((t) => `type:${t}`)) : null;
    cy.batch(() => {
      cy.nodes().forEach((n) => {
        const kind = n.data("kind");
        const visible =
          kind === "guide" ||
          (showsKind(arrangement, kind) &&
            (kind === "pokemon"
              ? pokemonShown(n.id())
              : (arrangement === "wheel" && kind === "type") ||
                n.connectedEdges().some((el) => {
                  const e = el as EdgeSingular;
                  if (!visibleEdgeKinds.has(e.data("kind"))) return false;
                  const other = e.source().same(n) ? e.target() : e.source();
                  return other.data("kind") !== "pokemon" || pokemonShown(other.id());
                })));
        n.toggleClass("hidden", !visible);
        n.toggleClass("muted", keptTypes !== null && kind === "type" && !keptTypes.has(n.id()));
      });
      cy.edges().forEach((e) => {
        const visible =
          e.data("kind") === "guide" ||
          (visibleEdgeKinds.has(e.data("kind")) &&
            !e.source().hasClass("hidden") &&
            !e.target().hasClass("hidden"));
        e.toggleClass("hidden", !visible);
        // A kept type's own matchups (Fire → Grass) stay in full; links into a muted type don't.
        const ends = [e.source().id(), e.target().id()];
        e.toggleClass(
          "muted",
          e.connectedNodes(".muted").nonempty() && !ends.some((id) => keptTypes?.has(id)),
        );
      });
      syncGuides(cy);
    });
  }, [cy, graph, visibleEdgeKinds, arrangement, filtered, typeFilter]);

  useEffect(() => {
    if (!cy || cy.destroyed()) return; // see "Destroyed instances" above
    cy.batch(() => {
      cy.nodes().removeClass("compare");
      for (const id of compareIds) cy.getElementById(id).addClass("compare");
    });
  }, [cy, graph, compareIds]);

  // Arrange by: animate every node to its spot in the chosen layout, with guide labels (axes,
  // group headers). Network positions are remembered so switching back restores the clusters.
  useEffect(() => {
    if (!cy || cy.destroyed()) return; // see "Destroyed instances" above
    const prev = prevArrangementRef.current;
    prevArrangementRef.current = arrangement;
    const duration = prefersReducedMotion() ? 0 : 650;
    haltPhysicsRef.current();
    // Where each node rests in the current layout: a focus ring's members by their home spot and
    // anything mid-animation by its destination, never a half-way point. Ring members then animate
    // straight to the new layout instead of jumping home first.
    const home = homeRef.current;
    const resting = () =>
      new Map(
        cy.nodes().map((n) => [n.id(), { ...(home.get(n.id()) ?? layoutTargetsRef.current?.get(n.id()) ?? n.position()) }]),
      );
    if (prev === "network" && arrangement !== "network") networkPosRef.current = resting();
    const network = arrangement === "network" ? (networkPosRef.current ?? resting()) : null;
    home.clear();
    cy.elements('[kind = "guide"]').remove();

    let targets: Map<string, Point>;
    let result: ArrangementResult;
    if (network) {
      result = traitShelf(graph, network);
      targets = new Map([...network, ...result.positions]);
    } else {
      result =
        arrangement === "wheel"
          ? typeWheel(graph)
          : arrangement === "stats"
            ? statMap(graph, statAxes.x, statAxes.y)
            : families(graph);
      targets = new Map(result.positions);
    }
    cy.add([
      ...result.guides.map((g) => ({
        group: "nodes" as const,
        data: {
          id: g.id,
          kind: "guide",
          color: HOLO.dust, // base node styles map `color`; guides draw no body
          label: g.label,
          fontSize: g.tone === "header" ? 40 : g.tone === "axis" ? 34 : g.tone === "group" ? 24 : 20,
          guideColor: g.color ?? (g.tone === "tick" ? HOLO.dust : HOLO.starlight),
          ...(g.icon ? { icon: typeIconUrl(g.icon) } : {}),
          ...(g.kind ? { forKind: g.kind } : {}),
        },
        position: g.position,
        selectable: false,
        grabbable: false,
      })),
      ...result.lines.map((l) => ({
        group: "edges" as const,
        data: { id: l.id, source: l.source, target: l.target, kind: "guide", color: HOLO.dust },
      })),
    ]);
    for (const g of result.guides) targets.set(g.id, g.position);
    snapTargetsRef.current = network ? null : targets;
    syncGuides(cy);

    cy.batch(() => {
      cy.edges().removeClass("quiet");
      cy.nodes('[kind = "type"]').toggleClass("rim", arrangement === "wheel");
      // Stats are encoded by position on the stat map: quiet the lines. On the wheel, type lines
      // stay (they show a dual type's equal link to both types); long evolution lines are quieted.
      if (arrangement === "wheel") cy.edges('[kind = "evolves_to"]').addClass("quiet");
      if (arrangement === "stats") cy.edges().not('[kind = "guide"]').addClass("quiet");
    });

    layoutTargetsRef.current = targets;
    cy.batch(() => {
      cy.nodes().forEach((n) => {
        const t = targets.get(n.id());
        if (!t) return;
        n.stop(true, false);
        if (duration === 0 || n.hasClass("hidden")) n.position(t);
        else n.animate({ position: t }, { duration, easing: "ease-in-out-cubic" });
      });
    });
    const settle = window.setTimeout(() => {
      layoutTargetsRef.current = null;
    }, duration + 50);
    return () => window.clearTimeout(settle);
  }, [cy, graph, arrangement, statAxes]);

  // Focus: fade everything else and pull the visible neighbourhood into rings around the node,
  // so it reads clearly under any lens. Clearing focus sends everything home.
  useEffect(() => {
    if (!cy || cy.destroyed()) return; // see "Destroyed instances" above
    cy.resize(); // the details card may have opened in this same render
    haltPhysicsRef.current(); // a focus ring animates nodes: don't let collisions fight it
    const duration = prefersReducedMotion() ? 0 : 480;
    const home = homeRef.current;
    const homeOf = (n: NodeSingular): Point =>
      home.get(n.id()) ?? layoutTargetsRef.current?.get(n.id()) ?? { ...n.position() };

    // A path from the path finder replaces focus: no ring, just the chain highlighted in place.
    const pathEls = path
      ? [...path.nodes, ...path.edges.map((e) => e.id)].reduce(
          (els, id) => els.union(cy.getElementById(id)),
          cy.collection(),
        )
      : null;
    const node = focusId && !pathEls ? cy.getElementById(focusId) : null;
    const focusNode = node && node.nonempty() && !node.hasClass("hidden") ? (node as NodeSingular) : null;
    // Neighbours via *visible* edges only; closedNeighborhood() would also pull in nodes reached
    // through hidden edges (e.g. every type Haunter is weak to), spanning the whole map.
    const edges = focusNode ? focusNode.connectedEdges().not(".hidden") : cy.collection();
    const neighbours = focusNode
      ? (edges.connectedNodes().not(focusNode).toArray() as NodeSingular[])
      : [];
    const targets =
      focusNode && arrangement === "network"
        ? egoTargets(homeOf(focusNode), focusNode.id(), neighbours)
        : new Map<string, Point>();

    // Stop only ring members; nodes mid-way through an arrangement change keep moving.
    for (const id of new Set([...home.keys(), ...targets.keys()])) cy.getElementById(id).stop(true, false);
    // Return nodes that were in the previous ring but aren't in this one.
    for (const [id, position] of [...home]) {
      if (targets.has(id)) continue;
      cy.getElementById(id).animate({ position }, { duration, easing: "ease-in-out-cubic" });
      home.delete(id);
    }
    for (const [id, position] of targets) {
      const n = cy.getElementById(id) as NodeSingular;
      // Home is where the arrangement is taking the node, not where it is mid-animation: else
      // after a focused switch (e.g. Families → Network) nodes later "return" to Families spots.
      if (!home.has(id)) home.set(id, { ...(layoutTargetsRef.current?.get(id) ?? n.position()) });
      n.animate({ position }, { duration, easing: "ease-in-out-cubic" });
    }

    cy.batch(() => {
      cy.elements().removeClass("faded focus hood path");
      if (pathEls) {
        cy.elements().not(pathEls).addClass("faded");
        pathEls.addClass("path");
        cy.getElementById(path!.nodes[0]).addClass("focus");
        cy.getElementById(path!.nodes.at(-1)!).addClass("focus");
        return;
      }
      if (!focusNode) return;
      const hood = focusNode.union(edges).union(edges.connectedNodes());
      cy.elements().not(hood).addClass("faded");
      hood.addClass("hood"); // nodes too, so a muted type in the neighbourhood shows in full
      focusNode.addClass("focus");
    });

    // Fit on the next tick: dragging a filter slider re-runs this many times a second and only
    // the last fit should animate.
    const fit = window.setTimeout(() => {
      const visible = cy.nodes().not(".hidden").toArray() as NodeSingular[];
      const box = pathEls
        ? boxOf(pathEls.nodes().toArray() as NodeSingular[], homeOf)
        : focusNode
          ? // Destinations, not current spots: an arrangement change may still be animating.
            boxOf([focusNode, ...neighbours], (n) => targets.get(n.id()) ?? homeOf(n))
          : boxOf(visible, homeOf);
      cy.stop(true, false);
      cy.animate({
        ...fitTarget(cy, box, focusNode || pathEls ? 48 : 28, { left: insetLeft, right: insetRight, sheet: sheetOpen }),
        duration,
        easing: "ease-in-out-cubic",
      });
    }, 90);
    return () => window.clearTimeout(fit);
  }, [cy, graph, focusId, visibleEdgeKinds, insetLeft, insetRight, sheetOpen, arrangement, filtered, path, size]);

  const hovered = hover ? nodesById.get(hover.id) : undefined;

  // Cytoscape forces `position: relative` onto its container, so position an outer wrapper instead.
  return (
    <div className="absolute inset-0 isolate z-0">
      <Territories cy={cy} enabled={territories && arrangement === "network"} />
      <div
        ref={containerRef}
        className="h-full w-full"
        role="img"
        aria-label="Knowledge graph of Pokémon and their relationships. Press / to search for an entity; its details and connections appear in a side panel."
      />
      {hovered && hover && <Tooltip node={hovered} x={hover.x} y={hover.y - hover.r - 10} />}
      <div className="absolute bottom-4 left-4 hidden md:block">
        <Minimap cy={cy} />
      </div>
    </div>
  );
}

function Tooltip({ node, x, y }: { node: GraphNode; x: number; y: number }) {
  const types = node.kind === "pokemon" ? (node.data.types ?? []) : [];
  return (
    <div
      role="presentation"
      className="glass-solid pointer-events-none absolute z-10 flex -translate-x-1/2 -translate-y-full items-center gap-2.5 rounded-xl px-3 py-2 whitespace-nowrap"
      style={{ left: x, top: y }}
    >
      <EntityGlyph node={node} size={node.kind === "pokemon" ? 36 : 18} />
      <div>
        <p className="font-display text-[15px] leading-tight font-semibold text-starlight">{node.label}</p>
        <p className="text-xs text-dust">
          {node.kind === "pokemon"
            ? `${types.map(titleCase).join(" and ")}, ${node.data.total} total`
            : node.kind === "move"
              ? `${titleCase(node.data.type ?? "")} move${node.data.power ? `, ${node.data.power} power` : ""}`
              : NODE_META[node.kind].label}
        </p>
      </div>
    </div>
  );
}
