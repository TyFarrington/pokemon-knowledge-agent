import { metricsOf, type Counts, type DailyTotal, type EvalPoint } from "@/lib/evaluator";

/**
 * Every chartable metric. All share one 0–100 axis without any rescaling: CAI-v1 is an index out
 * of 100 and the rest are percentages of claims, so overlaying them never normalises anything.
 * `lowerIsBetter` marks metrics where down is good (contradictions). Colour and marker shape are
 * the same on KPI cards, chart lines, chips and tooltips.
 */
export const SERIES = {
  cai: { label: "Composite Accuracy Index (CAI-v1)", short: "CAI", color: "#5ce1e6", unit: "index", lowerIsBetter: false },
  exact_correctness: {
    label: "Deterministic factual correctness",
    short: "Correctness",
    color: "#3DDC97",
    unit: "percent",
    lowerIsBetter: false,
  },
  grounding_rate: { label: "Grounding rate", short: "Grounding", color: "#a98bff", unit: "percent", lowerIsBetter: false },
  contradiction_rate: {
    label: "Canonical contradiction rate",
    short: "Contradictions",
    color: "#FF6B81",
    unit: "percent",
    lowerIsBetter: true,
  },
  verification_coverage: {
    label: "Verification coverage",
    short: "Coverage",
    color: "#f0c45a",
    unit: "percent",
    lowerIsBetter: false,
  },
  exact_contradiction_rate: {
    label: "Deterministic contradiction rate",
    short: "Contradictions",
    color: "#FF6B81",
    unit: "percent",
    lowerIsBetter: true,
  },
  exact_coverage: {
    label: "Deterministic coverage",
    short: "Coverage",
    color: "#f0c45a",
    unit: "percent",
    lowerIsBetter: false,
  },
} as const;
export type SeriesKey = keyof typeof SERIES;

/** Which series each analysis layer can chart; the first is shown by default. */
export const LAYER_SERIES = {
  combined: ["cai", "exact_correctness", "grounding_rate", "contradiction_rate", "verification_coverage"],
  deterministic: ["exact_correctness", "exact_contradiction_rate", "exact_coverage", "grounding_rate"],
} as const satisfies Record<string, readonly SeriesKey[]>;

/** Numerator and denominator per series, from one response's (or one day's) integer counts. */
export function ratiosOf(c: Counts): Partial<Record<SeriesKey, { n: number; d: number }>> {
  const r = c.d_s + c.d_c + c.m_s + c.m_c;
  return {
    exact_correctness: { n: c.d_s, d: c.d_s + c.d_c },
    grounding_rate: { n: c.g, d: c.n },
    contradiction_rate: { n: c.d_c + c.m_c, d: c.n },
    verification_coverage: { n: r, d: c.n },
    exact_contradiction_rate: { n: c.d_c, d: c.n },
    exact_coverage: { n: c.d_s + c.d_c, d: c.n },
  };
}

export interface RowMeta {
  kind: "response" | "daily";
  mode?: EvalPoint["mode"];
  model?: string;
  caseId?: string | null;
  status?: EvalPoint["status"];
  reason?: string | null;
  responses?: number; // daily totals: how many responses the day sums
  ratios: Partial<Record<SeriesKey, { n: number; d: number }>>;
}

type Row = { t: number; meta: RowMeta } & Partial<Record<SeriesKey, number | null>>;
export interface ChartData {
  responses: (Row & { id: string })[];
  daily: Row[];
  gaps: { t: number; y: number; id: string; reason: string; meta: RowMeta }[];
}

const pct = (v: number | null | undefined) => (v == null ? null : v * 100);
const words = (s: string) => s.replaceAll("_", " ");

export function buildChartData(points: EvalPoint[], daily: DailyTotal[]): ChartData {
  const responses: ChartData["responses"] = [];
  const gaps: ChartData["gaps"] = [];
  for (const p of points) {
    const t = Date.parse(p.created_at);
    const m = p.metrics;
    const reason = p.status_reason || p.na_reasons.join(", ") || null;
    const meta: RowMeta = {
      kind: "response",
      mode: p.mode,
      model: p.model,
      caseId: p.golden_case_id,
      status: p.status,
      reason: reason && words(reason),
      ratios: p.counts ? ratiosOf(p.counts) : {},
    };
    responses.push({
      t,
      id: p.id,
      meta,
      cai: p.cai,
      exact_correctness: pct(m?.exact_correctness?.value),
      grounding_rate: pct(m?.grounding_rate?.value),
      contradiction_rate: pct(m?.contradiction_rate?.value),
      verification_coverage: pct(m?.verification_coverage?.value),
      exact_contradiction_rate: pct(m?.exact_contradiction_rate?.value),
      exact_coverage: pct(m?.exact_coverage?.value),
    });
    if (p.cai === null) gaps.push({ t, y: 0, id: p.id, reason: words(reason ?? p.status), meta });
  }
  const rows = daily.map((d) => {
    const m = metricsOf(d.counts);
    return {
      t: Date.parse(`${d.day}T12:00:00Z`),
      meta: { kind: "daily" as const, responses: d.responses, ratios: ratiosOf(d.counts) },
      cai: d.cai,
      exact_correctness: pct(m.exact_correctness.value),
      grounding_rate: pct(m.grounding_rate.value),
      contradiction_rate: pct(m.contradiction_rate.value),
      verification_coverage: pct(m.verification_coverage.value),
      exact_contradiction_rate: pct(m.exact_contradiction_rate.value),
      exact_coverage: pct(m.exact_coverage.value),
    };
  });
  return { responses, daily: rows, gaps };
}
