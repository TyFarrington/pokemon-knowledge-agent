import { API_URL } from "@/lib/api";
import { readServerEvents } from "@/lib/chat";

export type EvalLevel = "retrieval" | "agent";

export interface EvalCaseInfo {
  id: string;
  category: string;
  question: string;
  turns: string[]; // asked first, in the same conversation (agent level only)
}

export interface EvalResult extends EvalCaseInfo {
  level: EvalLevel;
  passed: boolean;
  detail: string;
}

export type EvalTally = Partial<Record<EvalLevel, { passed: number; total: number }>>;

export type EvalEvent =
  | { type: "start"; data: { total: number; levels: EvalLevel[]; model: string | null } }
  | { type: "result"; data: EvalResult }
  | { type: "done"; data: EvalTally };

export async function fetchEvalCases(signal?: AbortSignal) {
  const res = await fetch(`${API_URL}/evals/cases`, { signal });
  if (!res.ok) throw new Error(`The server answered ${res.status}.`);
  return (await res.json()) as EvalCaseInfo[];
}

/** Run the eval set; one event per checked case. Aborting `signal` stops the run server-side. */
export async function runEvals(
  options: { agent: boolean; model?: string; category?: string },
  onEvent: (event: EvalEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API_URL}/evals/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(options),
    signal,
  });
  if (!res.ok || !res.body) {
    const body = await res.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : `The server answered ${res.status}.`);
  }
  await readServerEvents(res.body, (type, data) => onEvent({ type, data } as EvalEvent));
}
