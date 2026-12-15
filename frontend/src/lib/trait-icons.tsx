import {
  Bird,
  Bomb,
  BrickWallShield,
  Building2,
  Bug,
  Circle,
  Copy,
  Egg,
  EggOff,
  Feather,
  Fish,
  Flame,
  Footprints,
  Gauge,
  Gem,
  Ghost,
  Hand,
  HeartPulse,
  Hexagon,
  Leaf,
  Droplet,
  Mountain,
  MountainSnow,
  PawPrint,
  PersonStanding,
  Pickaxe,
  Rabbit,
  Scale,
  Shield,
  ShieldPlus,
  Shrimp,
  Sparkles,
  Sprout,
  Squirrel,
  Star,
  Swords,
  TreePalm,
  Trees,
  Turtle,
  WandSparkles,
  Waves,
  Worm,
  createLucideIcon,
  type LucideIcon,
} from "lucide-react";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { NodeKind } from "@/lib/api";
import { HOLO, NODE_META } from "@/lib/pokemon-style";

export type TraitKind = Extract<NodeKind, "egg_group" | "habitat" | "shape" | "archetype">;

// Body shapes Lucide has no picture for, drawn on its 24px grid in the same stroke style.
const Jellyfish = createLucideIcon("jellyfish", [
  ["path", { d: "M4 11a8 7 0 0 1 16 0Z", key: "bell" }],
  ["path", { d: "M7 11c0 3-2 5-1 8", key: "t1" }],
  ["path", { d: "M10.5 11c0 3-1 6 0 10", key: "t2" }],
  ["path", { d: "M13.5 11c0 3 1 6 0 10", key: "t3" }],
  ["path", { d: "M17 11c0 3 2 5 1 8", key: "t4" }],
]);
const ThreeHeads = createLucideIcon("three-heads", [
  ["circle", { cx: "5.5", cy: "6", r: "3", key: "h1" }],
  ["circle", { cx: "12", cy: "4.5", r: "3", key: "h2" }],
  ["circle", { cx: "18.5", cy: "6", r: "3", key: "h3" }],
  ["path", { d: "M7 9l3 7M12 7.5V16M17 9l-3 7", key: "necks" }],
  ["path", { d: "M7 21a5 5 0 0 1 10 0", key: "body" }],
]);
const Blob = createLucideIcon("blob", [
  ["path", { d: "M12 4c3.5 0 5 2.5 5 5 0 2 3 3 3 6.5S17 21 12 21s-8-2-8-5.5S7 11 7 9c0-2.5 1.5-5 5-5Z", key: "body" }],
  ["path", { d: "M10 11v1M14 11v1", key: "eyes" }],
]);

/** A picture for every egg group, habitat, body shape and battle role, keyed by the id after "kind:". */
const ICONS: Record<TraitKind, Record<string, LucideIcon>> = {
  egg_group: {
    monster: Turtle,
    water1: Droplet,
    water2: Fish,
    water3: Shrimp,
    bug: Bug,
    flying: Bird,
    ground: Squirrel, // the "Field" group
    fairy: Sparkles,
    plant: Leaf,
    humanshape: PersonStanding,
    mineral: Hexagon,
    indeterminate: Ghost,
    dragon: Flame,
    ditto: Copy,
    "no-eggs": EggOff,
  },
  habitat: {
    cave: Gem,
    forest: Trees,
    grassland: Sprout,
    mountain: MountainSnow,
    "rough-terrain": Pickaxe,
    sea: Waves,
    urban: Building2,
    "waters-edge": TreePalm,
    rare: Star,
  },
  shape: {
    ball: Circle,
    squiggle: Worm,
    fish: Fish,
    arms: Hand,
    blob: Blob,
    upright: Rabbit,
    legs: Footprints,
    quadruped: PawPrint,
    wings: Feather,
    tentacles: Jellyfish,
    heads: ThreeHeads,
    humanoid: PersonStanding,
    "bug-wings": Bug,
    armor: Shield,
  },
  archetype: {
    "all-rounder": Scale,
    developing: Egg,
    "glass-cannon": Bomb,
    "hp-tank": HeartPulse,
    "physical-sweeper": Swords,
    "physical-wall": BrickWallShield,
    "special-sweeper": WandSparkles,
    "special-wall": ShieldPlus,
    speedster: Gauge,
  },
};

export const isTrait = (kind: NodeKind): kind is TraitKind => kind in ICONS;

function traitIcon(kind: TraitKind, key: string): LucideIcon {
  return ICONS[kind][key] ?? Mountain;
}

/** The trait's picture as an icon element (dark strokes, for a disc of the kind's color). */
export function TraitIcon({ kind, id, size }: { kind: TraitKind; id: string; size: number }) {
  return createElement(traitIcon(kind, id), { size, color: HOLO.void, strokeWidth: 2.25 });
}

const urls = new Map<string, string>();

/** The icon on a disc of its kind's color, as an SVG data URL Cytoscape can paint on a node. */
export function traitIconUrl(kind: TraitKind, key: string): string {
  const id = `${kind}:${key}`;
  const cached = urls.get(id);
  if (cached) return cached;
  const glyph = renderToStaticMarkup(
    createElement(traitIcon(kind, key), { x: 10, y: 10, size: 28, color: HOLO.void, strokeWidth: 2.25 }),
  );
  const svg =
    // An explicit pixel size: without one the image has no natural size, and Cytoscape scales it
    // wrongly (a speck in the corner of the node, gone when zoomed out).
    `<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 48 48">` +
    `<circle cx="24" cy="24" r="23" fill="${NODE_META[kind].color}"/>${glyph}</svg>`;
  const url = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  urls.set(id, url);
  return url;
}
