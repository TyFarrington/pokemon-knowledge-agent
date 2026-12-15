"use client";

import { ArrowDownWideNarrow, ArrowUpNarrowWide, Search } from "lucide-react";
import { useEffect, useEffectEvent, useId, useMemo, useRef, useState } from "react";

import { Portrait } from "@/components/pokedex/pokemon-card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { TypeIcon } from "@/components/type-icon";
import type { PokemonListItem, StatBlock } from "@/lib/api";
import { dexNumber, editDistance, nameSlug } from "@/lib/pokemon-format";
import { STAT_LABELS, TYPE_COLORS, titleCase, typeColor } from "@/lib/pokemon-style";

type SortKey = "id" | "name" | keyof StatBlock;
const SORTS: { id: SortKey; label: string }[] = [
  { id: "id", label: "Number" },
  { id: "name", label: "Name" },
  { id: "total", label: "Base stat total" },
  ...Object.entries(STAT_LABELS).map(([id, label]) => ({ id: id as SortKey, label })),
];
const ALL = "all";

/**
 * Searchable, filterable, sortable Pokédex list. Search matches name or number; a misspelling with
 * no match falls back to the closest names ("pichachu" -> Pikachu). ↑/↓ moves the selection.
 */
export function PokedexList({
  pokemon,
  selectedId,
  onSelect,
}: {
  pokemon: PokemonListItem[];
  selectedId: number | null;
  onSelect: (id: number) => void;
}) {
  const searchId = useId();
  const listRef = useRef<HTMLUListElement>(null);
  const [query, setQuery] = useState("");
  const [type, setType] = useState(ALL);
  const [generation, setGeneration] = useState(ALL);
  const [sort, setSort] = useState<SortKey>("id");
  const [descending, setDescending] = useState(false);

  const { rows, suggested } = useMemo(() => {
    const q = query.trim().toLowerCase().replace(/^#/, "");
    const filtered = pokemon.filter(
      (p) =>
        (type === ALL || p.types.includes(type)) &&
        (generation === ALL ||
          (generation === "gen1" && p.id <= 151) ||
          (generation === "later" && p.id > 151) ||
          (generation === "legendary" && (p.is_legendary || p.is_mythical))),
    );
    let matched = q
      ? filtered.filter((p) => (/^\d+$/.test(q) ? String(p.id).startsWith(String(Number(q))) : p.name.includes(nameSlug(q))))
      : filtered;
    let suggested = false;
    if (q && matched.length === 0 && !/^\d+$/.test(q)) {
      const slug = nameSlug(q);
      matched = filtered
        .map((p) => ({ p, d: editDistance(slug, p.name) }))
        .filter(({ d }) => d <= Math.max(2, Math.floor(slug.length / 3)))
        .sort((a, b) => a.d - b.d)
        .slice(0, 5)
        .map(({ p }) => p);
      suggested = matched.length > 0;
    }
    const value = (p: PokemonListItem) => (sort === "id" ? p.id : sort === "name" ? p.name : p.stats[sort]);
    const sorted = suggested
      ? matched
      : [...matched].sort((a, b) => {
          const [va, vb] = [value(a), value(b)];
          const order = va < vb ? -1 : va > vb ? 1 : a.id - b.id;
          return descending ? -order : order;
        });
    return { rows: sorted, suggested };
  }, [pokemon, query, type, generation, sort, descending]);

  // Keep the selected row in view (also after keyboard moves).
  useEffect(() => {
    listRef.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
  }, [selectedId, rows]);

  const move = (delta: number) => {
    if (rows.length === 0) return;
    const at = rows.findIndex((p) => p.id === selectedId);
    const next = rows[Math.min(rows.length - 1, Math.max(0, (at === -1 ? -1 : at) + delta))];
    onSelect(next.id);
  };
  const onArrow = useEffectEvent((delta: number) => move(delta));

  // ↑/↓ move through the list from anywhere on the page, not only while the list has focus (after
  // clicking the 3D model or the card, say). Captured first, so the model doesn't also turn.
  // Text fields and open menus keep their own arrow keys; the search box moves the list itself.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.key !== "ArrowDown" && e.key !== "ArrowUp") || e.altKey || e.ctrlKey || e.metaKey) return;
      const target = e.target instanceof Element ? e.target : null;
      if (target?.closest('input, textarea, select, [contenteditable], [role="combobox"], [role="menu"], [role="listbox"]:not([data-pokedex-list])')) return;
      e.preventDefault();
      e.stopPropagation();
      onArrow(e.key === "ArrowDown" ? 1 : -1);
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, []);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="space-y-2 p-3">
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-dust" aria-hidden />
          <label htmlFor={searchId} className="sr-only">
            Search the Pokédex by name or number
          </label>
          <input
            id={searchId}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                move(e.key === "ArrowDown" ? 1 : -1);
              } else if (e.key === "Enter" && rows[0]) onSelect(rows[0].id);
            }}
            placeholder="Name or number"
            spellCheck={false}
            className="h-10 w-full rounded-xl border border-white/10 bg-white/[0.04] pr-3 pl-9 text-[15px] text-starlight placeholder:text-dust focus:border-cyan/60 focus:outline-none"
          />
        </div>
        <div className="grid grid-cols-2 gap-2">
          <Select value={type} onValueChange={setType}>
            <SelectTrigger size="sm" className="w-full" aria-label="Filter by type">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All types</SelectItem>
              {Object.keys(TYPE_COLORS).map((t) => (
                <SelectItem key={t} value={t}>
                  <TypeIcon type={t} size={16} />
                  {titleCase(t)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={generation} onValueChange={setGeneration}>
            <SelectTrigger size="sm" className="w-full" aria-label="Filter by group">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>Everyone</SelectItem>
              <SelectItem value="gen1">Gen 1 (#1–151)</SelectItem>
              <SelectItem value="later">Later family members</SelectItem>
              <SelectItem value="legendary">Legendary &amp; mythical</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="flex items-center gap-2">
          <Select value={sort} onValueChange={(v) => setSort(v as SortKey)}>
            <SelectTrigger size="sm" className="min-w-0 flex-1" aria-label="Sort by">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {SORTS.map((s) => (
                <SelectItem key={s.id} value={s.id}>
                  Sort: {s.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <button
            onClick={() => setDescending((d) => !d)}
            aria-label={descending ? "Sorted high to low; switch to low to high" : "Sorted low to high; switch to high to low"}
            className="grid h-8 w-8 place-items-center rounded-lg text-dust hover:bg-white/[0.06] hover:text-starlight"
          >
            {descending ? <ArrowDownWideNarrow className="size-4" /> : <ArrowUpNarrowWide className="size-4" />}
          </button>
        </div>
        <p className="text-xs text-dust" role="status">
          {suggested ? "No exact match. Closest names:" : `${rows.length} of ${pokemon.length} Pokémon`}
        </p>
      </div>
      <ul
        ref={listRef}
        role="listbox"
        aria-label="Pokémon"
        data-pokedex-list
        tabIndex={0}
        className="min-h-0 flex-1 scroll-py-14 space-y-0.5 overflow-y-auto px-2 pb-3 focus:outline-none"
      >
        {rows.map((p) => {
          const active = p.id === selectedId;
          return (
            <li key={p.id} role="option" aria-selected={active}>
              <button
                tabIndex={-1}
                onClick={() => onSelect(p.id)}
                className={`flex w-full items-center gap-3 rounded-xl px-2 py-1.5 text-left transition ${
                  active ? "bg-white/[0.09] ring-1 ring-cyan/40" : "hover:bg-white/[0.05]"
                }`}
              >
                <span className="w-10 shrink-0 text-xs text-dust tabular-nums">{dexNumber(p.id)}</span>
                <Portrait item={p} size={40} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[15px] text-starlight">{titleCase(p.name)}</span>
                  <span className="flex gap-1">
                    {p.types.map((t) => (
                      <span key={t} className="inline-flex items-center gap-1 text-[11px]" style={{ color: typeColor(t) }}>
                        <TypeIcon type={t} size={12} />
                        {titleCase(t)}
                      </span>
                    ))}
                  </span>
                </span>
                {sort !== "id" && sort !== "name" && (
                  <span className="text-sm text-dust tabular-nums">{p.stats[sort]}</span>
                )}
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
