import { API_URL } from "@/lib/api";

/** Client for the local evaluator endpoints. Read-only except settings and deletion. */

export type EvalMode = "dynamic" | "offline";
export type EvalStatus = "scored" | "na" | "skipped" | "interrupted" | "failed";

export const COUNT_FIELDS = [
  "n",
  "d_s",
  "d_c",
  "m_s",
  "m_c",
  "u",
  "a",
  "g",
  "g_assessed",
  "true_ungrounded",
  "false_grounded",
  "unparsed",
] as const;
export type Counts = Record<(typeof COUNT_FIELDS)[number], number>;

export interface Ratio {
  numerator: number;
  denominator: number;
  value: number | null;
}

export interface Versions {
  evaluator: string | null;
  metric_definition: string | null;
  score_formula: string | null;
  canonical_data: string | null;
  semantic_judge_enabled: boolean;
}

export interface EvalPoint {
  id: string;
  trace_id: string;
  created_at: string;
  mode: EvalMode;
  provider: string;
  model: string;
  status: EvalStatus;
  status_reason: string | null;
  assistant_message_id: number | null;
  golden_case_id: string | null;
  cai: number | null;
  na_reasons: string[];
  counts: Counts | null;
  metrics: Record<string, Ratio> | null;
  versions: Versions;
}

export interface TrendRow {
  day: string;
  mode: EvalMode;
  provider: string;
  model: string;
  versions: [string, string, string, string];
  responses: number;
  eligible: number;
  not_evaluated: number;
  cai: number | null;
  counts: Counts;
  eligible_counts: EligibleSums;
}

export interface ClaimDetail {
  claim_key: string;
  kind: string;
  spans: [number, number][];
  subject: string | null;
  args: unknown;
  status: string;
  reason: string;
  method: string;
  grounding: string;
  grounding_reason: string;
  truth_assessable: boolean;
  grounding_assessable: boolean;
  source_refs: string[];
  evidence_refs: { tool_call_id: string; tool: string; step_id?: string | number }[];
  text: string[] | null;
}

export interface Inspection {
  result: EvalPoint;
  message: "available" | "changed" | "missing" | "not_applicable";
  claims: ClaimDetail[];
}

export interface EvaluatorSettings {
  mode: "off" | "deterministic";
  detail_retention_days: number | null;
  aggregate_retention_days: number | null;
  quota_bytes: number;
  on_quota: "drop_oldest_details" | "stop_recording_details";
}

export interface EvaluatorStatus {
  mode: "off" | "deterministic";
  running: boolean;
  queued?: number;
  in_flight?: number;
  storage?: { evaluator_bytes: number; quota_bytes: number };
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, init);
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : `The server answered ${res.status}.`);
  }
  return res.json() as Promise<T>;
}

export interface PointQuery {
  mode?: EvalMode;
  provider?: string;
  model?: string;
  since?: string;
  until?: string;
  limit?: number;
}

const query = (q: object) => {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== "") params.set(k, String(v));
  const s = params.toString();
  return s ? `?${s}` : "";
};

export const fetchEvaluatorStatus = (signal?: AbortSignal) => call<EvaluatorStatus>("/evaluator/status", { signal });

export const fetchEvaluatorSettings = (signal?: AbortSignal) =>
  call<EvaluatorSettings>("/evaluator/settings", { signal });

export const saveEvaluatorSettings = (s: EvaluatorSettings) =>
  call<EvaluatorSettings>("/evaluator/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      mode: s.mode,
      detail_retention_days: s.detail_retention_days,
      aggregate_retention_days: s.aggregate_retention_days,
      quota_mib: Math.max(1, Math.round(s.quota_bytes / 1024 / 1024)),
      on_quota: s.on_quota,
    }),
  });

export const fetchEvaluations = (q: PointQuery, signal?: AbortSignal) =>
  call<EvalPoint[]>(`/evaluations${query(q)}`, { signal });

export const fetchTrend = (q: Pick<PointQuery, "mode" | "provider" | "model">, signal?: AbortSignal) =>
  call<TrendRow[]>(`/evaluations/trend${query(q)}`, { signal });

export const fetchInspection = (id: string, signal?: AbortSignal) =>
  call<Inspection>(`/evaluations/${encodeURIComponent(id)}`, { signal });

export const deleteEvaluationDetails = () => call<{ deleted_details: number }>("/evaluations", { method: "DELETE" });

export const deleteEvaluatorHistory = () => call<{ deleted: Record<string, number> }>("/evaluator/history", { method: "DELETE" });

// --- Metrics ------------------------------------------------------------------------------

/** The benchmark category of an offline point: `g001-lookup` → `lookup`. Dynamic points have none. */
export const categoryOf = (p: EvalPoint) => p.golden_case_id?.split("-").slice(1).join("-") || null;

/**
 * Responses are comparable only when every version that shapes the score matches, and chat
 * answers (dynamic) are never pooled with benchmark runs (offline).
 */
export const cohortKey = (mode: EvalMode, v: Versions) =>
  [mode, v.evaluator, v.metric_definition, v.score_formula, v.canonical_data].map((x) => x ?? "").join(" | ");

export const rowKey = (row: TrendRow) => [row.mode, ...row.versions].join(" | ");

export const isEligible = (p: EvalPoint) => p.status === "scored" && p.cai !== null && p.counts !== null;

const ratio = (numerator: number, denominator: number): Ratio => ({
  numerator,
  denominator,
  value: denominator > 0 ? numerator / denominator : null,
});

export function emptyCounts(): Counts {
  return Object.fromEntries(COUNT_FIELDS.map((f) => [f, 0])) as Counts;
}

export function addCounts(a: Counts, b: Counts): Counts {
  return Object.fromEntries(COUNT_FIELDS.map((f) => [f, a[f] + b[f]])) as Counts;
}

/** Same definitions as backend/app/evaluator/scoring.py, applied to summed integer counts. */
export function metricsOf(c: Counts) {
  const s = c.d_s + c.m_s;
  const r = c.d_s + c.d_c + c.m_s + c.m_c;
  return {
    exact_correctness: ratio(c.d_s, c.d_s + c.d_c),
    contradiction_rate: ratio(c.d_c + c.m_c, c.n),
    verification_coverage: ratio(r, c.n),
    grounding_rate: ratio(c.g, c.n),
    // Deterministic layer only: what the exact checker resolved on its own.
    exact_contradiction_rate: ratio(c.d_c, c.n),
    exact_coverage: ratio(c.d_s + c.d_c, c.n),
    cai: caiFrom(c.n, s, c.g, r),
  };
}

export interface Cohort {
  key: string;
  mode: EvalMode;
  versions: Versions;
  counts: Counts;
  eligible: number;
  excluded: number; // evaluated but not eligible (N/A) in this cohort
  notEvaluated: number; // skipped / interrupted / failed in the selection (no versions)
  otherCohorts: number; // eligible responses from other versions, left out
}

/**
 * The KPI cohort: integer counts summed over eligible responses that share the newest response's
 * versions. Responses from other versions are counted and reported, never merged.
 */
export function latestCohort(points: EvalPoint[]): Cohort | null {
  const evaluated = points.filter((p) => p.counts !== null);
  const newest = evaluated.at(-1);
  if (!newest) return null;
  const key = cohortKey(newest.mode, newest.versions);
  let counts = emptyCounts();
  let eligible = 0;
  let excluded = 0;
  let otherCohorts = 0;
  for (const p of evaluated) {
    if (cohortKey(p.mode, p.versions) !== key) {
      if (isEligible(p)) otherCohorts++;
      continue;
    }
    if (!isEligible(p)) {
      excluded++;
      continue;
    }
    counts = addCounts(counts, p.counts!);
    eligible++;
  }
  return {
    key,
    mode: newest.mode,
    versions: newest.versions,
    counts,
    eligible,
    excluded,
    notEvaluated: points.length - evaluated.length,
    otherCohorts,
  };
}

const caiFrom = (n: number, s: number, g: number, r: number) =>
  n > 0 ? Math.min(100, Math.max(0, 100 * (s / n) * (0.7 + (0.2 * g) / n + (0.1 * r) / n))) : null;

export interface DailyTotal {
  day: string;
  responses: number;
  eligible: number;
  notEvaluated: number;
  counts: Counts; // every evaluated response that day (scored + N/A)
  eligibleCounts: EligibleSums; // only responses with a CAI: the cohort score's basis
  cai: number | null;
}

export interface EligibleSums {
  n: number;
  s: number;
  g: number;
  r: number;
}

/**
 * Daily totals for one version cohort: rows for the same day (different models) are combined by
 * adding their integer counts, then the formula is applied once. Rows from other versions are
 * left out and counted (as are other sources); never-evaluated rows (blank versions) only add to `notEvaluated`.
 */
export function dailyTotals(rows: TrendRow[], key: string) {
  const byDay = new Map<string, DailyTotal>();
  let otherVersions = 0;
  for (const row of rows) {
    const blank = row.versions.every((v) => !v);
    if (blank ? !key.startsWith(`${row.mode} |`) : rowKey(row) !== key) {
      if (!blank) otherVersions += row.responses;
      continue;
    }
    const d = byDay.get(row.day) ?? {
      day: row.day,
      responses: 0,
      eligible: 0,
      notEvaluated: 0,
      counts: emptyCounts(),
      cai: null,
      eligibleCounts: { n: 0, s: 0, g: 0, r: 0 },
    };
    d.notEvaluated += row.not_evaluated;
    if (!blank) {
      d.responses += row.responses;
      d.eligible += row.eligible;
      d.counts = addCounts(d.counts, row.counts);
      d.eligibleCounts = addSums(d.eligibleCounts, row.eligible_counts);
    }
    byDay.set(row.day, d);
  }
  const days = [...byDay.values()].map((d) => ({ ...d, cai: d.eligible ? caiFromSums(d.eligibleCounts) : null }));
  return { days, otherVersions };
}

export const addSums = (a: EligibleSums, b: EligibleSums): EligibleSums => ({
  n: a.n + b.n,
  s: a.s + b.s,
  g: a.g + b.g,
  r: a.r + b.r,
});

export const caiFromSums = (e: EligibleSums) => caiFrom(e.n, e.s, e.g, e.r);

/** Summed eligible counts of a per-response cohort, in the same shape as the daily sums. */
export const sumsOf = (c: Counts): EligibleSums => ({
  n: c.n,
  s: c.d_s + c.m_s,
  g: c.g,
  r: c.d_s + c.d_c + c.m_s + c.m_c,
});
