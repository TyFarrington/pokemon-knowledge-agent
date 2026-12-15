"use client";

import { useMemo, useState } from "react";

import type { EvolutionFamily, PokemonDetail, PokemonListItem } from "@/lib/api";
import { evolutionMethod, formatMultiplier, moveLabel, similarNote } from "@/lib/pokemon-format";
import { TypeIcon } from "@/components/type-icon";
import { SPECIES_COLORS, STAT_LABELS, readableTextOn, titleCase, typeColor } from "@/lib/pokemon-style";

type Select = (name: string) => void;

/** The Pokédex model card: everything get_pokemon knows, laid out to read top to bottom. */
export function PokemonCard({
  detail,
  family,
  byName,
  onSelect,
}: {
  detail: PokemonDetail;
  family: EvolutionFamily | null;
  byName: Map<string, PokemonListItem>;
  onSelect: Select;
}) {
  return (
    <div className="space-y-6 px-5 pt-1 pb-6">
      {detail.flavor_text && (
        <p className="text-[15px] leading-relaxed text-starlight/85">{detail.flavor_text}</p>
      )}

      <Section title="Base stats">
        <ul className="space-y-1.5">
          {Object.entries(STAT_LABELS).map(([key, label]) => {
            const value = detail.stats[key as keyof typeof detail.stats];
            return (
              <li key={key} className="grid grid-cols-[4.5rem_2rem_1fr] items-center gap-2 text-sm">
                <span className="text-dust">{label}</span>
                <span className="text-right text-starlight tabular-nums">{value}</span>
                <span className="h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
                  <span
                    className="stat-bar block h-full rounded-full"
                    style={{ width: `${Math.min(100, (value / 160) * 100)}%` }}
                  />
                </span>
              </li>
            );
          })}
          <li className="grid grid-cols-[4.5rem_2rem_1fr] gap-2 pt-1 text-sm">
            <span className="text-dust">Total</span>
            <span className="text-right font-semibold text-cyan tabular-nums">{detail.stats.total}</span>
          </li>
        </ul>
      </Section>

      <Section title="Damage it takes">
        <DamageTaken detail={detail} />
      </Section>

      {family && family.pokemon.length > 1 && (
        <Section title="Evolution family">
          <EvolutionFamilyView family={family} current={detail.name} byName={byName} onSelect={onSelect} />
        </Section>
      )}

      <Section title="Abilities">
        <ul className="space-y-3">
          {detail.abilities.map((a) => (
            <li key={a.name}>
              <p className="font-display text-[15px] font-semibold text-starlight">
                {titleCase(a.name)}
                {a.is_hidden && <span className="ml-2 font-sans text-xs font-normal text-dust">Hidden ability</span>}
              </p>
              {(a.effect ?? a.short_effect) && (
                <p className="text-sm leading-relaxed text-dust">{a.effect ?? a.short_effect}</p>
              )}
            </li>
          ))}
        </ul>
      </Section>

      {detail.archetypes.length > 0 && (
        <Section title="Battle role">
          <div className="flex flex-wrap gap-1.5">
            {detail.archetypes.map((a) => (
              <span key={a} className="rounded-full border border-cyan/40 px-3 py-1 text-sm text-starlight">
                {titleCase(a)}
              </span>
            ))}
          </div>
        </Section>
      )}

      {detail.counters.length > 0 && (
        <Section title="Countered by" note="Rough level-50 estimates">
          <ul className="space-y-1">
            {detail.counters.map((c) => (
              <PokemonRow
                key={c.name}
                item={byName.get(c.name)}
                name={c.name}
                onSelect={onSelect}
                note={`${moveLabel(c.best_move, c.best_move_type)} ${formatMultiplier(c.offense)} · takes ${moveLabel(c.threat_move, c.threat_move_type)} ${formatMultiplier(c.defense)}`}
              />
            ))}
          </ul>
        </Section>
      )}

      {detail.similar.length > 0 && (
        <Section title="Similar stat spread">
          <ul className="space-y-1">
            {detail.similar.map((s) => (
              <PokemonRow
                key={s.name}
                item={byName.get(s.name)}
                name={s.name}
                onSelect={onSelect}
                note={similarNote(s.shape, s.power)}
              />
            ))}
          </ul>
        </Section>
      )}

      <Section title="Biology">
        <dl className="grid grid-cols-[6.5rem_1fr] gap-x-3 gap-y-2 text-sm">
          {detail.genus && <Fact label="Species" value={detail.genus} />}
          <Fact label="Size" value={`${detail.height_m} m, ${detail.weight_kg} kg`} />
          {detail.habitat && <Fact label="Habitat" value={titleCase(detail.habitat)} />}
          {detail.color && (
            <Fact
              label="Colour"
              value={
                <span className="inline-flex items-center gap-2">
                  <span
                    aria-hidden
                    className="h-3 w-3 rounded-full ring-1 ring-white/30"
                    style={{ backgroundColor: SPECIES_COLORS[detail.color] }}
                  />
                  {titleCase(detail.color)}
                </span>
              }
            />
          )}
          {detail.shape && <Fact label="Body shape" value={titleCase(detail.shape)} />}
          <Fact label="Egg groups" value={detail.egg_groups.map(titleCase).join(", ")} />
          {detail.growth_rate && <Fact label="Growth" value={titleCase(detail.growth_rate)} />}
          {detail.capture_rate !== null && <Fact label="Catch rate" value={`${detail.capture_rate} / 255`} />}
        </dl>
      </Section>

      <MoveTable moves={detail.moves} note={detail.learnset_note} />

      <a href={detail.source_url} target="_blank" rel="noreferrer" className="block text-xs text-dust hover:text-starlight">
        Data from PokéAPI
      </a>
    </div>
  );
}

function Section({ title, note, children }: { title: string; note?: string; children: React.ReactNode }) {
  return (
    <section>
      <h3 className="mb-2 flex items-baseline justify-between gap-3 font-display text-[15px] font-semibold text-starlight">
        {title}
        {note && <span className="font-sans text-xs font-normal text-dust">{note}</span>}
      </h3>
      {children}
    </section>
  );
}

function Fact({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <>
      <dt className="text-dust">{label}</dt>
      <dd className="text-starlight">{value}</dd>
    </>
  );
}

export function TypePill({ type, small }: { type: string; small?: boolean }) {
  const color = typeColor(type);
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full font-display font-semibold ${
        small ? "min-h-6 py-0.5 pr-2.5 pl-1 text-xs" : "min-h-7 py-1 pr-3 pl-1 text-sm"
      }`}
      style={{ backgroundColor: color, color: readableTextOn(color), boxShadow: `0 0 16px -4px ${color}` }}
    >
      <TypeIcon type={type} size={small ? 18 : 22} className="ring-1 ring-white/40" />
      {titleCase(type)}
    </span>
  );
}

/** Circular portrait with a ring in the Pokémon's type colour(s). */
export function Portrait({ item, size }: { item: PokemonListItem | undefined; size: number }) {
  const a = typeColor(item?.types[0]);
  const b = typeColor(item?.types[1] ?? item?.types[0]);
  return (
    <span
      aria-hidden
      className="relative grid shrink-0 place-items-center rounded-full p-[2px]"
      style={{ width: size, height: size, background: `conic-gradient(${a} 0 50%, ${b} 50% 100%)` }}
    >
      <span className="grid h-full w-full place-items-center overflow-hidden rounded-full bg-nebula">
        {item?.portrait && (
          // eslint-disable-next-line @next/next/no-img-element -- remote HOME render, small
          <img src={item.portrait} alt="" loading="lazy" className="h-[88%] w-[88%] object-contain" />
        )}
      </span>
    </span>
  );
}

const DAMAGE_ROWS: { label: string; test: (m: number) => boolean; bad: boolean }[] = [
  { label: "4×", test: (m) => m >= 4, bad: true },
  { label: "2×", test: (m) => m === 2, bad: true },
  { label: "½×", test: (m) => m === 0.5, bad: false },
  { label: "¼×", test: (m) => m === 0.25, bad: false },
  { label: "0×", test: (m) => m === 0, bad: false },
];

function DamageTaken({ detail }: { detail: PokemonDetail }) {
  const all: Record<string, number> = {
    ...detail.matchups.weak_to,
    ...detail.matchups.resists,
    ...Object.fromEntries(detail.matchups.immune_to.map((t) => [t, 0])),
  };
  const rows = DAMAGE_ROWS.map((row) => ({
    ...row,
    types: Object.entries(all)
      .filter(([, m]) => row.test(m))
      .map(([t]) => t),
  })).filter((r) => r.types.length > 0);
  return (
    <div className="space-y-2">
      {rows.map((row) => (
        <div key={row.label} className="grid grid-cols-[2.25rem_1fr] items-start gap-2">
          <span
            className={`pt-0.5 font-display text-[15px] font-bold tabular-nums ${row.bad ? "text-[#FF4D6D]" : "text-[#3DDC97]"}`}
          >
            {row.label}
          </span>
          <div className="flex flex-wrap gap-1.5">
            {row.types.map((t) => (
              <TypePill key={t} type={t} small />
            ))}
          </div>
        </div>
      ))}
      <p className="text-xs text-dust">Every other type deals normal damage.</p>
    </div>
  );
}

function EvolutionFamilyView({
  family,
  current,
  byName,
  onSelect,
}: {
  family: EvolutionFamily;
  current: string;
  byName: Map<string, PokemonListItem>;
  onSelect: Select;
}) {
  // Stages: roots first, then whoever they evolve into (branches like Eevee's sit side by side).
  const stages = useMemo(() => {
    const parents = new Set(family.steps.map((s) => s.to_pokemon));
    let layer = family.pokemon.map((p) => p.name).filter((n) => !parents.has(n));
    const out: string[][] = [];
    const seen = new Set<string>();
    while (layer.length > 0) {
      out.push(layer);
      layer.forEach((n) => seen.add(n));
      layer = family.steps
        .filter((s) => layer.includes(s.from_pokemon) && !seen.has(s.to_pokemon))
        .map((s) => s.to_pokemon);
    }
    return out;
  }, [family]);
  const stepInto = (name: string) => family.steps.find((s) => s.to_pokemon === name);

  return (
    <ol className="flex flex-wrap items-start gap-x-1 gap-y-3">
      {stages.map((stage, i) => (
        <li key={stage.join()} className="flex items-start gap-1">
          {i > 0 && <span aria-hidden className="pt-6 text-dust">›</span>}
          <ul className="flex flex-wrap gap-2">
            {stage.map((name) => {
              const step = stepInto(name);
              const active = name === current;
              return (
                <li key={name}>
                  <button
                    onClick={() => onSelect(name)}
                    aria-current={active ? "true" : undefined}
                    className={`flex w-[5.5rem] flex-col items-center gap-1 rounded-xl px-1 py-1.5 text-center transition ${
                      active ? "bg-white/[0.08]" : "hover:bg-white/[0.05]"
                    }`}
                  >
                    <Portrait item={byName.get(name)} size={48} />
                    <span className="w-full truncate text-sm text-starlight">{titleCase(name)}</span>
                    {step && <span className="text-[11px] leading-tight text-dust">{evolutionMethod(step)}</span>}
                  </button>
                </li>
              );
            })}
          </ul>
        </li>
      ))}
    </ol>
  );
}

function PokemonRow({
  item,
  name,
  note,
  onSelect,
}: {
  item: PokemonListItem | undefined;
  name: string;
  note: string;
  onSelect: Select;
}) {
  return (
    <li>
      <button
        onClick={() => onSelect(name)}
        className="flex w-full items-center gap-3 rounded-lg px-1.5 py-1 text-left hover:bg-white/[0.05]"
      >
        <Portrait item={item} size={34} />
        <span className="flex-1 truncate text-[15px] text-starlight">{titleCase(name)}</span>
        <span className="max-w-[60%] text-right text-xs leading-tight text-dust">{note}</span>
      </button>
    </li>
  );
}

type MoveSort = "level" | "name" | "type" | "power" | "accuracy" | "pp";
const METHODS = [
  { id: "all", label: "All" },
  { id: "level-up", label: "Level-up" },
  { id: "machine", label: "TM / HM" },
  { id: "other", label: "Other" },
] as const;

/** Every move it learns (Red/Blue/Yellow, or its first games), sortable, effect one click away. */
function MoveTable({ moves, note }: { moves: PokemonDetail["moves"]; note?: string | null }) {
  const [method, setMethod] = useState<(typeof METHODS)[number]["id"]>("all");
  const [sort, setSort] = useState<MoveSort>("level");
  const [open, setOpen] = useState<string | null>(null);

  const rows = useMemo(() => {
    const filtered = moves.filter((m) =>
      method === "all" ? true : method === "other" ? !["level-up", "machine"].includes(m.method) : m.method === method,
    );
    const key = (m: (typeof moves)[number]): number | string => {
      if (sort === "level") return m.method === "level-up" ? (m.level ?? 0) : 1000 + (m.method === "machine" ? 0 : 1);
      if (sort === "power") return -(m.power ?? -1);
      if (sort === "accuracy") return -(m.accuracy ?? 101);
      if (sort === "pp") return -(m.pp ?? 0);
      return sort === "type" ? m.type : m.name;
    };
    return [...filtered].sort((a, b) => {
      const ka = key(a);
      const kb = key(b);
      return ka < kb ? -1 : ka > kb ? 1 : a.name.localeCompare(b.name);
    });
  }, [moves, method, sort]);

  if (moves.length === 0) return null;
  const header = (id: MoveSort, label: string, className = "") => (
    <th scope="col" className={`py-1.5 font-normal ${className}`} aria-sort={sort === id ? (["power", "accuracy", "pp"].includes(id) ? "descending" : "ascending") : "none"}>
      <button onClick={() => setSort(id)} className={sort === id ? "text-starlight" : "text-dust hover:text-starlight"}>
        {label}
      </button>
    </th>
  );

  return (
    <Section title={`Moves (${moves.length})`}>
      {note && <p className="-mt-1 mb-2 text-xs text-dust">{note}</p>}
      <div role="tablist" aria-label="How it learns the move" className="mb-2 flex flex-wrap gap-1">
        {METHODS.map((m) => (
          <button
            key={m.id}
            role="tab"
            aria-selected={method === m.id}
            onClick={() => setMethod(m.id)}
            className={`rounded-full px-3 py-1 text-xs transition ${
              method === m.id ? "bg-cyan/90 font-semibold text-void" : "text-dust hover:bg-white/[0.06] hover:text-starlight"
            }`}
          >
            {m.label}
          </button>
        ))}
      </div>
      <table className="w-full text-sm">
        <thead className="text-left text-xs">
          <tr className="border-b border-white/[0.06]">
            {header("level", "Lv", "w-10")}
            {header("name", "Move")}
            {header("power", "Pow", "w-11 text-right")}
            {header("accuracy", "Acc", "w-11 text-right")}
            {header("pp", "PP", "w-9 text-right")}
          </tr>
        </thead>
        <tbody>
          {rows.map((m) => {
            const key = `${m.method}-${m.name}`;
            const expanded = open === key;
            return (
              <tr key={key} className="align-top">
                <td className="py-1 text-dust tabular-nums">
                  {m.method === "level-up" ? m.level || "—" : m.method === "machine" ? "TM" : "★"}
                </td>
                <td className="py-1">
                  <button
                    onClick={() => setOpen(expanded ? null : key)}
                    aria-expanded={expanded}
                    className="flex items-center gap-2 text-left text-starlight hover:text-cyan"
                  >
                    <span aria-hidden className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: typeColor(m.type) }} />
                    {titleCase(m.name)}
                    <span className="text-xs text-dust">{titleCase(m.damage_class)}</span>
                  </button>
                  {expanded && (
                    <p className="mt-1 text-xs leading-relaxed text-dust">
                      {titleCase(m.type)} type. {m.short_effect ?? "No description."}
                      {!["level-up", "machine"].includes(m.method) && ` Learned by ${titleCase(m.method).toLowerCase()}.`}
                    </p>
                  )}
                </td>
                <td className="py-1 text-right text-starlight tabular-nums">{m.power ?? "—"}</td>
                <td className="py-1 text-right text-starlight tabular-nums">{m.accuracy ?? "—"}</td>
                <td className="py-1 text-right text-starlight tabular-nums">{m.pp ?? "—"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Section>
  );
}
