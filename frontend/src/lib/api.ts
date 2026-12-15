export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/** Media URLs are absolute (GitHub) or, for assets the backend builds itself, relative to the API. */
export const assetUrl = <T extends string | null | undefined>(url: T): T =>
  (url?.startsWith("/") ? `${API_URL}${url}` : url) as T;

export type NodeKind =
  | "pokemon"
  | "type"
  | "ability"
  | "move"
  | "egg_group"
  | "habitat"
  | "color"
  | "shape"
  | "archetype";

export type EdgeKind =
  | "has_type"
  | "has_ability"
  | "evolves_to"
  | "learns"
  | "move_type"
  | "in_egg_group"
  | "lives_in"
  | "has_color"
  | "has_shape"
  | "super_effective"
  | "not_very_effective"
  | "no_effect"
  | "weak_to"
  | "resists"
  | "immune_to"
  | "counters"
  | "has_archetype"
  | "similar_stats";

export interface GraphNode {
  id: string;
  label: string;
  kind: NodeKind;
  data: {
    dex_id?: number;
    name?: string;
    types?: string[];
    total?: number;
    stats?: Record<string, number>;
    artwork_url?: string | null;
    is_legendary?: boolean;
    is_mythical?: boolean;
    archetypes?: string[];
    // move
    type?: string;
    damage_class?: string;
    power?: number | null;
    // ability / archetype
    short_effect?: string | null;
    description?: string;
  };
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  kind: EdgeKind;
  data: {
    is_hidden?: boolean;
    trigger?: string | null;
    min_level?: number | null;
    item?: string | null;
    multiplier?: number;
    offense?: number;
    defense?: number;
    best_move?: string | null;
    threat_move?: string | null;
    deals_pct?: number;
    takes_pct?: number;
    shape?: string; // similar_stats: "very similar spread", …
    total_diff?: number; // similar_stats: target's base stat total minus source's
    methods?: string[];
  };
}

export interface Graph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  focus: string | null;
}

export interface StatBlock {
  hp: number;
  attack: number;
  defense: number;
  special_attack: number;
  special_defense: number;
  speed: number;
  total: number;
}

export interface EvolutionStep {
  from_pokemon: string;
  to_pokemon: string;
  trigger: string | null;
  min_level: number | null;
  item: string | null;
}

export interface PokemonDetail {
  id: number;
  learnset_note?: string | null; // where the moves come from (Red/Blue/Yellow, or its first games)
  name: string;
  genus: string | null;
  flavor_text: string | null;
  height_m: number;
  weight_kg: number;
  types: string[];
  abilities: { name: string; is_hidden: boolean; short_effect: string | null; effect?: string | null }[];
  stats: StatBlock;
  evolves_from: EvolutionStep[];
  evolves_to: EvolutionStep[];
  artwork_url: string | null;
  source_url: string;
  color: string | null;
  shape: string | null;
  habitat: string | null;
  growth_rate: string | null;
  capture_rate: number | null;
  is_legendary: boolean;
  is_mythical: boolean;
  egg_groups: string[];
  archetypes: string[];
  matchups: { weak_to: Record<string, number>; resists: Record<string, number>; immune_to: string[] };
  counters: {
    name: string;
    types: string[];
    offense: number;
    defense: number;
    // Moves behind the numbers; null = no Gen 1 learnset, judged by its own types.
    best_move: string | null;
    threat_move: string | null;
    best_move_type: string | null;
    threat_move_type: string | null;
    deals_pct: number | null; // rough share of HP per hit (level 50 estimate)
    takes_pct: number | null;
  }[];
  // Described in words, never as a score: "very similar spread", "stronger by 40 base stat total".
  similar: { name: string; shape: string; power: string; total_diff: number }[];
  moves: {
    name: string;
    type: string;
    damage_class: string;
    power: number | null;
    accuracy?: number | null; // null: never misses
    pp?: number | null;
    short_effect?: string | null;
    method: string;
    level: number | null;
  }[];
  media?: PokemonMedia | null;
}

/** Presentation assets (URLs only). See the README's media sources. */
export interface PokemonMedia {
  artwork_url: string | null;
  sprite_front_animated: string | null;
  sprite_back_animated: string | null;
  sprite_front_animated_shiny: string | null;
  sprite_back_animated_shiny: string | null;
  sprite_home: string | null;
  sprite_home_shiny: string | null;
  sprite_gen1: string | null;
  cry_url: string | null;
  cry_legacy_url: string | null;
  model_3d_url: string | null;
  model_3d_shiny_url: string | null;
  model_3d_shiny_textures_url?: string | null; // shiny = regular model painted with these textures
}

/** One Pokédex row from GET /pokemon. */
export interface PokemonListItem {
  id: number;
  name: string;
  types: string[];
  stats: StatBlock;
  is_legendary: boolean;
  is_mythical: boolean;
  portrait: string | null;
  sprite: string | null;
}

export interface EvolutionFamily {
  chain_id: number;
  pokemon: { id: number; name: string; types: string[]; stats: StatBlock }[];
  steps: EvolutionStep[];
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { signal });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText} on ${path}`);
  return res.json() as Promise<T>;
}

export const fetchGraph = (signal?: AbortSignal) => getJson<Graph>("/graph", signal);

export const fetchPokemonList = (signal?: AbortSignal) => getJson<PokemonListItem[]>("/pokemon", signal);

export const fetchFamily = (nameOrId: string | number, signal?: AbortSignal) =>
  getJson<EvolutionFamily>(`/pokemon/${encodeURIComponent(String(nameOrId))}/family`, signal);

export const fetchPokemon = (nameOrId: string | number, signal?: AbortSignal) =>
  getJson<PokemonDetail>(`/pokemon/${encodeURIComponent(String(nameOrId))}`, signal);
