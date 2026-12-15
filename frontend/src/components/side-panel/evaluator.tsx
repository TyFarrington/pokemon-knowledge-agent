"use client";

import { FlaskConical, RefreshCw, SlidersHorizontal, TriangleAlert } from "lucide-react";
import dynamic from "next/dynamic";
import { useCallback, useEffect, useId, useMemo, useState } from "react";

import { BenchmarkRunner } from "@/components/side-panel/benchmark-runner";
import { ClaimInspector } from "@/components/side-panel/claim-inspector";
import {
  DOCS,
  InfoTip,
  LAYERS,
  LOW_COVERAGE,
  LOW_COVERAGE_DOC,
  MetricDoc,
  type LayerId,
} from "@/components/side-panel/evaluator-info";
import { Marker } from "@/components/side-panel/evaluator-marker";
import { buildChartData, LAYER_SERIES, SERIES, type SeriesKey } from "@/components/side-panel/evaluator-series";
import { PanelSection } from "@/components/side-panel/panel-section";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  addSums,
  caiFromSums,
  categoryOf,
  cohortKey,
  dailyTotals,
  fetchEvaluations,
  fetchEvaluatorSettings,
  fetchEvaluatorStatus,
  fetchTrend,
  latestCohort,
  metricsOf,
  rowKey,
  saveEvaluatorSettings,
  type EligibleSums,
  type EvalMode,
  type EvalPoint,
  type EvaluatorStatus,
  type Ratio,
  type TrendRow,
} from "@/lib/evaluator";

const EvaluatorChart = dynamic(() => import("@/components/side-panel/evaluator-chart"), {
  ssr: false,
  loading: () => <div className="h-[180px] animate-pulse rounded-lg bg-white/[0.03] motion-reduce:animate-none" />,
});

const ALL = "all";
const RANGES = { "7": "7 days", "30": "30 days", "90": "90 days", [ALL]: "All time" } as const;
type Range = keyof typeof RANGES;
const PAGE = 6;

interface Kpis {
  cai: number | null;
  correctness: Ratio;
  grounding: Ratio;
  contradiction: Ratio;
  coverage: Ratio;
  // Deterministic layer only. Equal to the combined figures while no semantic layer runs.
  exactContradiction: Ratio;
  exactCoverage: Ratio;
  verdicts: { n: number; supported: number; contradicted: number; unknown: number; abstained: number };
}

const ratio = (numerator: number, denominator: number): Ratio => ({
  numerator,
  denominator,
  value: denominator > 0 ? numerator / denominator : null,
});

function kpisFromSums(e: EligibleSums): Kpis {
  return {
    cai: caiFromSums(e),
    // Without the semantic layer every resolved claim is deterministic, so S/R is the
    // deterministic correctness; the backend's daily rows make the same identity.
    correctness: ratio(e.s, e.r),
    grounding: ratio(e.g, e.n),
    contradiction: ratio(e.r - e.s, e.n),
    coverage: ratio(e.r, e.n),
    exactContradiction: ratio(e.r - e.s, e.n),
    exactCoverage: ratio(e.r, e.n),
    // Daily sums don't split unknown from abstained, so everything unresolved counts as unknown.
    verdicts: { n: e.n, supported: e.s, contradicted: e.r - e.s, unknown: e.n - e.r, abstained: 0 },
  };
}

const sinceOf = (range: Range) =>
  range === ALL ? undefined : new Date(Date.now() - Number(range) * 86_400_000).toISOString();

/**
 * Evaluator analytics: KPIs for the newest version cohort, the per-response history with
 * older daily totals, claim inspection and, collapsed below, the benchmark runner. Everything is
 * read from the local /evaluator and /evaluations endpoints; nothing here calls a model.
 */
export function Evaluator() {
  const toggleId = useId();
  const dailyId = useId();
  const [status, setStatus] = useState<EvaluatorStatus | null>(null);
  const [saving, setSaving] = useState(false);
  const [mode, setMode] = useState<EvalMode | typeof ALL>(ALL);
  const [modelKey, setModelKey] = useState(ALL);
  const [range, setRange] = useState<Range>("30");
  const [category, setCategory] = useState(ALL);
  const [layer, setLayer] = useState<LayerId>("combined");
  const [series, setSeries] = useState<SeriesKey[]>(["cai"]);
  const [showDaily, setShowDaily] = useState(true);
  const [advanced, setAdvanced] = useState(false);
  const [points, setPoints] = useState<EvalPoint[] | null>(null);
  const [trend, setTrend] = useState<TrendRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [shown, setShown] = useState(PAGE);
  const [reload, setReload] = useState(0);

  const [provider, model] = modelKey === ALL ? [undefined, undefined] : modelKey.split("\u0000");

  useEffect(() => {
    const controller = new AbortController();
    fetchEvaluatorStatus(controller.signal)
      .then(setStatus)
      .catch((e: Error) => e.name !== "AbortError" && setError(`Evaluator status didn't load: ${e.message}`));
    return () => controller.abort();
  }, [reload]);

  useEffect(() => {
    const controller = new AbortController();
    const m = mode === ALL ? undefined : mode;
    Promise.all([
      fetchEvaluations({ mode: m, provider, model, since: sinceOf(range), limit: 500 }, controller.signal),
      fetchTrend({ mode: m }, controller.signal),
    ])
      .then(([p, t]) => {
        setPoints(p);
        setTrend(t);
        setError(null);
      })
      .catch((e: Error) => e.name !== "AbortError" && setError(`Evaluator history didn't load: ${e.message}`));
    return () => controller.abort();
  }, [mode, provider, model, range, reload]);

  const toggleEvaluator = useCallback(async (on: boolean) => {
    setSaving(true);
    try {
      const current = await fetchEvaluatorSettings();
      await saveEvaluatorSettings({ ...current, mode: on ? "deterministic" : "off" });
      setReload((n) => n + 1);
    } catch (e) {
      setError(`Couldn't change the evaluator: ${(e as Error).message}`);
    } finally {
      setSaving(false);
    }
  }, []);

  // Options come from the daily totals too, so a model whose details expired is still listed.
  const modelOptions = useMemo(() => {
    const keys = new Set<string>();
    trend?.forEach((r) => keys.add(`${r.provider}\u0000${r.model}`));
    points?.forEach((p) => keys.add(`${p.provider}\u0000${p.model}`));
    return [...keys].sort();
  }, [trend, points]);

  const categories = useMemo(() => {
    const set = new Set<string>();
    points?.forEach((p) => {
      const c = categoryOf(p);
      if (c) set.add(c);
    });
    return [...set].sort();
  }, [points]);

  const view = useMemo(() => {
    const all = points ?? [];
    const filtered = category === ALL ? all : all.filter((p) => categoryOf(p) === category);
    const cohort = latestCohort(filtered);
    const sinceDay = sinceOf(range)?.slice(0, 10);
    const rows = (trend ?? []).filter(
      (r) => (!provider || (r.provider === provider && r.model === model)) && (!sinceDay || r.day >= sinceDay),
    );
    // Without per-response details (expired or deleted), the newest daily cohort stands in.
    const newestRow = [...rows].reverse().find((r) => r.versions.some(Boolean));
    const key = cohort?.key ?? (newestRow ? rowKey(newestRow) : "");
    const daily = dailyTotals(rows, key);
    let kpis: Kpis | null = null;
    let kpiSource: "responses" | "daily" | null = null;
    if (cohort && cohort.eligible > 0) {
      const m = metricsOf(cohort.counts);
      const c = cohort.counts;
      kpis = {
        cai: m.cai,
        correctness: m.exact_correctness,
        grounding: m.grounding_rate,
        contradiction: m.contradiction_rate,
        coverage: m.verification_coverage,
        exactContradiction: m.exact_contradiction_rate,
        exactCoverage: m.exact_coverage,
        verdicts: { n: c.n, supported: c.d_s, contradicted: c.d_c, unknown: c.u, abstained: c.a },
      };
      kpiSource = "responses";
    } else if (!cohort && category === ALL && daily.days.some((d) => d.eligible > 0)) {
      kpis = kpisFromSums(daily.days.reduce((acc, d) => addSums(acc, d.eligibleCounts), { n: 0, s: 0, g: 0, r: 0 }));
      kpiSource = "daily";
    }
    // The chart draws one cohort: the KPI's source and versions. Unscored responses of the same
    // source stay as gap markers; everything else is listed below but never drawn on the same line.
    const drawn = cohort
      ? filtered.filter((p) => (p.counts ? cohortKey(p.mode, p.versions) === cohort.key : p.mode === cohort.mode))
      : filtered;
    // Daily totals fill in only the days before the oldest per-response detail (where details
    // have expired), so the two layers never overlap. They don't record the question, so a
    // category filter can't apply to them.
    const firstDetailDay = filtered[0]?.created_at.slice(0, 10);
    const dailyDays =
      category === ALL ? daily.days.filter((d) => !firstDetailDay || d.day < firstDetailDay) : [];
    return { filtered, drawn, cohort, daily: { ...daily, days: dailyDays }, kpis, kpiSource };
  }, [points, trend, category, range, provider, model]);

  const chartData = useMemo(() => buildChartData(view.drawn, view.daily.days), [view]);
  const notDrawn = view.filtered.length - view.drawn.length;
  const recent = useMemo(() => [...view.filtered].reverse(), [view.filtered]);
  const off = status?.mode === "off";
  const loading = points === null && !error;
  const hasHistory = view.filtered.length > 0 || view.daily.days.length > 0;
  const toggleSeries = (key: SeriesKey) =>
    setSeries((s) => (s.includes(key) ? (s.length > 1 ? s.filter((k) => k !== key) : s) : [...s, key]));
  const chooseLayer = (next: LayerId) => {
    setLayer(next);
    if (next === "combined" || next === "deterministic") setSeries([LAYER_SERIES[next][0]]);
  };
  const analysable = layer === "combined" || layer === "deterministic";
  const chartKeys: readonly SeriesKey[] = analysable ? LAYER_SERIES[layer] : [];

  const scoring = status !== null && !off;
  const advancedCount = (modelKey !== ALL ? 1 : 0) + (category !== ALL ? 1 : 0);

  return (
    <PanelSection
      id="evaluator"
      icon={<FlaskConical className="size-4.5" aria-hidden />}
      title="Evaluator"
      summary={
        status === null
          ? "Loading…"
          : off
            ? "Scoring off"
            : view.kpis?.cai != null
              ? `CAI-v1 ${view.kpis.cai.toFixed(1)} · ${view.cohort?.eligible ?? 0} scored`
              : "Scoring on · nothing scored yet"
      }
    >
      <div className="-mt-1 space-y-3">
        {/* 1. Status: one row, not a card. */}
        <div className="@container flex h-8 items-center gap-2">
          <span
            className={`size-2 shrink-0 rounded-full ${scoring ? "bg-[#3DDC97] shadow-[0_0_8px_#3DDC97aa]" : "bg-dust/50"}`}
            aria-hidden
          />
          <label htmlFor={toggleId} className="text-[0.8125rem] font-medium whitespace-nowrap text-starlight">
            Score new answers
          </label>
          <span className="truncate text-xs text-dust @max-[23rem]:hidden">Local · never calls a model</span>
          <Switch
            id={toggleId}
            className="ml-auto"
            checked={scoring}
            onCheckedChange={(on) => void toggleEvaluator(on)}
            disabled={status === null || saving}
          />
        </div>

        {/* 2. Filters: one row; model and category behind "Filters". */}
        <Filters
          mode={mode}
          setMode={(m) => {
            setMode(m);
            if (m === "dynamic") setCategory(ALL);
            setSelected(null);
          }}
          modelKey={modelKey}
          setModelKey={(k) => {
            setModelKey(k);
            setSelected(null);
          }}
          modelOptions={modelOptions}
          range={range}
          setRange={setRange}
          category={category}
          setCategory={setCategory}
          categories={categories}
          advanced={advanced}
          setAdvanced={setAdvanced}
          advancedCount={advancedCount}
        />

        {error && (
          <p role="alert" className="rounded-lg border border-[#FF6B81]/40 bg-[#FF6B81]/[0.07] px-3 py-2 text-[0.8125rem] text-starlight">
            {error}
          </p>
        )}

        {loading ? (
          <p className="py-6 text-center text-[0.8125rem] text-dust" role="status">
            Loading evaluator history…
          </p>
        ) : !hasHistory ? (
          <div className="rounded-xl border border-dashed border-white/[0.1] px-4 py-5 text-center">
            <p className="text-[0.8125rem] font-medium text-starlight">No evaluations here yet</p>
            <p className="mx-auto mt-0.5 max-w-[34ch] text-xs leading-relaxed text-dust">
              {off
                ? "Turn on scoring above and new chat answers will appear here."
                : "Send a message in chat, or widen the dates and filters."}
            </p>
          </div>
        ) : (
          <>
            {/* 3. Layer: combined overview by default; each layer can be analysed on its own. */}
            <LayerSelector layer={layer} onChange={chooseLayer} scoring={scoring} />

            {layer === "combined" && <CombinedKpis kpis={view.kpis} view={view} />}
            {layer === "deterministic" && <DeterministicKpis kpis={view.kpis} view={view} />}
            {!analysable && <UnavailableLayer layer={layer} />}

            {/* 4. Chart, for the layers that produce per-response numbers. */}
            {analysable && (
              <Group
                title="Accuracy over time"
                action={
                  <>
                    <InfoTip label="How the chart is drawn" align="end">
                      <MetricDoc
                        title="Accuracy over time"
                        what="One point per scored response, for one source (chat answers or benchmark runs) and one evaluator version at a time, so incompatible results are never mixed on a line."
                        reading="Every series shares one 0–100 axis with no rescaling: CAI-v1 is an index out of 100; the others are percentages of claims. Series marked ↓ are better when lower. Hover or focus a point for its counts."
                        caveat="Dashed lines are anonymised daily totals kept after per-response details expire, computed from summed claim counts, never averaged. An amber tick is a response with no score (N/A or not evaluated), never a zero."
                      />
                    </InfoTip>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="size-7 text-dust hover:text-starlight"
                      onClick={() => setReload((n) => n + 1)}
                      aria-label="Refresh evaluator history"
                    >
                      <RefreshCw className="size-3.5" aria-hidden />
                    </Button>
                  </>
                }
              >
                <div role="group" aria-label="Metrics on the chart" className="flex flex-wrap rounded-lg bg-white/[0.03] p-0.5">
                  {chartKeys.map((key) => {
                    const on = series.includes(key);
                    return (
                      <button
                        key={key}
                        type="button"
                        aria-pressed={on}
                        title={`${SERIES[key].label}${SERIES[key].lowerIsBetter ? " (lower is better)" : ""}`}
                        onClick={() => toggleSeries(key)}
                        className={`inline-flex h-7 grow items-center justify-center gap-1 rounded-md px-1 text-xs whitespace-nowrap transition focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-cyan ${
                          on ? "bg-white/[0.09] text-starlight" : "text-dust hover:text-starlight"
                        }`}
                      >
                        <Marker series={key} hollow={!on} size={8} />
                        {SERIES[key].short}
                        {SERIES[key].lowerIsBetter && (
                          <span aria-hidden className="text-dust/80">
                            ↓
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
                <div
                  role="img"
                  aria-label={`Line chart of ${series.map((k) => SERIES[k].label).join(", ")} for ${view.drawn.length} responses${
                    showDaily && view.daily.days.length ? ` and ${view.daily.days.length} daily totals` : ""
                  }, on a 0 to 100 scale. Pick a response in the list below to inspect it.`}
                >
                  <EvaluatorChart
                    data={chartData}
                    series={series.filter((k) => chartKeys.includes(k))}
                    showDaily={showDaily}
                    layerLabel={
                      layer === "combined" ? "Combined verdicts (deterministic only for now)" : "Deterministic verdicts only"
                    }
                    onSelect={setSelected}
                  />
                </div>
                <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 text-xs text-dust">
                  <span className="flex items-center gap-1.5">
                    <span className="h-[2px] w-3.5 rounded-full bg-dust" aria-hidden /> Responses
                  </span>
                  {view.daily.days.length > 0 && (
                    <label htmlFor={dailyId} className="flex cursor-pointer items-center gap-1.5">
                      <span className="w-3.5 border-t-2 border-dashed border-dust/70" aria-hidden /> Daily totals
                      <Switch id={dailyId} checked={showDaily} onCheckedChange={setShowDaily} className="scale-75" />
                    </label>
                  )}
                  <span className="flex items-center gap-1.5">
                    <span className="h-2.5 w-[3px] rounded-full bg-[#FFD95A]" aria-hidden /> No score
                  </span>
                  <span className="text-dust/80">↓ lower is better</span>
                  {notDrawn > 0 && (
                    <span className="ml-auto" title="Responses from another source or evaluator version aren't drawn on this line.">
                      {notDrawn} not charted
                    </span>
                  )}
                </div>
                {category !== ALL && (
                  <p className="text-xs text-dust">
                    Daily totals don&rsquo;t record the question, so they&rsquo;re hidden while a category is selected.
                  </p>
                )}
              </Group>
            )}

            {selected && <ClaimInspector id={selected} onClose={() => setSelected(null)} />}

            <Group title="Recent responses" meta={`${recent.length}`}>
              <ResponseList points={recent.slice(0, shown)} selected={selected} onSelect={setSelected} />
              {recent.length > shown && (
                <Button
                  variant="ghost"
                  className="h-8 w-full text-[0.8125rem] text-dust hover:text-starlight"
                  onClick={() => setShown((n) => n + PAGE)}
                >
                  Show {Math.min(PAGE, recent.length - shown)} more
                </Button>
              )}
            </Group>
          </>
        )}

        <BenchmarkRunner />
      </div>
    </PanelSection>
  );
}

/** A titled block inside the section, separated by a hairline instead of another card. */
function Group({
  title,
  meta,
  action,
  children,
}: {
  title: string;
  meta?: string;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="space-y-2 border-t border-white/[0.06] pt-2.5">
      <header className="flex h-7 items-center gap-2">
        <h3 className="text-[0.8125rem] font-semibold text-starlight">{title}</h3>
        {meta && <span className="text-xs text-dust tabular-nums">{meta}</span>}
        {action && <span className="ml-auto flex items-center">{action}</span>}
      </header>
      {children}
    </section>
  );
}

const TRIGGER =
  "h-8 w-full rounded-lg border-white/[0.08] bg-white/[0.03] px-2.5 text-[0.8125rem] text-starlight data-[size=default]:h-8";

const SOURCES: { value: EvalMode | typeof ALL; label: string }[] = [
  { value: ALL, label: "All" },
  { value: "dynamic", label: "Chat" },
  { value: "offline", label: "Benchmarks" },
];

function Filters(props: {
  mode: EvalMode | typeof ALL;
  setMode: (m: EvalMode | typeof ALL) => void;
  modelKey: string;
  setModelKey: (k: string) => void;
  modelOptions: string[];
  range: Range;
  setRange: (r: Range) => void;
  category: string;
  setCategory: (c: string) => void;
  categories: string[];
  advanced: boolean;
  setAdvanced: (open: boolean) => void;
  advancedCount: number;
}) {
  const categoryDisabled = props.mode === "dynamic" || props.categories.length === 0;
  const panelId = useId();
  return (
    <div className="@container space-y-2">
      <div className="flex items-center gap-1.5">
        <div role="radiogroup" aria-label="Source" className="flex h-8 shrink-0 rounded-lg bg-white/[0.03] p-0.5">
          {SOURCES.map((s) => (
            <button
              key={s.value}
              type="button"
              role="radio"
              aria-checked={props.mode === s.value}
              onClick={() => props.setMode(s.value)}
              className={`rounded-md px-2.5 text-xs transition focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-cyan ${
                props.mode === s.value ? "bg-white/[0.09] font-medium text-starlight" : "text-dust hover:text-starlight"
              }`}
            >
              {s.label}
            </button>
          ))}
        </div>
        <Select value={props.range} onValueChange={(v) => props.setRange(v as Range)}>
          <SelectTrigger className={`${TRIGGER} min-w-0 flex-1`} aria-label="Dates">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {(Object.keys(RANGES) as Range[]).map((r) => (
              <SelectItem key={r} value={r}>
                {RANGES[r]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <button
          type="button"
          aria-expanded={props.advanced}
          aria-controls={panelId}
          onClick={() => props.setAdvanced(!props.advanced)}
          className={`inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2.5 text-xs transition focus-visible:outline-2 focus-visible:outline-cyan ${
            props.advanced || props.advancedCount ? "bg-white/[0.09] text-starlight" : "bg-white/[0.03] text-dust hover:text-starlight"
          }`}
        >
          <SlidersHorizontal className="size-3.5" aria-hidden />
          <span className="@max-[23rem]:sr-only">Filters</span>
          {props.advancedCount > 0 && (
            <span className="grid size-4 place-items-center rounded-full bg-cyan text-[0.625rem] font-semibold text-void">
              {props.advancedCount}
            </span>
          )}
        </button>
      </div>
      {props.advanced && (
        <div id={panelId} className="grid grid-cols-2 gap-1.5">
          <Select value={props.modelKey} onValueChange={props.setModelKey}>
            <SelectTrigger className={TRIGGER} aria-label="Provider and model">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All models</SelectItem>
              {props.modelOptions.map((k) => {
                const [provider, model] = k.split("\u0000");
                // "anthropic/claude-haiku-4-5" → "claude-haiku-4-5": the provider is already a prefix.
                const short = model.startsWith(`${provider}/`) ? model.slice(provider.length + 1) : model;
                return (
                  <SelectItem key={k} value={k} title={model}>
                    {short}
                  </SelectItem>
                );
              })}
            </SelectContent>
          </Select>
          <Select value={props.category} onValueChange={props.setCategory} disabled={categoryDisabled}>
            <SelectTrigger
              className={TRIGGER}
              aria-label="Benchmark category"
              title={categoryDisabled ? "Categories exist only for benchmark runs" : undefined}
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All categories</SelectItem>
              {props.categories.map((c) => (
                <SelectItem key={c} value={c}>
                  {c}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {props.category !== ALL && (
            <p className="col-span-2 text-xs text-dust">Benchmark runs only: chat answers have no category.</p>
          )}
        </div>
      )}
    </div>
  );
}

const pctText = (r: Ratio) => (r.value === null ? "N/A" : `${(r.value * 100).toFixed(1)}%`);

type KpiView = { cohort: ReturnType<typeof latestCohort>; kpiSource: "responses" | "daily" | null };

/**
 * One KPI: its own small rounded card. Label with the metric's marker and an info button; value
 * and its integer counts on one line. `unit` says what the denominator counts.
 */
function KpiCard({ series, ratio, unit }: { series: keyof typeof DOCS & SeriesKey; ratio: Ratio | null; unit: string }) {
  const s = SERIES[series];
  const counts = ratio && ratio.denominator > 0;
  return (
    <div className="min-w-0 rounded-xl border border-white/[0.06] bg-white/[0.025] px-3 py-2">
      <dt className="flex items-center gap-1.5 text-xs text-dust">
        <Marker series={series} size={8} />
        <span className="truncate">{s.short}</span>
        {s.lowerIsBetter && (
          <span className="text-dust/70" title="Lower is better">
            ↓<span className="sr-only"> lower is better</span>
          </span>
        )}
        <span className="sr-only">({s.label})</span>
        <InfoTip label={`About ${s.label}`} align="end" className="ml-auto">
          {DOCS[series]}
        </InfoTip>
      </dt>
      <dd className="mt-1 flex items-baseline justify-between gap-2">
        <span className="font-display text-lg leading-none font-semibold text-starlight tabular-nums">
          {ratio ? pctText(ratio) : "N/A"}
        </span>
        <span className="truncate text-xs text-dust/80 tabular-nums">
          {counts ? (
            <>
              {ratio.numerator}/{ratio.denominator} {unit}
            </>
          ) : (
            "no claims"
          )}
        </span>
      </dd>
    </div>
  );
}

/** "Low verification coverage": a small amber flag that explains itself on click, tap or hover. */
function LowCoverageFlag({ coverage }: { coverage: Ratio }) {
  if (coverage.value === null || coverage.value >= LOW_COVERAGE) return null;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="inline-flex h-6 shrink-0 items-center gap-1 rounded-full bg-[#f0c45a]/[0.12] px-2 text-xs text-[#f0c45a] transition hover:bg-[#f0c45a]/20 focus-visible:outline-2 focus-visible:outline-cyan"
        >
          <TriangleAlert className="size-3" aria-hidden />
          Low coverage
        </button>
      </PopoverTrigger>
      <PopoverContent side="bottom" align="end" className="w-[min(20rem,calc(100vw-2rem))] space-y-2 text-xs leading-relaxed">
        {LOW_COVERAGE_DOC}
        <p className="text-starlight tabular-nums">
          Here: {coverage.numerator} of {coverage.denominator} claims checked ({pctText(coverage)}).
        </p>
      </PopoverContent>
    </Popover>
  );
}

/** Combined overview: CAI-v1 summary, then the four answer-level KPIs as separate cards. */
function CombinedKpis({ kpis, view }: { kpis: Kpis | null; view: KpiView }) {
  return (
    <div className="space-y-2">
      <section aria-label="Composite Accuracy Index" className="glass rounded-xl px-3.5 py-2.5">
        <div className="flex items-center gap-1.5">
          <Marker series="cai" size={8} />
          <h3 className="text-xs font-medium text-dust">
            Composite Accuracy Index <span className="text-dust/70">CAI-v1</span>
          </h3>
          <InfoTip label="About the Composite Accuracy Index">{DOCS.cai}</InfoTip>
          <span className="ml-auto">{kpis && <LowCoverageFlag coverage={kpis.coverage} />}</span>
        </div>
        <div className="mt-1.5 flex items-baseline gap-1.5">
          <span className="font-display text-[1.875rem] leading-none font-bold text-cyan tabular-nums">
            {kpis?.cai != null ? kpis.cai.toFixed(1) : "N/A"}
          </span>
          {kpis?.cai != null && <span className="text-sm text-dust">/ 100</span>}
          <CohortNote view={view} />
        </div>
      </section>
      <dl className="grid grid-cols-2 gap-2">
        <KpiCard series="exact_correctness" ratio={kpis?.correctness ?? null} unit="checked" />
        <KpiCard series="grounding_rate" ratio={kpis?.grounding ?? null} unit="claims" />
        <KpiCard series="contradiction_rate" ratio={kpis?.contradiction ?? null} unit="claims" />
        <KpiCard series="verification_coverage" ratio={kpis?.coverage ?? null} unit="claims" />
      </dl>
    </div>
  );
}

const VERDICTS = [
  { key: "supported", label: "Supported", color: "#3DDC97" },
  { key: "contradicted", label: "Contradicted", color: "#FF6B81" },
  { key: "unknown", label: "Unknown", color: "#5b6188" },
  { key: "abstained", label: "Abstained", color: "#3a3f63" },
] as const;

/**
 * Deterministic layer on its own: where every extracted claim ended up (so unchecked claims are
 * visible, not hidden behind a percentage), then deterministic-only KPIs.
 */
function DeterministicKpis({ kpis, view }: { kpis: Kpis | null; view: KpiView }) {
  const v = kpis?.verdicts;
  return (
    <div className="space-y-2">
      <section aria-label="Deterministic claim verdicts" className="glass rounded-xl px-3.5 py-2.5">
        <div className="flex items-center gap-1.5">
          <h3 className="text-xs font-medium text-dust">
            Claim verdicts
            {v && v.n > 0 && <span className="text-dust/70 tabular-nums"> · {v.n} claims</span>}
          </h3>
          <InfoTip label="About claim verdicts">
            <MetricDoc
              title="Deterministic claim verdicts"
              what="Every factual claim extracted from the answers, by what the deterministic checker concluded against reference.db."
              terms={[
                ["Supported", "matches the canonical data (D_S)"],
                ["Contradicted", "conflicts with the canonical data (D_C)"],
                ["Unknown", "couldn't be resolved: not parsed by any rule, or not in reference.db"],
                ["Abstained", "the check errored or declined"],
              ]}
              caveat="Only the unknown share is left for the semantic layer to resolve; it can never change a deterministic verdict."
            />
          </InfoTip>
          <span className="ml-auto">{kpis && <LowCoverageFlag coverage={kpis.exactCoverage} />}</span>
        </div>
        {v && v.n > 0 ? (
          <>
            <div
              className="mt-2 flex h-2 overflow-hidden rounded-full bg-white/[0.05]"
              role="img"
              aria-label={VERDICTS.map((d) => `${v[d.key]} ${d.label.toLowerCase()}`).join(", ") + ` of ${v.n} claims`}
            >
              {VERDICTS.map((d) =>
                v[d.key] > 0 ? (
                  <span key={d.key} style={{ width: `${(v[d.key] / v.n) * 100}%`, backgroundColor: d.color }} />
                ) : null,
              )}
            </div>
            <ul className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-dust tabular-nums">
              {VERDICTS.filter((d) => d.key !== "abstained" || v.abstained > 0).map((d) => (
                <li key={d.key} className="flex items-center gap-1.5">
                  <span className="size-2 rounded-sm" style={{ backgroundColor: d.color }} aria-hidden />
                  <span className="text-starlight">{v[d.key]}</span> {d.label.toLowerCase()}
                </li>
              ))}
            </ul>
          </>
        ) : (
          <p className="mt-1 text-xs text-dust">No scored claims in this selection.</p>
        )}
        <div className="mt-1.5">
          <CohortNote view={view} inline={false} />
        </div>
      </section>
      <dl className="grid grid-cols-2 gap-2">
        <KpiCard series="exact_correctness" ratio={kpis?.correctness ?? null} unit="checked" />
        <KpiCard series="exact_contradiction_rate" ratio={kpis?.exactContradiction ?? null} unit="claims" />
        <KpiCard series="exact_coverage" ratio={kpis?.exactCoverage ?? null} unit="claims" />
        <KpiCard series="grounding_rate" ratio={kpis?.grounding ?? null} unit="claims" />
      </dl>
    </div>
  );
}

/** Which responses the numbers include, in one quiet line; the details sit behind the info button. */
function CohortNote({ view, inline = true }: { view: KpiView; inline?: boolean }) {
  const c = view.cohort;
  let line: string;
  let detail: React.ReactNode;
  if (view.kpiSource === "daily") {
    line = "From daily totals";
    detail = "No per-response details in this range, so the newest evaluator version's daily sums stand in.";
  } else if (c) {
    const noun = c.mode === "offline" ? "benchmark run" : "chat answer";
    const parts = [`${c.eligible} ${noun}${c.eligible === 1 ? "" : "s"}`];
    if (c.excluded) parts.push(`${c.excluded} N/A`);
    if (c.notEvaluated) parts.push(`${c.notEvaluated} unscored`);
    if (c.otherCohorts) parts.push(`${c.otherCohorts} excluded`);
    line = parts.join(" · ");
    detail = (
      <MetricDoc
        title="Which responses these numbers include"
        what={`Scored ${c.mode === "offline" ? "benchmark runs" : "chat answers"} from one evaluator version: their integer claim counts are summed, then each formula is applied once (never an average of per-response scores).`}
        reading={`N/A and unscored responses are left out${c.otherCohorts ? `, and ${c.otherCohorts} from another source or version aren't combined` : ""}.`}
        caveat={`Evaluator ${c.versions.evaluator} · data ${c.versions.canonical_data?.slice(0, 12)}`}
      />
    );
  } else return null;
  return (
    <span className={`flex min-w-0 items-center gap-1 text-xs text-dust ${inline ? "ml-auto" : ""}`}>
      <span className="truncate">{line}</span>
      <InfoTip label="Which responses these numbers include" align="end">
        {detail}
      </InfoTip>
    </span>
  );
}

const LAYER_ORDER: LayerId[] = ["combined", "deterministic", "semantic", "retrieval"];

/** Compact selector for the analysis layer, with the selected layer's status and explanation. */
function LayerSelector({
  layer,
  onChange,
  scoring,
}: {
  layer: LayerId;
  onChange: (l: LayerId) => void;
  scoring: boolean;
}) {
  const status = (id: LayerId) =>
    !LAYERS[id].available
      ? { label: "Not implemented", tone: "#8a90b8" }
      : scoring
        ? { label: "Active", tone: "#3DDC97" }
        : { label: "Off · saved results", tone: "#8a90b8" };
  const current = status(layer);
  const blurb: Record<LayerId, string> = {
    combined: "All active layers",
    deterministic: "Exact checks vs reference.db",
    semantic: "Local NLI for unresolved claims",
    retrieval: "Tool retrieval quality",
  };
  return (
    <div className="space-y-1.5">
      <div role="radiogroup" aria-label="Evaluation layer" className="flex rounded-lg bg-white/[0.03] p-0.5">
        {LAYER_ORDER.map((id) => {
          const on = id === layer;
          return (
            <button
              key={id}
              type="button"
              role="radio"
              aria-checked={on}
              onClick={() => onChange(id)}
              className={`inline-flex h-7 grow items-center justify-center gap-1.5 rounded-md px-1.5 text-xs whitespace-nowrap transition focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-cyan ${
                on ? "bg-white/[0.09] font-medium text-starlight" : "text-dust hover:text-starlight"
              }`}
            >
              <span
                aria-hidden
                className={`size-1.5 rounded-full ${LAYERS[id].available ? (scoring ? "bg-[#3DDC97]" : "bg-dust/60") : "border border-dust/60"}`}
              />
              {LAYERS[id].label}
              {!LAYERS[id].available && <span className="sr-only"> (not implemented)</span>}
            </button>
          );
        })}
      </div>
      <p className="flex items-center gap-1.5 text-xs text-dust">
        <span className="truncate">{blurb[layer]}</span>
        <span className="shrink-0 text-dust/50" aria-hidden>
          ·
        </span>
        <span className="shrink-0" style={{ color: current.tone }}>
          {current.label}
        </span>
        <InfoTip label={`About the ${LAYERS[layer].label.toLowerCase()} layer`} align="end" className="ml-auto">
          {LAYERS[layer].doc}
        </InfoTip>
      </p>
    </div>
  );
}

const PLANNED: Record<"semantic" | "retrieval", string[]> = {
  semantic: [
    "Claims newly resolved beyond the deterministic layer",
    "Entailed · contradicted · neutral · abstained",
    "Calibration and validation diagnostics",
  ],
  retrieval: [
    "Structured lookups: required-field accuracy",
    "Semantic search: Precision@k · Recall@k · MRR",
    "Graph: edge correctness",
    "Battle: seeded replay validation",
    "Routing: tool and argument diagnostics",
  ],
};

/** A layer that doesn't exist yet: what it will measure, and N/A everywhere instead of numbers. */
function UnavailableLayer({ layer }: { layer: LayerId }) {
  if (layer !== "semantic" && layer !== "retrieval") return null;
  return (
    <section
      aria-label={`${LAYERS[layer].label} layer (not implemented)`}
      className="rounded-xl border border-dashed border-white/[0.1] px-3.5 py-3"
    >
      <p className="text-[0.8125rem] font-medium text-starlight">
        {LAYERS[layer].label} layer isn&rsquo;t available yet
      </p>
      <p className="mt-0.5 text-xs leading-relaxed text-dust">
        {layer === "semantic"
          ? "It will appear once it's built, installed and enabled, and only counts toward CAI-v1 after independent validation."
          : "It will measure the tools, with its own denominators, and is never blended into CAI-v1."}
      </p>
      <ul className="mt-2 divide-y divide-white/[0.05]">
        {PLANNED[layer].map((m) => (
          <li key={m} className="flex items-center justify-between gap-3 py-1.5 text-xs">
            <span className="text-dust">{m}</span>
            <span className="shrink-0 text-dust/60">N/A</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

const STATUS_STYLE: Record<EvalPoint["status"], { label: string; color: string }> = {
  scored: { label: "Scored", color: "#8a90b8" },
  na: { label: "N/A", color: "#FFD95A" },
  skipped: { label: "Skipped", color: "#8a90b8" },
  interrupted: { label: "Interrupted", color: "#8a90b8" },
  failed: { label: "Failed", color: "#FF6B81" },
};

function ResponseList({
  points,
  selected,
  onSelect,
}: {
  points: EvalPoint[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <ul className="-mx-2">
      {points.map((p) => {
        const s = STATUS_STYLE[p.status];
        const why = p.status_reason || p.na_reasons.join(", ");
        const source = p.mode === "offline" ? (p.golden_case_id ?? "Benchmark") : "Chat";
        return (
          <li key={p.id}>
            <button
              type="button"
              onClick={() => onSelect(p.id)}
              aria-current={selected === p.id ? "true" : undefined}
              className="flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left transition hover:bg-white/[0.04] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-cyan aria-[current]:bg-cyan/[0.07]"
            >
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[0.8125rem] leading-snug text-starlight">
                  {new Date(p.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
                </span>
                <span className="block truncate text-xs leading-snug text-dust">
                  {source} · {p.model}
                  {p.counts && p.counts.n > 0 && ` · ${p.counts.d_s + p.counts.d_c}/${p.counts.n} claims checked`}
                  {why && ` · ${why.replaceAll("_", " ")}`}
                </span>
              </span>
              <span className="shrink-0 text-right">
                <span className="block font-display text-sm leading-snug font-semibold text-starlight tabular-nums">
                  {p.cai != null ? p.cai.toFixed(1) : "—"}
                </span>
                <span className="block text-xs leading-snug" style={{ color: s.color }}>
                  {s.label}
                </span>
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
