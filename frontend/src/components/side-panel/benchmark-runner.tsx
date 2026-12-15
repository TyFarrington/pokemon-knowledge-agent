"use client";

import { Check, ChevronDown, Play, Square, X } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState } from "react";

import { useSidePanel } from "@/components/side-panel/side-panel";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { fetchModels, type ModelsInfo } from "@/lib/chat";
import { fetchEvalCases, runEvals, type EvalCaseInfo, type EvalResult, type EvalTally } from "@/lib/evals";

const ALL = "all";
const PASS = "#3DDC97";
const FAIL = "#FF6B81";

/**
 * "Run benchmarks", collapsed inside the Evaluator section. Runs the grounded eval set (backend/evals) from the UI: retrieval checks are free and fast;
 * the agent level calls the selected model for every case, so it's opt-in.
 */
export function BenchmarkRunner() {
  const { modelsVersion } = useSidePanel();
  const agentSwitchId = useId();
  const failuresSwitchId = useId();
  const [cases, setCases] = useState<EvalCaseInfo[] | null>(null);
  const [models, setModels] = useState<ModelsInfo | null>(null);
  const [category, setCategory] = useState(ALL);
  const [withAgent, setWithAgent] = useState(false);
  const [model, setModel] = useState<string | null>(null);
  const [results, setResults] = useState<EvalResult[]>([]);
  const [total, setTotal] = useState(0);
  const [tally, setTally] = useState<EvalTally | null>(null);
  const [runModel, setRunModel] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [failuresOnly, setFailuresOnly] = useState(false);
  const [running, setRunning] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchEvalCases(controller.signal)
      .then(setCases)
      .catch((e: Error) => e.name !== "AbortError" && setError(`Eval cases didn't load: ${e.message}`));
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    fetchModels(controller.signal)
      .then(setModels)
      .catch(() => undefined);
    return () => controller.abort();
  }, [modelsVersion]);

  useEffect(() => () => abortRef.current?.abort(), []);

  const categories = useMemo(() => {
    const counts = new Map<string, number>();
    cases?.forEach((c) => counts.set(c.category, (counts.get(c.category) ?? 0) + 1));
    return [...counts];
  }, [cases]);

  const selectedModel = model && models?.models.some((m) => m.name === model) ? model : models?.default;
  const selectedStatus = models?.models.find((m) => m.name === selectedModel);
  const caseCount = category === ALL ? (cases?.length ?? 0) : (categories.find(([c]) => c === category)?.[1] ?? 0);
  const agentBlocked = withAgent && (!selectedStatus || !selectedStatus.ready);

  async function start() {
    const controller = new AbortController();
    abortRef.current = controller;
    setRunning(true);
    setResults([]);
    setTally(null);
    setError(null);
    setTotal(0);
    setRunModel(null);
    try {
      await runEvals(
        {
          agent: withAgent,
          model: withAgent ? selectedModel : undefined,
          category: category === ALL ? undefined : category,
        },
        (event) => {
          if (event.type === "start") {
            setTotal(event.data.total);
            setRunModel(event.data.model);
          } else if (event.type === "result") setResults((r) => [...r, event.data]);
          else setTally(event.data);
        },
        controller.signal,
      );
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError((e as Error).message);
    } finally {
      abortRef.current = null;
      setRunning(false);
    }
  }

  const stop = () => abortRef.current?.abort();
  const shown = failuresOnly ? results.filter((r) => !r.passed) : results;
  const failed = results.filter((r) => !r.passed).length;
  const finished = !running && tally !== null;
  const stopped = !running && tally === null && results.length > 0 && !error;

  return (
    <details className="group/runner border-t border-white/[0.06] pt-2">
      <summary className="-mx-2 flex min-h-11 cursor-pointer list-none items-center gap-2 rounded-lg px-2 select-none hover:bg-white/[0.04] focus-visible:outline-2 focus-visible:outline-cyan [&::-webkit-details-marker]:hidden">
        <span className="flex min-w-0 flex-1 items-baseline gap-2">
          <span className="text-sm font-semibold text-starlight">Run benchmarks</span>
          <span className="truncate text-xs text-dust">
            {running
              ? `Running… ${results.length} done`
              : finished
                ? `Last run: ${results.length - failed}/${results.length} passed`
                : `${cases?.length ?? "…"} questions`}
          </span>
        </span>
        <ChevronDown className="size-4 shrink-0 text-dust transition-transform group-open/runner:rotate-180" aria-hidden />
      </summary>
      <div className="space-y-4 pt-2">
      <p className="text-xs leading-relaxed text-dust">
        Check routing and grounding against {cases?.length ?? "the"} questions whose answers were read from the
        database. Retrieval checks run locally for free.
      </p>

      <div className="space-y-3">
        <div>
          <p className="mb-1.5 text-[0.8125rem] text-dust">Questions</p>
          <Select value={category} onValueChange={setCategory} disabled={running || !cases}>
            <SelectTrigger className="h-9 w-full rounded-lg border-white/[0.08] bg-white/[0.03] text-[0.8125rem]" aria-label="Question category">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All categories ({cases?.length ?? 0})</SelectItem>
              {categories.map(([c, n]) => (
                <SelectItem key={c} value={c}>
                  {c} ({n})
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-2">
          <label htmlFor={agentSwitchId} className="flex items-center justify-between gap-3 text-[0.8125rem] text-starlight">
            <span>
              Also run the agent
              <span className="block text-xs text-dust">Calls the model once per question; uses API credits.</span>
            </span>
            <Switch id={agentSwitchId} checked={withAgent} onCheckedChange={setWithAgent} disabled={running} />
          </label>
          {withAgent && (
            <>
              <Select value={selectedModel ?? ""} onValueChange={setModel} disabled={running || !models}>
                <SelectTrigger className="h-9 w-full rounded-lg border-white/[0.08] bg-white/[0.03] font-mono text-xs" aria-label="Model to evaluate">
                  <SelectValue placeholder="Loading models…" />
                </SelectTrigger>
                <SelectContent>
                  {models?.models.map((m) => (
                    <SelectItem key={m.name} value={m.name} className="font-mono text-sm">
                      {m.name}
                      {!m.ready && <span className="ml-2 font-sans text-xs text-dust">needs key</span>}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {agentBlocked && selectedStatus && (
                <p className="text-xs text-[#FFD95A]">
                  {selectedStatus.name} needs {selectedStatus.missing_keys.join(", ")}. Add the key above first.
                </p>
              )}
            </>
          )}
        </div>

        {running ? (
          <Button variant="outline" className="h-10 w-full rounded-lg" onClick={stop}>
            <Square aria-hidden />
            Stop
          </Button>
        ) : (
          <Button
            className="h-10 w-full rounded-lg font-display font-semibold"
            onClick={() => void start()}
            disabled={!cases || caseCount === 0 || agentBlocked}
          >
            <Play aria-hidden />
            Run {caseCount} {caseCount === 1 ? "question" : "questions"}
            {withAgent ? " (retrieval + agent)" : ""}
          </Button>
        )}
      </div>

      {error && (
        <p role="alert" className="rounded-xl border border-[#FF6B81]/40 bg-[#FF6B81]/[0.07] px-4 py-3 text-sm text-starlight">
          {error}
        </p>
      )}

      {(running || results.length > 0) && (
        <div className="space-y-3">
          <Progress done={results.length} total={total} />
          <div className="flex flex-wrap items-center gap-2 text-sm" role="status">
            {running && <span className="text-dust">Running… {results.length} of {total || "?"}</span>}
            {stopped && <span className="text-dust">Stopped after {results.length} of {total}.</span>}
            {finished &&
              tally &&
              (["retrieval", "agent"] as const).map(
                (level) =>
                  tally[level] && (
                    <Score
                      key={level}
                      label={level === "agent" ? `Agent · ${runModel}` : "Retrieval"}
                      {...tally[level]}
                    />
                  ),
              )}
          </div>
          {failed > 0 && (
            <label htmlFor={failuresSwitchId} className="flex items-center gap-2 text-sm text-dust">
              <Switch id={failuresSwitchId} checked={failuresOnly} onCheckedChange={setFailuresOnly} />
              Failures only ({failed})
            </label>
          )}
          <ul className="divide-y divide-white/[0.06] overflow-hidden rounded-xl border border-white/[0.08]">
            {shown.map((r) => (
              <ResultRow key={`${r.level}:${r.id}`} result={r} />
            ))}
            {shown.length === 0 && <li className="px-4 py-4 text-center text-sm text-dust">Nothing failed.</li>}
          </ul>
        </div>
      )}
      </div>
    </details>
  );
}

function Progress({ done, total }: { done: number; total: number }) {
  const pct = total ? Math.round((done / total) * 100) : 0;
  return (
    <div
      role="progressbar"
      aria-label="Eval progress"
      aria-valuemin={0}
      aria-valuemax={total || undefined}
      aria-valuenow={done}
      className="h-1.5 overflow-hidden rounded-full bg-white/[0.08]"
    >
      <div className="h-full rounded-full bg-cyan transition-[width] motion-reduce:transition-none" style={{ width: `${pct}%` }} />
    </div>
  );
}

function Score({ label, passed, total }: { label: string; passed: number; total: number }) {
  const ok = passed === total;
  const color = ok ? PASS : FAIL;
  return (
    <span
      className="inline-flex max-w-full items-center gap-1.5 rounded-full px-3 py-1"
      style={{ color, background: `color-mix(in oklab, ${color} 12%, transparent)` }}
    >
      {ok ? <Check className="size-3.5 shrink-0" aria-hidden /> : <X className="size-3.5 shrink-0" aria-hidden />}
      <span className="truncate">{label}</span>
      <span className="font-semibold tabular-nums">
        {passed}/{total}
      </span>
    </span>
  );
}

function ResultRow({ result }: { result: EvalResult }) {
  return (
    <li className="flex gap-3 px-3 py-2.5">
      <span
        className="mt-0.5 grid size-5 shrink-0 place-items-center rounded-full"
        style={{ color: result.passed ? PASS : FAIL, background: `color-mix(in oklab, ${result.passed ? PASS : FAIL} 14%, transparent)` }}
      >
        {result.passed ? <Check className="size-3" aria-hidden /> : <X className="size-3" aria-hidden />}
        <span className="sr-only">{result.passed ? "Passed" : "Failed"}</span>
      </span>
      <span className="min-w-0 flex-1">
        {result.turns.length > 0 && (
          <span className="block text-xs text-dust">After: {result.turns.map((t) => `“${t}”`).join(" → ")}</span>
        )}
        <span className="block text-sm text-starlight">{result.question}</span>
        <span className="mt-0.5 block text-xs text-dust">
          {result.level} · {result.category} · <span className="font-mono">{result.id}</span>
        </span>
        {!result.passed && result.detail && (
          <span className="mt-1 block font-mono text-xs break-words text-[#FF6B81]">{result.detail}</span>
        )}
      </span>
    </li>
  );
}
