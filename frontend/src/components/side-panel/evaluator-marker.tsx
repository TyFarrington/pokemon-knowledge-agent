import { SERIES, type SeriesKey } from "@/components/side-panel/evaluator-series";

/**
 * Each metric has a shape as well as a colour, so the chart, its chips and the KPI labels can be
 * matched without relying on colour alone. Used as an inline icon and as the chart's dots.
 */
const PATHS: Record<SeriesKey, (r: number) => string> = {
  cai: (r) => `M ${-r} 0 A ${r} ${r} 0 1 0 ${r} 0 A ${r} ${r} 0 1 0 ${-r} 0`,
  exact_correctness: (r) => `M ${-r * 0.85} ${-r * 0.85} H ${r * 0.85} V ${r * 0.85} H ${-r * 0.85} Z`,
  grounding_rate: (r) => `M 0 ${-r * 1.15} L ${r * 1.15} 0 L 0 ${r * 1.15} L ${-r * 1.15} 0 Z`,
  contradiction_rate: (r) => `M 0 ${-r * 1.1} L ${r * 1.05} ${r * 0.8} L ${-r * 1.05} ${r * 0.8} Z`,
  verification_coverage: (r) => plus(r),
  // The deterministic-only variants keep their combined counterpart's shape and colour.
  exact_contradiction_rate: (r) => `M 0 ${-r * 1.1} L ${r * 1.05} ${r * 0.8} L ${-r * 1.05} ${r * 0.8} Z`,
  exact_coverage: (r) => plus(r),
};

function plus(r: number) {
  return `M ${-r * 0.35} ${-r} H ${r * 0.35} V ${-r * 0.35} H ${r} V ${r * 0.35} H ${r * 0.35} V ${r} H ${-r * 0.35} V ${r * 0.35} H ${-r} V ${-r * 0.35} H ${-r * 0.35} Z`;
}

export function markerPath(key: SeriesKey, r: number) {
  return PATHS[key](r);
}

/** Inline marker for labels and chips. `hollow` matches the chart's daily-total dots. */
export function Marker({ series, hollow = false, size = 10 }: { series: SeriesKey; hollow?: boolean; size?: number }) {
  const color = SERIES[series].color;
  return (
    <svg width={size} height={size} viewBox="-6 -6 12 12" aria-hidden className="shrink-0">
      <path
        d={markerPath(series, 4.2)}
        fill={hollow ? "none" : color}
        stroke={color}
        strokeWidth={hollow ? 1.5 : 0}
      />
    </svg>
  );
}
