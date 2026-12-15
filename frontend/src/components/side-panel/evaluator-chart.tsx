"use client";

import { CartesianGrid, ComposedChart, Line, ResponsiveContainer, Scatter, Tooltip, XAxis, YAxis } from "recharts";

import { markerPath } from "@/components/side-panel/evaluator-marker";
import { SERIES, type ChartData, type RowMeta, type SeriesKey } from "@/components/side-panel/evaluator-series";

const fmtDay = (t: number) => new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
const AXIS = { fill: "#8a90b8", fontSize: 11, fontFamily: "inherit" };
const GAP = "#FFD95A";

type DotProps = { cx?: number; cy?: number; value?: number | null; payload?: { id?: string } };

/** The series' shape at a point; nothing where the value is null (a gap). */
function shapeDot(key: SeriesKey, hollow: boolean, r: number) {
  const Dot = ({ cx, cy, value }: DotProps) => {
    if (cx == null || cy == null || value == null) return <g />;
    const color = SERIES[key].color;
    return (
      <path
        transform={`translate(${cx} ${cy})`}
        d={markerPath(key, r)}
        fill={hollow ? "#0b1030" : color}
        stroke={color}
        strokeWidth={hollow ? 1.4 : 0}
      />
    );
  };
  Dot.displayName = `Dot(${key})`;
  return Dot;
}

/** A short amber tick on the baseline: a response with no score. Never drawn as a zero value. */
function GapTick({ cx, cy }: DotProps) {
  if (cx == null || cy == null) return <g />;
  return <rect x={cx - 1.25} y={cy - 9} width={2.5} height={9} rx={1.25} fill={GAP} />;
}

interface TipItem {
  name?: string;
  value?: number | null;
  dataKey?: string | number;
  payload?: { t?: number; meta?: RowMeta } & Partial<Record<SeriesKey, number | null>>;
}

const fmtValue = (key: SeriesKey, v: number) => (SERIES[key].unit === "index" ? v.toFixed(1) : `${v.toFixed(1)}%`);

/** What one point is: value, counts, when or which case, source, model, layer, and why if N/A. */
function ChartTooltip({
  active,
  payload,
  series,
  layerLabel,
}: {
  active?: boolean;
  payload?: TipItem[];
  series: SeriesKey[];
  layerLabel: string;
}) {
  if (!active || !payload?.length) return null;
  const row = payload[0]?.payload;
  const meta = row?.meta;
  if (!row || !meta) return null;
  const when = row.t != null ? new Date(row.t).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "";
  const source =
    meta.kind === "daily"
      ? `Daily total · ${meta.responses ?? 0} response${meta.responses === 1 ? "" : "s"}`
      : meta.mode === "offline"
        ? `Benchmark run${meta.caseId ? ` · ${meta.caseId}` : ""}`
        : "Chat answer";
  const noScore = meta.kind === "response" && meta.status !== "scored";
  return (
    <div className="w-60 rounded-xl border border-white/10 bg-[#0d1230]/95 px-3 py-2.5 text-xs shadow-lg backdrop-blur">
      <p className="font-medium text-starlight">{source}</p>
      <p className="text-dust">
        {when}
        {meta.model && ` · ${meta.model}`}
      </p>
      <ul className="mt-2 space-y-1">
        {series.map((key) => {
          const v = row[key];
          const r = meta.ratios[key];
          return (
            <li key={key} className="flex items-center gap-1.5">
              <svg width={8} height={8} viewBox="-6 -6 12 12" aria-hidden className="shrink-0">
                <path d={markerPath(key, 4.2)} fill={SERIES[key].color} />
              </svg>
              <span className="min-w-0 flex-1 truncate text-dust">
                {SERIES[key].short}
                {SERIES[key].lowerIsBetter && <span className="text-dust/70"> · lower is better</span>}
              </span>
              <span className="font-medium text-starlight tabular-nums">{v == null ? "N/A" : fmtValue(key, v)}</span>
              {r && r.d > 0 && (
                <span className="w-12 text-right text-dust tabular-nums">
                  {r.n}/{r.d}
                </span>
              )}
            </li>
          );
        })}
      </ul>
      <p className="mt-2 border-t border-white/[0.08] pt-1.5 text-dust">
        {layerLabel}
        {noScore && meta.reason && <span className="block text-[#FFD95A]">No score: {meta.reason}</span>}
      </p>
    </div>
  );
}

/**
 * Per-response history (solid line, filled markers) and older daily totals (dashed line, hollow
 * markers). Null values are gaps: an N/A or not-evaluated response is never drawn as zero. Loaded
 * with next/dynamic so Recharts only ships when the Evaluator section renders.
 */
export default function EvaluatorChart({
  data,
  series,
  showDaily,
  layerLabel,
  onSelect,
}: {
  data: ChartData;
  series: SeriesKey[];
  showDaily: boolean;
  layerLabel: string;
  onSelect: (id: string) => void;
}) {
  return (
    <ResponsiveContainer width="100%" height={170}>
      <ComposedChart margin={{ top: 8, right: 6, bottom: 0, left: 0 }}>
        <CartesianGrid stroke="rgba(255,255,255,0.05)" vertical={false} />
        <XAxis
          dataKey="t"
          type="number"
          scale="time"
          domain={["dataMin", "dataMax"]}
          padding={{ left: 8, right: 8 }}
          tickFormatter={fmtDay}
          tick={AXIS}
          tickLine={false}
          axisLine={{ stroke: "rgba(255,255,255,0.1)" }}
          minTickGap={24}
          tickMargin={6}
        />
        <YAxis domain={[0, 100]} ticks={[0, 50, 100]} tick={AXIS} tickLine={false} axisLine={false} width={30} />
        <Tooltip cursor={{ stroke: "rgba(255,255,255,0.12)" }} content={<ChartTooltip series={series} layerLabel={layerLabel} />} />
        {showDaily &&
          series.map((key) => (
            <Line
              key={`daily-${key}`}
              data={data.daily}
              dataKey={key}
              name={`${SERIES[key].label} · daily`}
              stroke={SERIES[key].color}
              strokeOpacity={0.5}
              strokeWidth={1.5}
              strokeDasharray="4 4"
              dot={shapeDot(key, true, 3.2)}
              activeDot={false}
              isAnimationActive={false}
              connectNulls={false}
            />
          ))}
        {series.map((key) => (
          <Line
            key={key}
            data={data.responses}
            dataKey={key}
            name={SERIES[key].label}
            stroke={SERIES[key].color}
            strokeWidth={1.75}
            dot={shapeDot(key, false, 2.6)}
            activeDot={{
              r: 5,
              stroke: "#070a1a",
              strokeWidth: 2,
              style: { cursor: "pointer" },
              // Recharts passes the point's props in one argument or the other depending on version.
              onClick: (a: unknown, b: unknown) => {
                const id = [a, b].map((x) => (x as DotProps | null)?.payload?.id).find(Boolean);
                if (id) onSelect(id);
              },
            }}
            isAnimationActive={false}
            connectNulls={false}
          />
        ))}
        <Scatter data={data.gaps} dataKey="y" name="No score" shape={<GapTick />} isAnimationActive={false} />
      </ComposedChart>
    </ResponsiveContainer>
  );
}
