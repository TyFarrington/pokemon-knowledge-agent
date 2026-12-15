import type { EdgeKind, NodeKind } from "@/lib/api";

// Conventional Pokémon type colors.
export const TYPE_COLORS: Record<string, string> = {
  normal: "#A8A77A",
  fire: "#EE8130",
  water: "#6390F0",
  electric: "#F7D02C",
  grass: "#7AC74C",
  ice: "#96D9D6",
  fighting: "#C22E28",
  poison: "#A33EA1",
  ground: "#E2BF65",
  flying: "#A98FF3",
  psychic: "#F95587",
  bug: "#A6B91A",
  rock: "#B6A136",
  ghost: "#735797",
  dragon: "#6F35FC",
  dark: "#705746",
  steel: "#B7B7CE",
  fairy: "#D685AD",
};

// PokéAPI species colors -> display swatches.
export const SPECIES_COLORS: Record<string, string> = {
  black: "#3B3B4F",
  blue: "#4F8CFF",
  brown: "#A0703C",
  gray: "#9AA0B4",
  green: "#4CC77A",
  pink: "#FF8AC8",
  purple: "#A46BFF",
  red: "#FF5A5A",
  white: "#F2F4FF",
  yellow: "#FFD84D",
};

export const HOLO = {
  void: "#070A1A",
  nebula: "#141A42",
  cyan: "#5CE1E6",
  magenta: "#FF5FD2",
  starlight: "#E8ECFF",
  dust: "#8A90B8",
} as const;

export const typeColor = (type: string | undefined) =>
  (type && TYPE_COLORS[type]) || HOLO.dust;

export const titleCase = (slug: string) =>
  slug
    .split("-")
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ");

/** Type symbol (MIT-licensed set by James Watkins, vendored in public/type-icons). */
export const typeIconUrl = (type: string) => `/type-icons/${type}.svg`;

/** 96px game sprite: tiny enough to load all 100 into the graph. */
export const spriteUrl = (dexId: number) =>
  `https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/${dexId}.png`;

export const STAT_LABELS: Record<string, string> = {
  hp: "HP",
  attack: "Attack",
  defense: "Defense",
  special_attack: "Sp. Atk",
  special_defense: "Sp. Def",
  speed: "Speed",
};

export const NODE_META: Record<NodeKind, { label: string; plural: string; color: string }> = {
  pokemon: { label: "Pokémon", plural: "Pokémon", color: HOLO.cyan },
  type: { label: "Type", plural: "Types", color: "#EE8130" },
  ability: { label: "Ability", plural: "Abilities", color: "#9B8CFF" },
  move: { label: "Move", plural: "Moves", color: "#7C83C9" },
  egg_group: { label: "Egg group", plural: "Egg groups", color: "#F2A7FF" },
  habitat: { label: "Habitat", plural: "Habitats", color: "#7EE0A1" },
  color: { label: "Color", plural: "Colors", color: "#FFD84D" },
  shape: { label: "Body shape", plural: "Body shapes", color: "#C9D1FF" },
  archetype: { label: "Battle role", plural: "Battle roles", color: HOLO.cyan },
};

export const EDGE_META: Record<EdgeKind, { label: string; color: string; style?: "dashed" | "dotted" }> = {
  has_type: { label: "Has type", color: "#8A90B8" },
  has_ability: { label: "Has ability", color: "#9B8CFF" },
  evolves_to: { label: "Evolves into", color: "#FFD95A" },
  learns: { label: "Learns", color: "#7C83C9" },
  move_type: { label: "Move type", color: "#8A90B8" },
  in_egg_group: { label: "Egg group", color: "#F2A7FF" },
  lives_in: { label: "Habitat", color: "#7EE0A1" },
  has_color: { label: "Color", color: "#FFE08A" },
  has_shape: { label: "Body shape", color: "#C9D1FF" },
  super_effective: { label: "Super effective on", color: "#FFB13B" },
  not_very_effective: { label: "Not very effective on", color: "#5B6B8C" },
  no_effect: { label: "No effect on", color: "#8C9EFF", style: "dotted" },
  weak_to: { label: "Weak to", color: "#FF4D6D" },
  resists: { label: "Resists", color: "#3DDC97" },
  immune_to: { label: "Immune to", color: "#8C9EFF", style: "dashed" },
  counters: { label: "Counters", color: HOLO.magenta },
  has_archetype: { label: "Battle role", color: HOLO.cyan },
  similar_stats: { label: "Similar stat spread", color: HOLO.cyan, style: "dashed" },
};

export interface Lens {
  id: string;
  label: string;
  hint: string;
  edges: EdgeKind[];
}

// Lenses group the 18 relationship kinds into questions people actually ask.
export const LENSES: Lens[] = [
  {
    id: "identity",
    label: "Identity",
    hint: "Types, abilities, evolutions",
    edges: ["has_type", "has_ability", "evolves_to"],
  },
  {
    id: "battle",
    label: "Battle",
    hint: "Weaknesses, resistances, counters",
    edges: ["weak_to", "resists", "immune_to", "counters"],
  },
  {
    id: "chart",
    label: "Type chart",
    hint: "Which types beat which",
    edges: ["super_effective", "not_very_effective", "no_effect"],
  },
  {
    id: "biology",
    label: "Biology",
    hint: "Egg groups, habitat, color, shape",
    edges: ["in_egg_group", "lives_in", "has_color", "has_shape"],
  },
  {
    id: "moves",
    label: "Moves",
    hint: "Gen 1 learnsets",
    edges: ["learns", "move_type"],
  },
  {
    id: "style",
    label: "Style",
    hint: "Battle roles and look-alike stat spreads",
    edges: ["has_archetype", "similar_stats"],
  },
];

// Which node kinds each relationship connects; drives node visibility from the active lenses.
export const EDGE_ENDPOINTS: Record<EdgeKind, NodeKind[]> = {
  has_type: ["pokemon", "type"],
  has_ability: ["pokemon", "ability"],
  evolves_to: ["pokemon"],
  learns: ["pokemon", "move"],
  move_type: ["move", "type"],
  in_egg_group: ["pokemon", "egg_group"],
  lives_in: ["pokemon", "habitat"],
  has_color: ["pokemon", "color"],
  has_shape: ["pokemon", "shape"],
  super_effective: ["type"],
  not_very_effective: ["type"],
  no_effect: ["type"],
  weak_to: ["pokemon", "type"],
  resists: ["pokemon", "type"],
  immune_to: ["pokemon", "type"],
  counters: ["pokemon"],
  has_archetype: ["pokemon", "archetype"],
  similar_stats: ["pokemon"],
};

// Edges that shape the layout. Hub-like relationships (one color/shape/habitat node linked to
// dozens of Pokémon) and dense ones (learnsets, matchups, similarity) are left out: they would
// pull everything into one ball. Positions stay fixed whichever lenses are on.
export const LAYOUT_EDGES: ReadonlySet<EdgeKind> = new Set([
  "has_type",
  "evolves_to",
  "has_ability",
  "move_type",
]);

/** WCAG relative luminance of a 6-digit hex color (with or without '#'). */
function luminance(hex: string): number {
  const h = hex.replace("#", "");
  const channel = (i: number) => {
    const c = parseInt(h.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(0) + 0.7152 * channel(2) + 0.0722 * channel(4);
}

/** Text color with the higher WCAG contrast on a given fill (white on Ghost/Dark/Poison…). */
export function readableTextOn(fill: string): string {
  const l = luminance(fill);
  const onDark = (l + 0.05) / (luminance("070A1A") + 0.05);
  const onWhite = 1.05 / (l + 0.05);
  return onDark >= onWhite ? HOLO.void : "#FFFFFF";
}

export const prefersReducedMotion = () =>
  typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
