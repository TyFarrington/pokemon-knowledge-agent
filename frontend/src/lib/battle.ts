import { API_URL, type PokemonMedia } from "@/lib/api";

export type Training = "wild" | "trained" | "maxed";
export type BattleAI = "strongest" | "smart" | "random";

export interface SideSetup {
  pokemon: string;
  level: number;
  moves: string[]; // empty: chosen automatically against this opponent
  training: Training;
  ai: BattleAI;
}

export interface BattleMove {
  name: string;
  type: string;
  damage_class: string;
  power: number | null;
  accuracy: number | null;
  pp: number;
  priority: number;
  short_effect: string | null;
  supported: boolean; // false: shown, but the simulator doesn't model it
}

export interface BattleSide {
  id: number;
  name: string;
  types: string[];
  level: number;
  training: Training;
  ai: BattleAI;
  stats: Record<"hp" | "attack" | "defense" | "special_attack" | "special_defense" | "speed", number>;
  max_hp: number;
  moves: BattleMove[];
  learnset: BattleMove[];
  learnset_note: string; // where the moves come from (Red/Blue/Yellow, or its first games)
  media: PokemonMedia;
}

export interface BattleEvent {
  turn: number;
  type: string; // start, switch_in, turn, move, miss, damage, heal, status, stat, cant_move, faint, win, draw…
  side: number | null;
  text: string;
  data: Record<string, unknown>;
}

export interface BattleResponse {
  seed: number;
  sides: [BattleSide, BattleSide];
  events: BattleEvent[];
  winner: number | null;
  turns: number;
  warnings?: string[]; // caveats that make the result unreliable (e.g. Struggle only)
  summary: {
    runs: number;
    wins: [number, number];
    draws: number;
    win_rate: [number, number];
    average_turns: number;
    top_moves: [string, number][][];
  };
}

async function post<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => null);
    throw new Error(typeof detail?.detail === "string" ? detail.detail : `The server answered ${res.status}.`);
  }
  return res.json() as Promise<T>;
}

/** Both sides resolved (stats at level, the four moves, learnset) without fighting. */
export const prepareBattle = (left: SideSetup, right: SideSetup, signal?: AbortSignal) =>
  post<{ sides: [BattleSide, BattleSide] }>("/battle/prepare", { left, right }, signal);

/** One seeded battle (never stored: the same inputs replay the same fight) plus a win-rate summary. */
export const simulateBattle = (left: SideSetup, right: SideSetup, seed: number, runs: number, signal?: AbortSignal) =>
  post<BattleResponse>("/battle/simulate", { left, right, seed, runs }, signal);

export interface MatchupHit {
  move: string | null; // null: no Gen 1 learnset, an 80-power move of its own type stands in
  move_type: string | null;
  multiplier: number;
  damage_pct: number; // rough share of the defender's HP per hit (level-50 estimate)
  hits_to_ko: number | null;
}

/** The pre-fight read: the same lookup as the agent's compare_matchup, without the LLM. */
export interface HeadToHead {
  pokemon: string;
  opponent: string;
  pokemon_best_hit: MatchupHit;
  opponent_best_hit: MatchupHit;
  pokemon_speed: number;
  opponent_speed: number;
}

export async function predictBattle(pokemon: number, opponent: number, signal?: AbortSignal): Promise<HeadToHead> {
  const res = await fetch(`${API_URL}/battle/predict?pokemon=${pokemon}&opponent=${opponent}`, { signal });
  if (!res.ok) throw new Error(`The prediction didn't load (${res.status}).`);
  return res.json() as Promise<HeadToHead>;
}
