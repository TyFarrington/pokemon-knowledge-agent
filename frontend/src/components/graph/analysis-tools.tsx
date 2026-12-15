"use client";

import { useId, useState } from "react";

import { EntityGlyph } from "@/components/graph/entity-glyph";
import { TypeIcon } from "@/components/type-icon";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { Graph, GraphNode } from "@/lib/api";
import { STAT_KEYS, type StatKey } from "@/lib/arrangements";
import {
  DEFAULT_FILTERS,
  STAGES,
  filtersActive,
  searchNodes,
  statCeiling,
  type Filters,
  type GraphPath,
  type Rarity,
} from "@/lib/graph-analysis";
import { EDGE_META, NODE_META, TYPE_COLORS, titleCase } from "@/lib/pokemon-style";

const toggle = <T,>(list: T[], item: T) => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item]);

// --- Filters ---------------------------------------------------------------------------------

export function FiltersPanel({
  graph,
  filters,
  onChange,
  shown,
  total,
}: {
  graph: Graph;
  filters: Filters;
  onChange: (f: Filters) => void;
  shown: number;
  total: number;
}) {
  const ceiling = statCeiling(graph, filters.stat);
  const max = filters.max ?? ceiling;
  const set = (patch: Partial<Filters>) => onChange({ ...filters, ...patch });
  const statLabel = STAT_KEYS.find((s) => s.id === filters.stat)?.label ?? filters.stat;

  return (
    <div className="space-y-4 px-2 pb-2">
      <FilterGroup title="Types" hint={filters.types.length ? "Any of these" : "All types"}>
        <div className="grid grid-cols-6 gap-1">
          {Object.keys(TYPE_COLORS).map((t) => {
            const on = filters.types.includes(t);
            return (
              <button
                key={t}
                onClick={() => set({ types: toggle(filters.types, t) })}
                aria-pressed={on}
                aria-label={titleCase(t)}
                title={titleCase(t)}
                className={`grid aspect-square place-items-center rounded-lg transition ${
                  on ? "bg-white/15 ring-1 ring-white/50" : filters.types.length ? "opacity-35 hover:opacity-80" : "hover:bg-white/[0.06]"
                }`}
              >
                <TypeIcon type={t} size={26} />
              </button>
            );
          })}
        </div>
      </FilterGroup>

      <FilterGroup title="Base stat" hint={`${statLabel} ${filters.min}–${max}`}>
        <Select
          value={filters.stat}
          onValueChange={(v) => set({ stat: v as StatKey, min: 0, max: null })}
        >
          <SelectTrigger size="sm" className="mb-2 w-full" aria-label="Stat to filter by">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {STAT_KEYS.map((s) => (
              <SelectItem key={s.id} value={s.id}>
                {s.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <RangeRow
          label="At least"
          value={filters.min}
          max={ceiling}
          onChange={(v) => set({ min: Math.min(v, max) })}
        />
        <RangeRow
          label="At most"
          value={max}
          max={ceiling}
          onChange={(v) => {
            const capped = Math.max(v, filters.min);
            set({ max: capped >= ceiling ? null : capped });
          }}
        />
      </FilterGroup>

      <FilterGroup title="Rarity">
        <Segmented<Rarity>
          value={filters.rarity}
          onChange={(rarity) => set({ rarity })}
          options={[
            { id: "all", label: "All" },
            { id: "legendary", label: "Legendary" },
            { id: "regular", label: "Others" },
          ]}
        />
      </FilterGroup>

      <FilterGroup title="Evolution stage" hint={filters.stages.length ? undefined : "All stages"}>
        <div className="flex gap-1">
          {STAGES.map((s) => {
            const on = filters.stages.includes(s.id);
            return (
              <button
                key={s.id}
                onClick={() => set({ stages: toggle(filters.stages, s.id) })}
                aria-pressed={on}
                className={`flex-1 rounded-lg px-2 py-1.5 text-sm transition ${
                  on ? "bg-cyan/90 font-semibold text-void" : "bg-white/[0.04] text-dust hover:text-starlight"
                }`}
              >
                {s.label}
              </button>
            );
          })}
        </div>
      </FilterGroup>

      <div className="flex items-center justify-between px-1 text-xs text-dust">
        <span className="tabular-nums" aria-live="polite">
          Showing {shown} of {total} Pokémon
        </span>
        {filtersActive(filters) && (
          <button onClick={() => onChange(DEFAULT_FILTERS)} className="text-cyan hover:underline">
            Reset filters
          </button>
        )}
      </div>
    </div>
  );
}

function FilterGroup({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section>
      <h3 className="mb-1.5 flex items-baseline justify-between px-1 font-display text-sm font-semibold text-starlight">
        {title}
        {hint && <span className="font-sans text-xs font-normal text-dust tabular-nums">{hint}</span>}
      </h3>
      {children}
    </section>
  );
}

function RangeRow({
  label,
  value,
  max,
  onChange,
}: {
  label: string;
  value: number;
  max: number;
  onChange: (v: number) => void;
}) {
  const id = useId();
  return (
    <div className="grid grid-cols-[4.25rem_1fr_2.25rem] items-center gap-2 px-1 text-xs text-dust">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="range"
        min={0}
        max={max}
        step={5}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="accent-[var(--color-cyan)]"
      />
      <span className="text-right text-starlight tabular-nums">{value}</span>
    </div>
  );
}

function Segmented<T extends string>({
  value,
  onChange,
  options,
}: {
  value: T;
  onChange: (v: T) => void;
  options: { id: T; label: string }[];
}) {
  return (
    <div role="radiogroup" className="flex gap-0.5 rounded-lg bg-white/[0.04] p-0.5">
      {options.map((o) => (
        <button
          key={o.id}
          role="radio"
          aria-checked={o.id === value}
          onClick={() => onChange(o.id)}
          className={`flex-1 rounded-md px-2 py-1.5 text-sm transition ${
            o.id === value ? "bg-cyan/90 font-semibold text-void" : "text-dust hover:text-starlight"
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

// --- Path finder -----------------------------------------------------------------------------

export function PathPanel({
  graph,
  nodesById,
  ends,
  onEnds,
  path,
  onSelect,
}: {
  graph: Graph;
  nodesById: Map<string, GraphNode>;
  ends: { from: string | null; to: string | null };
  onEnds: (ends: { from: string | null; to: string | null }) => void;
  path: GraphPath | null;
  onSelect: (id: string) => void;
}) {
  const from = ends.from ? nodesById.get(ends.from) : undefined;
  const to = ends.to ? nodesById.get(ends.to) : undefined;

  return (
    <div className="space-y-3 px-2 pb-2">
      <p className="px-1 text-xs text-dust">
        How are two things connected? Finds the shortest chain of links using the lenses that are on.
      </p>
      <NodePicker graph={graph} label="From" value={from} onChange={(id) => onEnds({ ...ends, from: id })} />
      <div className="flex justify-center">
        <button
          onClick={() => onEnds({ from: ends.to, to: ends.from })}
          className="rounded-full px-3 py-0.5 text-xs text-dust hover:bg-white/[0.06] hover:text-starlight"
          aria-label="Swap from and to"
        >
          ⇅ Swap
        </button>
      </div>
      <NodePicker graph={graph} label="To" value={to} onChange={(id) => onEnds({ ...ends, to: id })} />

      {from && to && (
        <div className="rounded-xl bg-white/[0.03] p-2">
          {path ? (
            <>
              <p className="mb-2 px-1 text-xs text-dust">
                {path.edges.length} {path.edges.length === 1 ? "link" : "links"} apart
              </p>
              <ol className="space-y-0.5">
                {path.nodes.map((id, i) => {
                  const node = nodesById.get(id);
                  const edge = path.edges[i];
                  if (!node) return null;
                  return (
                    <li key={id}>
                      <button
                        onClick={() => onSelect(id)}
                        className="flex w-full items-center gap-2 rounded-lg px-1 py-1 text-left text-sm text-starlight hover:bg-white/[0.05]"
                      >
                        <EntityGlyph node={node} size={24} />
                        <span className="flex-1 truncate">{node.label}</span>
                        <span className="text-[11px] text-dust">{NODE_META[node.kind].label}</span>
                      </button>
                      {edge && (
                        <p className="flex items-center gap-2 py-0.5 pl-4 text-xs text-dust">
                          <span
                            aria-hidden
                            className="inline-block h-3 border-l-2"
                            style={{ borderColor: EDGE_META[edge.kind].color }}
                          />
                          {edge.source === id
                            ? `${EDGE_META[edge.kind].label} ↓`
                            : `↑ ${EDGE_META[edge.kind].label}`}
                        </p>
                      )}
                    </li>
                  );
                })}
              </ol>
            </>
          ) : (
            <p className="px-1 py-1 text-sm text-dust">
              No connection with the current lenses, arrangement and filters. Turn on more lenses
              (Battle or Biology link the most) or switch to the Network view.
            </p>
          )}
        </div>
      )}

      {(from || to) && (
        <button
          onClick={() => onEnds({ from: null, to: null })}
          className="px-1 text-xs text-cyan hover:underline"
        >
          Clear connection
        </button>
      )}
    </div>
  );
}

/** Single-entity combobox: type to search, pick from the list, clear to start over. */
function NodePicker({
  graph,
  label,
  value,
  onChange,
}: {
  graph: Graph;
  label: string;
  value: GraphNode | undefined;
  onChange: (id: string | null) => void;
}) {
  const id = useId();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const matches = searchNodes(graph.nodes, query, 6);
  const open = matches.length > 0;

  if (value) {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-void/60 px-2 py-1.5">
        <span className="w-9 text-xs text-dust">{label}</span>
        <EntityGlyph node={value} size={24} />
        <span className="flex-1 truncate text-sm text-starlight">{value.label}</span>
        <button
          onClick={() => onChange(null)}
          aria-label={`Clear ${label.toLowerCase()}`}
          className="grid size-6 place-items-center rounded-full text-xs text-dust hover:bg-white/10 hover:text-starlight"
        >
          ✕
        </button>
      </div>
    );
  }

  const choose = (n: GraphNode) => {
    onChange(n.id);
    setQuery("");
    setActive(0);
  };
  return (
    <div className="relative">
      <label htmlFor={id} className="sr-only">
        {label}
      </label>
      <input
        id={id}
        role="combobox"
        aria-expanded={open}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        aria-activedescendant={open ? `${id}-opt-${active}` : undefined}
        value={query}
        onChange={(e) => {
          setQuery(e.target.value);
          setActive(0);
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" && open) {
            e.preventDefault();
            setActive((i) => (i + 1) % matches.length);
          } else if (e.key === "ArrowUp" && open) {
            e.preventDefault();
            setActive((i) => (i - 1 + matches.length) % matches.length);
          } else if (e.key === "Enter" && matches[active]) {
            choose(matches[active]);
          } else if (e.key === "Escape") {
            setQuery("");
          }
        }}
        placeholder={`${label}: Pikachu, Fire, Surf…`}
        autoComplete="off"
        className="w-full rounded-xl border border-white/10 bg-void/60 px-3 py-2 text-sm text-starlight placeholder:text-dust focus:border-cyan/60 focus:outline-none"
      />
      {open && (
        <ul
          id={`${id}-list`}
          role="listbox"
          aria-label={`${label} matches`}
          className="glass-solid absolute inset-x-0 top-[calc(100%+0.25rem)] z-30 overflow-hidden rounded-xl py-1"
        >
          {matches.map((m, i) => (
            <li
              key={m.id}
              id={`${id}-opt-${i}`}
              role="option"
              aria-selected={i === active}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => choose(m)}
              onMouseEnter={() => setActive(i)}
              className={`flex min-h-9 cursor-pointer items-center gap-2 px-3 py-1 text-sm text-starlight ${
                i === active ? "bg-white/[0.08]" : ""
              }`}
            >
              <EntityGlyph node={m} size={22} />
              <span className="flex-1 truncate">{m.label}</span>
              <span className="text-[11px] text-dust">{NODE_META[m.kind].label}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
