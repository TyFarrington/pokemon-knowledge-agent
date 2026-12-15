"use client";

import { EntityGlyph } from "@/components/graph/entity-glyph";
import { TypeIcon } from "@/components/type-icon";
import type { GraphNode } from "@/lib/api";
import { HOLO, STAT_LABELS, titleCase } from "@/lib/pokemon-style";

export const MAX_COMPARE = 3;

// One color per slot rather than per type: two Fire Pokémon would otherwise draw the same color.
const SLOT_COLORS = [HOLO.cyan, HOLO.magenta, "#FFD95A"];
const STATS = Object.keys(STAT_LABELS);

/** Side-by-side base stats for 2–3 Pokémon: a radar chart plus the exact numbers. */
export function ComparePanel({
  nodes,
  onRemove,
  onClear,
  onSelect,
  rightInset,
}: {
  nodes: GraphNode[];
  onRemove: (id: string) => void;
  onClear: () => void;
  onSelect: (id: string) => void;
  rightInset: number;
}) {
  if (nodes.length === 0) return null;
  const best = Object.fromEntries(
    [...STATS, "total"].map((s) => [
      s,
      Math.max(...nodes.map((n) => (s === "total" ? (n.data.total ?? 0) : (n.data.stats?.[s] ?? 0)))),
    ]),
  );

  return (
    <section
      aria-label="Compare Pokémon"
      className="glass-solid absolute bottom-20 left-1/2 z-20 w-[min(34rem,calc(100%-1.5rem))] -translate-x-1/2 rounded-[20px] p-4 md:bottom-4"
      style={{ marginLeft: rightInset ? -rightInset / 2 : undefined }}
    >
      <header className="mb-3 flex items-center justify-between gap-3">
        <h2 className="font-display text-[15px] font-semibold text-starlight">
          Compare{" "}
          <span className="font-normal text-dust">
            {nodes.length < 2 ? "· shift-click another Pokémon or use Compare in its card" : ""}
          </span>
        </h2>
        <button onClick={onClear} className="text-xs text-cyan hover:underline">
          Clear
        </button>
      </header>

      <div className="flex flex-col items-center gap-4 sm:flex-row sm:items-start">
        <Radar nodes={nodes} />
        <table className="w-full text-sm tabular-nums">
          <thead>
            <tr>
              <th className="sr-only">Stat</th>
              {nodes.map((n, i) => (
                <th key={n.id} className="pb-2 text-right font-normal">
                  <span className="inline-flex flex-col items-end gap-1">
                    <span className="flex items-center gap-1">
                      <button
                        onClick={() => onSelect(n.id)}
                        className="rounded-full"
                        aria-label={`Show ${n.label}`}
                        style={{ boxShadow: `0 0 0 2px ${SLOT_COLORS[i]}` }}
                      >
                        <EntityGlyph node={n} size={30} />
                      </button>
                      <button
                        onClick={() => onRemove(n.id)}
                        aria-label={`Remove ${n.label} from comparison`}
                        className="grid size-5 place-items-center rounded-full text-xs text-dust hover:bg-white/10 hover:text-starlight"
                      >
                        ✕
                      </button>
                    </span>
                    <span className="text-xs text-starlight">{n.label}</span>
                    <span className="flex gap-0.5">
                      {(n.data.types ?? []).map((t) => (
                        <TypeIcon key={t} type={t} size={14} label={titleCase(t)} />
                      ))}
                    </span>
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...STATS, "total"].map((s) => (
              <tr key={s} className={s === "total" ? "border-t border-white/10" : ""}>
                <th scope="row" className="py-0.5 text-left font-normal text-dust">
                  {s === "total" ? "Total" : STAT_LABELS[s]}
                </th>
                {nodes.map((n) => {
                  const v = s === "total" ? (n.data.total ?? 0) : (n.data.stats?.[s] ?? 0);
                  const top = nodes.length > 1 && v === best[s];
                  return (
                    <td key={n.id} className={`py-0.5 text-right ${top ? "font-semibold text-starlight" : "text-dust"}`}>
                      {v}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Radar({ nodes }: { nodes: GraphNode[] }) {
  const size = 190;
  const c = size / 2;
  const r = c - 28; // room for the axis labels
  // Shared scale, at least 150, so small Pokémon don't look maxed out.
  const max = Math.max(150, ...nodes.flatMap((n) => STATS.map((s) => n.data.stats?.[s] ?? 0)));
  const point = (i: number, value: number) => {
    const a = -Math.PI / 2 + (i / STATS.length) * Math.PI * 2;
    return [c + Math.cos(a) * r * (value / max), c + Math.sin(a) * r * (value / max)] as const;
  };
  const polygon = (values: number[]) => values.map((v, i) => point(i, v).join(",")).join(" ");

  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden className="shrink-0">
      {[0.25, 0.5, 0.75, 1].map((f) => (
        <polygon
          key={f}
          points={polygon(STATS.map(() => max * f))}
          fill="none"
          stroke="rgba(232,236,255,0.12)"
        />
      ))}
      {STATS.map((s, i) => {
        const [x, y] = point(i, max);
        const [lx, ly] = point(i, max * 1.2);
        return (
          <g key={s}>
            <line x1={c} y1={c} x2={x} y2={y} stroke="rgba(232,236,255,0.12)" />
            <text x={lx} y={ly} fill={HOLO.dust} fontSize={10} textAnchor="middle" dominantBaseline="middle">
              {STAT_LABELS[s]}
            </text>
          </g>
        );
      })}
      {nodes.map((n, i) => (
        <polygon
          key={n.id}
          points={polygon(STATS.map((s) => n.data.stats?.[s] ?? 0))}
          fill={SLOT_COLORS[i]}
          fillOpacity={0.16}
          stroke={SLOT_COLORS[i]}
          strokeWidth={2}
          strokeLinejoin="round"
        />
      ))}
    </svg>
  );
}
