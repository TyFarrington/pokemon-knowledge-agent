"use client";

import dynamic from "next/dynamic";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { FiltersPanel, PathPanel } from "@/components/graph/analysis-tools";
import { ComparePanel, MAX_COMPARE } from "@/components/graph/compare-panel";
import { DetailsPanel } from "@/components/graph/details-panel";
import { EntityGlyph } from "@/components/graph/entity-glyph";
import { fetchGraph, type EdgeKind, type Graph, type GraphNode } from "@/lib/api";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useSidePanel } from "@/components/side-panel/side-panel";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { ARRANGEMENTS, STAT_KEYS, showsKind, type Arrangement, type StatKey } from "@/lib/arrangements";
import {
  DEFAULT_FILTERS,
  evolutionStages,
  filteredPokemon,
  findPath,
  searchNodes,
  type Filters,
} from "@/lib/graph-analysis";
import { EDGE_ENDPOINTS, EDGE_META, LENSES, NODE_META } from "@/lib/pokemon-style";

// Cytoscape touches `window`, so it must never render on the server.
const CytoscapeCanvas = dynamic(() => import("@/components/graph/cytoscape-canvas"), {
  ssr: false,
  loading: () => <StatusNote>Charting the Pokédex…</StatusNote>,
});

export function GraphExplorer() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const urlFocus = searchParams.get("focus");
  // A click selects at once; the URL (deep links from chat, reloads) follows. router.replace is a
  // low-priority navigation that can wait while the canvas is busy, so the graph must not wait
  // for it. `from` is the URL's focus when the choice was made: once the URL moves on (caught up,
  // or back/forward), the URL is the truth again.
  const [chosen, setChosen] = useState<{ id: string | null; from: string | null } | null>(null);
  const focusId = chosen && chosen.from === urlFocus ? chosen.id : urlFocus;
  if (chosen && chosen.from !== urlFocus) setChosen(null);
  // The committed URL, for `from`: a second click can come before select() is re-created with the
  // new URL, and a stale `from` would drop that click's choice and show the previous node again.
  const committedFocus = useRef(urlFocus);
  useLayoutEffect(() => {
    committedFocus.current = urlFocus;
  }, [urlFocus]);

  const [graph, setGraph] = useState<Graph | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeLenses, setActiveLenses] = useState<Set<string>>(() => new Set(["identity"]));
  const [mutedEdges, setMutedEdges] = useState<Set<EdgeKind>>(() => new Set());
  const [expandedLens, setExpandedLens] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [activeMatch, setActiveMatch] = useState(0);
  // Phones only: the search/lenses panel starts collapsed. On desktop it is always shown (md:flex).
  const [panelOpen, setPanelOpen] = useState(false);
  const [arrangement, setArrangement] = useState<Arrangement>("network");
  const [statAxes, setStatAxes] = useState<{ x: StatKey; y: StatKey }>({ x: "attack", y: "speed" });
  const [territories, setTerritories] = useState(true);
  const [tab, setTab] = useState<PanelTab>("lenses");
  const [filters, setFilters] = useState<Filters>(DEFAULT_FILTERS);
  const [pathEnds, setPathEnds] = useState<{ from: string | null; to: string | null }>({ from: null, to: null });
  const [compareIds, setCompareIds] = useState<string[]>([]);
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    // Download the canvas code (Cytoscape + fcose) while the data is on its way, not after.
    void import("@/components/graph/cytoscape-canvas");
    performance.mark("graph:fetch"); // timing marks: see reportGraphTimings in cytoscape-canvas
    fetchGraph(controller.signal)
      .then((g) => {
        performance.mark("graph:fetched");
        setGraph(g);
      })
      .catch((e: Error) => {
        if (e.name !== "AbortError") setError(e.message);
      });
    return () => controller.abort();
  }, []);

  const visibleEdgeKinds = useMemo(() => {
    const kinds = new Set<EdgeKind>();
    for (const lens of LENSES) {
      if (!activeLenses.has(lens.id)) continue;
      for (const kind of lens.edges) if (!mutedEdges.has(kind)) kinds.add(kind);
    }
    return kinds;
  }, [activeLenses, mutedEdges]);

  const nodesById = useMemo(() => new Map(graph?.nodes.map((n) => [n.id, n])), [graph]);
  const selected = focusId ? nodesById.get(focusId) : undefined;
  // The details card and the Models & evals panel replace each other: with both open the graph
  // would be squeezed to a sliver. The selection stays highlighted (and in the URL) meanwhile.
  const { open: settingsOpen } = useSidePanel();
  const detailsShown = Boolean(selected) && !settingsOpen;
  const rightInset = detailsShown ? 416 : 0;

  const stages = useMemo(() => (graph ? evolutionStages(graph) : new Map<string, number>()), [graph]);
  const filtered = useMemo(() => (graph ? filteredPokemon(graph, filters, stages) : null), [graph, filters, stages]);
  const pokemonCount = useMemo(() => graph?.nodes.filter((n) => n.kind === "pokemon").length ?? 0, [graph]);

  // Path finder: only through what the current view can draw (lenses, arrangement, filters).
  const path = useMemo(() => {
    if (!graph || !pathEnds.from || !pathEnds.to) return null;
    const allowed = (id: string) => {
      const n = nodesById.get(id);
      if (!n || !showsKind(arrangement, n.kind)) return false;
      return n.kind !== "pokemon" || !filtered || filtered.has(id);
    };
    return findPath(graph, pathEnds.from, pathEnds.to, visibleEdgeKinds, allowed);
  }, [graph, nodesById, pathEnds, visibleEdgeKinds, arrangement, filtered]);

  const toggleCompare = useCallback(
    (id: string) =>
      setCompareIds((ids) =>
        ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id].slice(-MAX_COMPARE),
      ),
    [],
  );

  // Selected entity lives in the URL so chat can deep-link into the graph (and reloads keep it).
  const select = useCallback(
    (id: string | null) => {
      const node = id ? nodesById.get(id) : undefined;
      // Jumping to something the current lenses hide (a move, an egg group…) turns on a lens
      // that shows it, instead of focusing an invisible node.
      if (node && node.kind !== "pokemon") {
        const shown = [...visibleEdgeKinds].some((k) => EDGE_ENDPOINTS[k].includes(node.kind));
        if (!shown) {
          const lens = LENSES.find((l) => l.edges.some((k) => EDGE_ENDPOINTS[k].includes(node.kind)));
          if (lens) {
            setActiveLenses((s) => new Set(s).add(lens.id));
            setMutedEdges((m) => new Set([...m].filter((k) => !lens.edges.includes(k))));
          }
        }
      }
      setChosen({ id, from: committedFocus.current });
      const params = new URLSearchParams(searchParams.toString());
      if (id) params.set("focus", id);
      else params.delete("focus");
      const qs = params.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [nodesById, pathname, router, searchParams, visibleEdgeKinds],
  );

  const matches = useMemo(() => (graph ? searchNodes(graph.nodes, query) : []), [graph, query]);

  // Keyboard: "/" jumps to search from anywhere, Escape closes the details card.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = e.target instanceof HTMLElement && e.target.closest("input, textarea");
      if (e.key === "/" && !typing) {
        e.preventDefault();
        setPanelOpen(true);
        searchRef.current?.focus();
      } else if (e.key === "Escape" && !typing && focusId) {
        select(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [focusId, select]);

  const chooseMatch = (node: GraphNode) => {
    select(node.id);
    setQuery("");
    setPanelOpen(false); // phones: show the result, not the panel
    setActiveMatch(0);
  };

  const toggleLens = (id: string) =>
    setActiveLenses((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const toggleEdge = (kind: EdgeKind) =>
    setMutedEdges((s) => {
      const next = new Set(s);
      if (next.has(kind)) next.delete(kind);
      else next.add(kind);
      return next;
    });

  if (error) {
    return (
      <StatusNote>
        <span className="block font-display text-lg text-starlight">The knowledge graph didn&apos;t load</span>
        <span className="mt-2 block text-dust">
          Start the backend with <code className="text-cyan">uv run uvicorn app.main:app</code> in{" "}
          <code className="text-cyan">backend/</code>, then reload. ({error})
        </span>
      </StatusNote>
    );
  }
  if (!graph) return <StatusNote>Charting the Pokédex…</StatusNote>;

  const shownEdges = graph.edges.filter((e) => visibleEdgeKinds.has(e.kind)).length;
  const listOpen = matches.length > 0;

  return (
    <main className="lens-scale starfield relative min-h-0 flex-1 overflow-hidden">
      <p className="sr-only" aria-live="polite">
        {selected ? `Showing ${selected.label}, ${NODE_META[selected.kind].label}` : ""}
      </p>

      <CytoscapeCanvas
        graph={graph}
        visibleEdgeKinds={visibleEdgeKinds}
        focusId={selected ? focusId : null}
        onSelect={select}
        insetLeft={336}
        sheetOpen={detailsShown}
        insetRight={rightInset}
        arrangement={arrangement}
        statAxes={statAxes}
        filtered={filtered}
        typeFilter={filters.types}
        path={path}
        compareIds={compareIds}
        onCompareToggle={toggleCompare}
        territories={territories}
      />

      <ArrangeBar
        arrangement={arrangement}
        onArrangement={setArrangement}
        statAxes={statAxes}
        onStatAxes={setStatAxes}
        territories={territories}
        onTerritories={setTerritories}
        leftInset={336}
        mobileHidden={panelOpen}
        rightInset={rightInset}
      />

      {compareIds.length > 0 ? (
        <ComparePanel
          nodes={compareIds.map((id) => nodesById.get(id)).filter((n): n is GraphNode => Boolean(n))}
          onRemove={toggleCompare}
          onClear={() => setCompareIds([])}
          onSelect={select}
          rightInset={rightInset}
        />
      ) : (
        <Legend kinds={visibleEdgeKinds} rightInset={rightInset} />
      )}

      <button
        onClick={() => setPanelOpen((o) => !o)}
        className="glass absolute top-3 left-3 z-20 rounded-full px-4 py-2 text-sm text-starlight md:hidden"
        aria-expanded={panelOpen}
        aria-controls="lens-panel"
      >
        {panelOpen ? "Hide controls" : "Search and lenses"}
      </button>

      <aside
        id="lens-panel"
        aria-label="Search and lenses"
        className={`glass absolute top-14 left-3 z-10 flex max-h-[calc(100%-4.5rem)] w-[min(20rem,calc(100%-1.5rem))] flex-col overflow-hidden rounded-[20px] md:top-4 md:left-4 md:flex md:max-h-[calc(100%-11rem)] ${
          panelOpen ? "flex" : "hidden"
        }`}
      >
        <div className="relative p-4 pb-3">
          <label htmlFor="graph-search" className="sr-only">
            Find a Pokémon, type, move or trait
          </label>
          <input
            id="graph-search"
            ref={searchRef}
            role="combobox"
            aria-expanded={listOpen}
            aria-controls="graph-search-results"
            aria-autocomplete="list"
            aria-activedescendant={listOpen ? `search-option-${activeMatch}` : undefined}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActiveMatch(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown" && listOpen) {
                e.preventDefault();
                setActiveMatch((i) => (i + 1) % matches.length);
              } else if (e.key === "ArrowUp" && listOpen) {
                e.preventDefault();
                setActiveMatch((i) => (i - 1 + matches.length) % matches.length);
              } else if (e.key === "Enter" && matches[activeMatch]) {
                chooseMatch(matches[activeMatch]);
              } else if (e.key === "Escape") {
                setQuery("");
              }
            }}
            placeholder="Find Gengar, Surf, cave…  ( / )"
            autoComplete="off"
            className="w-full rounded-xl border border-white/10 bg-void/60 px-4 py-2.5 text-[15px] text-starlight placeholder:text-dust focus:border-cyan/60 focus:outline-none"
          />
          {listOpen && (
            <ul
              id="graph-search-results"
              role="listbox"
              aria-label="Matching entities"
              className="glass-solid absolute inset-x-4 top-[calc(100%-0.25rem)] z-30 overflow-hidden rounded-xl py-1"
            >
              {matches.map((m, i) => (
                <li
                  key={m.id}
                  id={`search-option-${i}`}
                  role="option"
                  aria-selected={i === activeMatch}
                  onMouseDown={(e) => e.preventDefault()} // keep focus in the input
                  onClick={() => chooseMatch(m)}
                  onMouseEnter={() => setActiveMatch(i)}
                  className={`flex min-h-10 cursor-pointer items-center gap-3 px-3 py-1.5 text-starlight ${
                    i === activeMatch ? "bg-white/[0.08]" : ""
                  }`}
                >
                  <EntityGlyph node={m} />
                  <span className="flex-1 truncate">{m.label}</span>
                  <span className="text-xs text-dust">{NODE_META[m.kind].label}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div role="tablist" aria-label="Graph tools" className="mx-4 mb-2 flex gap-0.5 rounded-xl bg-white/[0.04] p-0.5">
          {PANEL_TABS.map((t) => (
            <button
              key={t.id}
              role="tab"
              id={`tab-${t.id}`}
              aria-selected={tab === t.id}
              aria-controls="graph-tool-panel"
              onClick={() => {
                setTab(t.id);
                // Start a connection from whatever is selected.
                if (t.id === "connect" && focusId && !pathEnds.from) setPathEnds({ from: focusId, to: pathEnds.to });
              }}
              className={`relative flex-1 rounded-lg px-2 py-1.5 text-sm transition ${
                tab === t.id ? "bg-white/[0.1] font-semibold text-starlight" : "text-dust hover:text-starlight"
              }`}
            >
              {t.label}
              {((t.id === "filters" && filtered) || (t.id === "connect" && path)) && (
                <span className="absolute top-1.5 right-2 size-1.5 rounded-full bg-cyan">
                  <span className="sr-only">(active)</span>
                </span>
              )}
            </button>
          ))}
        </div>

        <div
          id="graph-tool-panel"
          role="tabpanel"
          aria-labelledby={`tab-${tab}`}
          className="min-h-0 flex-1 overflow-y-auto px-2 pb-2"
        >
          {tab === "filters" && (
            <FiltersPanel
              graph={graph}
              filters={filters}
              onChange={setFilters}
              shown={filtered ? filtered.size : pokemonCount}
              total={pokemonCount}
            />
          )}
          {tab === "connect" && (
            <PathPanel
              graph={graph}
              nodesById={nodesById}
              ends={pathEnds}
              onEnds={setPathEnds}
              path={path}
              onSelect={select}
            />
          )}
          {tab === "lenses" && (
          <ul className="space-y-0.5">
            {LENSES.map((lens) => {
              const on = activeLenses.has(lens.id);
              const expanded = expandedLens === lens.id;
              return (
                <li key={lens.id}>
                  <div className="flex items-stretch rounded-xl hover:bg-white/[0.04]">
                    <button
                      onClick={() => toggleLens(lens.id)}
                      aria-pressed={on}
                      className="flex flex-1 items-center gap-3 rounded-xl px-2 py-2 text-left"
                    >
                      <LensSwatch colors={lens.edges.map((k) => EDGE_META[k].color)} on={on} />
                      <span className="flex-1">
                        <span className={`block text-[15px] ${on ? "text-starlight" : "text-dust"}`}>
                          {lens.label}
                        </span>
                        <span className="block text-xs text-dust">{lens.hint}</span>
                      </span>
                      <Switch on={on} />
                    </button>
                    <button
                      onClick={() => setExpandedLens(expanded ? null : lens.id)}
                      aria-expanded={expanded}
                      aria-label={`${expanded ? "Hide" : "Show"} ${lens.label} relationships`}
                      className="px-3 text-dust hover:text-starlight"
                    >
                      <span
                        aria-hidden
                        className={`inline-block transition-transform ${expanded ? "rotate-90" : ""}`}
                      >
                        ›
                      </span>
                    </button>
                  </div>
                  {expanded && (
                    <ul className="mb-1 ml-9 space-y-0.5">
                      {lens.edges.map((kind) => {
                        const edgeOn = on && !mutedEdges.has(kind);
                        return (
                          <li key={kind}>
                            <label className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1 text-sm text-dust hover:text-starlight">
                              <input
                                type="checkbox"
                                checked={edgeOn}
                                disabled={!on}
                                onChange={() => toggleEdge(kind)}
                                className="accent-[var(--color-cyan)]"
                              />
                              <EdgeSample kind={kind} />
                              {EDGE_META[kind].label}
                            </label>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </li>
              );
            })}
          </ul>
          )}
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-white/[0.06] px-4 py-3 text-xs text-dust">
          <span className="tabular-nums">
            {graph.nodes.length} entities, {shownEdges.toLocaleString()} links shown
          </span>
          {focusId && (
            <button onClick={() => select(null)} className="text-cyan hover:underline">
              Show everything
            </button>
          )}
        </div>
      </aside>

      {selected && detailsShown && (
        <DetailsPanel
          graph={graph}
          nodesById={nodesById}
          node={selected}
          onSelect={select}
          onClose={() => select(null)}
          compared={compareIds.includes(selected.id)}
          onCompareToggle={toggleCompare}
          mobileHidden={panelOpen}
        />
      )}
    </main>
  );
}

type PanelTab = "lenses" | "filters" | "connect";
const PANEL_TABS: { id: PanelTab; label: string }[] = [
  { id: "lenses", label: "Lenses" },
  { id: "filters", label: "Filters" },
  { id: "connect", label: "Connect" },
];

function Switch({ on }: { on: boolean }) {
  return (
    <span
      aria-hidden
      className={`relative h-[18px] w-8 shrink-0 rounded-full transition-colors ${
        on ? "bg-cyan/80" : "bg-white/10"
      }`}
    >
      <span
        className={`absolute top-[3px] h-3 w-3 rounded-full bg-starlight transition-[left] ${
          on ? "left-[17px]" : "left-[3px]"
        }`}
      />
    </span>
  );
}

/** "Arrange by" control, plus the stat pickers when the stat map is active. */
function ArrangeBar({
  arrangement,
  onArrangement,
  statAxes,
  onStatAxes,
  territories,
  onTerritories,
  leftInset,
  rightInset,
  mobileHidden,
}: {
  arrangement: Arrangement;
  onArrangement: (a: Arrangement) => void;
  statAxes: { x: StatKey; y: StatKey };
  onStatAxes: (axes: { x: StatKey; y: StatKey }) => void;
  territories: boolean;
  onTerritories: (on: boolean) => void;
  leftInset: number;
  rightInset: number;
  /** Phones: the open search panel takes this spot. */
  mobileHidden: boolean;
}) {
  return (
    <div
      // Bounded on both sides (desktop) so a narrow graph area wraps the buttons instead of
      // sliding them under the search panel.
      className={`pointer-events-none absolute top-14 right-3 z-10 ${mobileHidden ? "max-md:hidden" : ""} flex flex-col items-end gap-2 md:top-4 md:left-[var(--arrange-left)] [&>*]:pointer-events-auto`}
      style={
        {
          right: rightInset ? rightInset + 16 : undefined,
          "--arrange-left": `calc(${leftInset}px * var(--lens-zoom, 1) + 16px)`,
        } as React.CSSProperties
      }
    >
      <div role="radiogroup" aria-label="Arrange by" className="glass flex flex-wrap justify-end gap-0.5 rounded-xl p-1">
        {ARRANGEMENTS.map((a) => {
          const active = a.id === arrangement;
          return (
            <Tooltip key={a.id}>
              <TooltipTrigger asChild>
                <button
                  role="radio"
                  aria-checked={active}
                  onClick={() => onArrangement(a.id)}
                  className={`rounded-lg px-3 py-1.5 text-sm whitespace-nowrap transition ${
                    active ? "bg-cyan/90 font-semibold text-void" : "text-dust hover:bg-white/[0.06] hover:text-starlight"
                  }`}
                >
                  {a.label}
                </button>
              </TooltipTrigger>
              <TooltipContent>{a.hint}</TooltipContent>
            </Tooltip>
          );
        })}
      </div>
      {arrangement === "network" && (
        <button
          onClick={() => onTerritories(!territories)}
          aria-pressed={territories}
          className="glass flex items-center gap-2.5 rounded-xl px-3 py-1.5 text-sm text-dust hover:text-starlight"
        >
          Type territories
          <Switch on={territories} />
        </button>
      )}
      {arrangement === "wheel" && (
        <p className="glass max-w-[19rem] rounded-xl px-3 py-2 text-xs leading-relaxed text-dust">
          <span className="text-starlight">Single-type</span> Pokémon circle their type&apos;s symbol.{" "}
          <span className="text-starlight">Dual-type</span> Pokémon sit between their two types, linked
          equally to both. Types that share many Pokémon are placed side by side.
        </p>
      )}
      {arrangement === "stats" && (
        <div className="glass flex items-center gap-2 rounded-xl p-1.5 pl-3 text-sm text-dust">
          <span>X</span>
          <AxisSelect value={statAxes.x} onChange={(x) => onStatAxes({ ...statAxes, x })} label="Horizontal axis" />
          <span className="pl-1">Y</span>
          <AxisSelect value={statAxes.y} onChange={(y) => onStatAxes({ ...statAxes, y })} label="Vertical axis" />
        </div>
      )}
    </div>
  );
}

function AxisSelect({ value, onChange, label }: { value: StatKey; onChange: (v: StatKey) => void; label: string }) {
  return (
    <Select value={value} onValueChange={(v) => onChange(v as StatKey)}>
      <SelectTrigger size="sm" className="w-[7.5rem]" aria-label={label}>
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
  );
}

/** What each visible line means, so color is never the only key (WCAG 1.4.1). */
function Legend({ kinds, rightInset }: { kinds: Set<EdgeKind>; rightInset: number }) {
  if (kinds.size === 0) return null;
  return (
    <div
      className="glass pointer-events-none absolute bottom-4 left-3 z-10 hidden w-fit flex-wrap gap-x-4 gap-y-1.5 rounded-[14px] px-3.5 py-2.5 text-xs text-dust md:left-[13.75rem] md:flex"
      // Stay clear of the minimap on the left and the details card on the right.
      style={{ maxWidth: `calc(100% - 13.75rem - ${rightInset + 16}px)` }}
      aria-label="Line legend"
    >
      <span className="inline-flex items-center gap-1.5 text-starlight/90">
        <span
          aria-hidden
          className="inline-block size-3 rounded-full"
          style={{ background: "conic-gradient(#EE8130 0 50%, #A98FF3 50% 100%)" }}
        />
        Ring = type(s)
      </span>
      <span className="inline-flex items-center gap-1.5 text-starlight/90">
        <span aria-hidden className="inline-flex items-end gap-0.5">
          <span className="inline-block size-1.5 rounded-full bg-dust" />
          <span className="inline-block size-2.5 rounded-full bg-dust" />
        </span>
        Size = base stat total
      </span>
      {[...kinds].map((kind) => (
        <span key={kind} className="inline-flex items-center gap-1.5">
          <EdgeSample kind={kind} />
          {EDGE_META[kind].label}
        </span>
      ))}
    </div>
  );
}

function LensSwatch({ colors, on }: { colors: string[]; on: boolean }) {
  const unique = [...new Set(colors)].slice(0, 4);
  return (
    <span
      aria-hidden
      className={`grid h-7 w-7 shrink-0 grid-cols-2 gap-0.5 rounded-lg p-1 transition ${
        on ? "bg-white/10 shadow-[0_0_14px_-2px_var(--color-cyan)]" : "bg-white/[0.03] opacity-50"
      }`}
    >
      {unique.map((c) => (
        <span key={c} className="rounded-full" style={{ backgroundColor: c }} />
      ))}
    </span>
  );
}

function EdgeSample({ kind }: { kind: EdgeKind }) {
  const meta = EDGE_META[kind];
  return (
    <span
      aria-hidden
      className="inline-block w-5 border-t-2"
      style={{ borderColor: meta.color, borderStyle: meta.style ?? "solid" }}
    />
  );
}

function StatusNote({ children }: { children: React.ReactNode }) {
  return (
    <div className="starfield flex flex-1 items-center justify-center p-8 text-center text-sm text-dust">
      <p className="max-w-md">{children}</p>
    </div>
  );
}
