"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { EntityGlyph } from "@/components/graph/entity-glyph";
import { TypeIcon } from "@/components/type-icon";
import { fetchPokemon, type EdgeKind, type Graph, type GraphNode, type PokemonDetail } from "@/lib/api";
import { evolutionMethod, formatMultiplier, moveLabel, similarNote } from "@/lib/pokemon-format";
import {
  NODE_META,
  SPECIES_COLORS,
  STAT_LABELS,
  readableTextOn,
  titleCase,
  typeColor,
} from "@/lib/pokemon-style";

interface Props {
  graph: Graph;
  nodesById: Map<string, GraphNode>;
  node: GraphNode;
  onSelect: (id: string) => void;
  onClose: () => void;
  compared: boolean;
  onCompareToggle: (id: string) => void;
  /** Phones: hide the sheet while the search panel is open (selection is kept). */
  mobileHidden?: boolean;
}

export function DetailsPanel({
  graph,
  nodesById,
  node,
  onSelect,
  onClose,
  compared,
  onCompareToggle,
  mobileHidden,
}: Props) {
  const pokemonByName = useMemo(
    () =>
      new Map(
        graph.nodes.filter((n) => n.kind === "pokemon").map((n) => [n.data.name ?? "", n]),
      ),
    [graph],
  );

  return (
    <aside
      aria-label={`${node.label} details`}
      className={`glass absolute inset-x-2 bottom-2 z-20 ${mobileHidden ? "max-md:hidden" : ""} flex h-[62%] flex-col overflow-hidden rounded-[20px] md:inset-x-auto md:top-4 md:right-4 md:bottom-4 md:h-auto md:w-[400px]`}
    >
      <button
        onClick={onClose}
        aria-label="Close details"
        className="absolute top-3 right-3 z-10 grid h-8 w-8 place-items-center rounded-full bg-void/50 text-dust hover:text-starlight"
      >
        ✕
      </button>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {node.kind === "pokemon" ? (
          // key: remount (fresh loading state + foil sweep) when the selected Pokémon changes
          <PokemonCard key={node.id} node={node} pokemonByName={pokemonByName} onSelect={onSelect} />
        ) : (
          <EntityCard graph={graph} nodesById={nodesById} node={node} onSelect={onSelect} />
        )}
      </div>
      <div className="flex gap-2 border-t border-white/[0.06] p-3">
        {node.kind === "pokemon" && (
          <button
            onClick={() => onCompareToggle(node.id)}
            aria-pressed={compared}
            className={`rounded-xl border px-4 py-2.5 font-display text-[15px] font-semibold transition ${
              compared
                ? "border-magenta/70 bg-magenta/15 text-starlight"
                : "border-white/15 text-starlight hover:bg-white/[0.06]"
            }`}
          >
            {compared ? "Comparing" : "Compare"}
          </button>
        )}
        <Link
          href={`/?ask=${encodeURIComponent(node.id)}`}
          className="block flex-1 rounded-xl bg-cyan/90 px-4 py-2.5 text-center font-display text-[15px] font-semibold text-void transition hover:bg-cyan"
        >
          Ask about {node.label} in chat
        </Link>
      </div>
    </aside>
  );
}

// --- Pokémon --------------------------------------------------------------------------------

function PokemonCard({
  node,
  pokemonByName,
  onSelect,
}: {
  node: GraphNode;
  pokemonByName: Map<string, GraphNode>;
  onSelect: (id: string) => void;
}) {
  const [detail, setDetail] = useState<PokemonDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchPokemon(node.data.dex_id!, controller.signal)
      .then(setDetail)
      .catch((e: Error) => {
        if (e.name !== "AbortError") setError(e.message);
      });
    return () => controller.abort();
  }, [node.data.dex_id]);

  const primary = typeColor(node.data.types?.[0]);
  const byName = (name: string) => pokemonByName.get(name);

  return (
    <article>
      <header
        className="holo-foil relative px-5 pt-5 pb-4"
        style={{
          background: `radial-gradient(120% 90% at 50% 0%, ${primary}55 0%, ${primary}10 45%, transparent 75%)`,
        }}
      >
        {node.data.artwork_url && (
          // eslint-disable-next-line @next/next/no-img-element -- official artwork, one image
          <img
            src={node.data.artwork_url}
            alt={node.label}
            width={176}
            height={176}
            className="relative z-[1] mx-auto h-44 w-44 object-contain drop-shadow-[0_10px_30px_rgba(0,0,0,0.5)]"
          />
        )}
        <div className="relative z-[1] mt-1 flex items-end justify-between gap-3">
          <div>
            <p className="text-sm text-dust tabular-nums">No. {String(node.data.dex_id).padStart(3, "0")}</p>
            <h2 className="font-display text-[28px] leading-tight font-bold text-starlight">{node.label}</h2>
            {detail?.genus && <p className="text-sm text-dust">{detail.genus}</p>}
          </div>
          <p className="text-right">
            <span className="block font-display text-[28px] leading-none font-bold text-cyan tabular-nums">
              {node.data.total}
            </span>
            <span className="text-xs text-dust">base stat total</span>
          </p>
        </div>
        <div className="relative z-[1] mt-3 flex flex-wrap gap-1.5">
          {(node.data.types ?? []).map((t) => (
            <TypeChip key={t} type={t} onClick={() => onSelect(`type:${t}`)} />
          ))}
          {(node.data.is_legendary || node.data.is_mythical) && (
            <span className="inline-flex min-h-7 items-center rounded-full border border-[#FFD95A]/50 px-2.5 text-xs text-[#FFD95A]">
              {node.data.is_mythical ? "Mythical" : "Legendary"}
            </span>
          )}
        </div>
      </header>

      {error && (
        <p className="px-5 py-4 text-sm text-[#FF4D6D]">
          Details didn&apos;t load: {error}. Check that the backend is running.
        </p>
      )}
      {!detail && !error && <p className="px-5 py-4 text-sm text-dust">Reading Pokédex entry…</p>}

      {detail && (
        <div className="space-y-6 px-5 pt-2 pb-6">
          {detail.flavor_text && (
            <p className="max-w-prose text-[15px] leading-relaxed text-starlight/85">{detail.flavor_text}</p>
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
            </ul>
          </Section>

          <Section title="Damage it takes">
            <DamageTaken detail={detail} onSelect={onSelect} />
          </Section>

          {detail.archetypes.length > 0 && (
            <Section title="Battle role">
              <div className="flex flex-wrap gap-1.5">
                {detail.archetypes.map((a) => (
                  <Chip key={a} onClick={() => onSelect(`archetype:${a}`)} accent="var(--color-cyan)">
                    {titleCase(a)}
                  </Chip>
                ))}
              </div>
            </Section>
          )}

          {detail.counters.length > 0 && (
            <Section title="Countered by">
              <ul className="space-y-1">
                {detail.counters.map((c) => (
                  <PokemonRow
                    key={c.name}
                    node={byName(c.name)}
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
                    node={byName(s.name)}
                    name={s.name}
                    onSelect={onSelect}
                    note={similarNote(s.shape, s.power)}
                  />
                ))}
              </ul>
            </Section>
          )}

          {(detail.evolves_from.length > 0 || detail.evolves_to.length > 0) && (
            <Section title="Evolution">
              <ul className="space-y-1">
                {[...detail.evolves_from, ...detail.evolves_to].map((e) => {
                  const other = e.from_pokemon === detail.name ? e.to_pokemon : e.from_pokemon;
                  const direction = e.from_pokemon === detail.name ? "Evolves into" : "Evolves from";
                  const how = evolutionMethod(e);
                  return (
                    <PokemonRow
                      key={`${e.from_pokemon}-${e.to_pokemon}`}
                      node={byName(other)}
                      name={other}
                      onSelect={onSelect}
                      note={`${direction}, ${how}`}
                    />
                  );
                })}
              </ul>
            </Section>
          )}

          <Section title="Abilities">
            <ul className="space-y-2.5">
              {detail.abilities.map((a) => (
                <li key={a.name}>
                  <button
                    onClick={() => onSelect(`ability:${a.name}`)}
                    className="font-display text-[15px] font-semibold text-starlight hover:text-cyan"
                  >
                    {titleCase(a.name)}
                  </button>
                  {a.is_hidden && <span className="ml-2 text-xs text-dust">Hidden ability</span>}
                  {a.short_effect && <p className="text-sm text-dust">{a.short_effect}</p>}
                </li>
              ))}
            </ul>
          </Section>

          <Section title="Biology">
            <dl className="grid grid-cols-[6.5rem_1fr] gap-x-3 gap-y-2 text-sm">
              <Trait label="Habitat" value={detail.habitat} kind="habitat" onSelect={onSelect} />
              <Trait label="Color" value={detail.color} kind="color" onSelect={onSelect} />
              <Trait label="Body shape" value={detail.shape} kind="shape" onSelect={onSelect} />
              <dt className="text-dust">Egg groups</dt>
              <dd className="flex flex-wrap gap-x-3 gap-y-1">
                {detail.egg_groups.map((g) => (
                  <button
                    key={g}
                    onClick={() => onSelect(`egg_group:${g}`)}
                    className="text-starlight hover:text-cyan"
                  >
                    {titleCase(g)}
                  </button>
                ))}
              </dd>
              <dt className="text-dust">Size</dt>
              <dd className="text-starlight tabular-nums">
                {detail.height_m} m, {detail.weight_kg} kg
              </dd>
              {detail.capture_rate !== null && (
                <>
                  <dt className="text-dust">Catch rate</dt>
                  <dd className="text-starlight tabular-nums">{detail.capture_rate} / 255</dd>
                </>
              )}
            </dl>
          </Section>

          <MoveList moves={detail.moves} onSelect={onSelect} />

          <a
            href={detail.source_url}
            target="_blank"
            rel="noreferrer"
            className="block text-xs text-dust hover:text-starlight"
          >
            Data from PokéAPI
          </a>
        </div>
      )}
    </article>
  );
}

const DAMAGE_ROWS: { label: string; test: (m: number) => boolean }[] = [
  { label: "4×", test: (m) => m >= 4 },
  { label: "2×", test: (m) => m === 2 },
  { label: "½×", test: (m) => m === 0.5 },
  { label: "¼×", test: (m) => m === 0.25 },
  { label: "0×", test: (m) => m === 0 },
];

function DamageTaken({ detail, onSelect }: { detail: PokemonDetail; onSelect: (id: string) => void }) {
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
            className={`pt-0.5 font-display text-[15px] font-bold tabular-nums ${
              row.label === "4×" || row.label === "2×" ? "text-[#FF4D6D]" : "text-[#3DDC97]"
            }`}
          >
            {row.label}
          </span>
          <div className="flex flex-wrap gap-1.5">
            {row.types.map((t) => (
              <TypeChip key={t} type={t} small onClick={() => onSelect(`type:${t}`)} />
            ))}
          </div>
        </div>
      ))}
      <p className="text-xs text-dust">Every other type deals normal damage.</p>
    </div>
  );
}

const METHOD_ORDER = ["level-up", "machine", "egg", "tutor"];

function MoveList({
  moves,
  onSelect,
}: {
  moves: PokemonDetail["moves"];
  onSelect: (id: string) => void;
}) {
  const groups = useMemo(() => {
    const byMethod = new Map<string, PokemonDetail["moves"]>();
    for (const m of moves) byMethod.set(m.method, [...(byMethod.get(m.method) ?? []), m]);
    return [...byMethod.entries()].sort(
      ([a], [b]) => (METHOD_ORDER.indexOf(a) + 1 || 99) - (METHOD_ORDER.indexOf(b) + 1 || 99),
    );
  }, [moves]);

  if (moves.length === 0) return null;
  const methodLabel = (m: string) =>
    m === "level-up" ? "By level" : m === "machine" ? "By TM or HM" : titleCase(m);

  return (
    <details className="group">
      <summary className="cursor-pointer list-none font-display text-[15px] font-semibold text-starlight">
        <span className="inline-block text-dust transition-transform group-open:rotate-90">›</span>{" "}
        Moves in Red, Blue and Yellow{" "}
        <span className="font-sans text-sm font-normal text-dust tabular-nums">{moves.length}</span>
      </summary>
      <div className="mt-3 space-y-4">
        {groups.map(([method, list]) => (
          <div key={method}>
            <h4 className="mb-1 text-sm text-dust">{methodLabel(method)}</h4>
            <ul className="space-y-0.5">
              {list.map((m) => (
                <li key={`${method}-${m.name}`}>
                  <button
                    onClick={() => onSelect(`move:${m.name}`)}
                    className="grid w-full grid-cols-[2.5rem_1rem_1fr_auto] items-center gap-2 rounded-lg px-1 py-1 text-left text-sm hover:bg-white/[0.04]"
                  >
                    <span className="text-dust tabular-nums">{m.level ? `Lv ${m.level}` : ""}</span>
                    <TypeIcon type={m.type} size={16} />
                    <span className="truncate text-starlight">{titleCase(m.name)}</span>
                    <span className="text-xs text-dust tabular-nums">
                      {m.power ? `${m.power} power` : titleCase(m.damage_class)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </details>
  );
}

// --- Other entities ----------------------------------------------------------------------------

const MEMBER_EDGES: EdgeKind[] = [
  "has_type",
  "has_ability",
  "learns",
  "in_egg_group",
  "lives_in",
  "has_color",
  "has_shape",
  "has_archetype",
];

function EntityCard({
  graph,
  nodesById,
  node,
  onSelect,
}: {
  graph: Graph;
  nodesById: Map<string, GraphNode>;
  node: GraphNode;
  onSelect: (id: string) => void;
}) {
  const related = useMemo(() => {
    const pick = (kind: EdgeKind, side: "source" | "target") =>
      graph.edges
        .filter((e) => e.kind === kind && e[side === "source" ? "target" : "source"] === node.id)
        .map((e) => nodesById.get(e[side]))
        .filter((n): n is GraphNode => Boolean(n));
    const members = graph.edges
      .filter((e) => e.target === node.id && MEMBER_EDGES.includes(e.kind))
      .map((e) => nodesById.get(e.source))
      .filter((n): n is GraphNode => n?.kind === "pokemon");
    return {
      members,
      strongAgainst: pick("super_effective", "target"),
      weakAgainst: pick("not_very_effective", "target"),
      noEffectOn: pick("no_effect", "target"),
      weakTo: pick("super_effective", "source"),
      resists: pick("not_very_effective", "source"),
      immuneTo: pick("no_effect", "source"),
    };
  }, [graph, nodesById, node.id]);

  const key = node.id.slice(node.kind.length + 1);
  const accent =
    node.kind === "type"
      ? typeColor(key)
      : node.kind === "move"
        ? typeColor(node.data.type)
        : node.kind === "color"
          ? (SPECIES_COLORS[key] ?? NODE_META.color.color)
          : NODE_META[node.kind].color;

  const description =
    node.kind === "ability"
      ? node.data.short_effect
      : node.kind === "archetype"
        ? node.data.description
        : null;

  return (
    <article>
      <header
        className="px-5 pt-6 pb-5"
        style={{ background: `radial-gradient(120% 100% at 0% 0%, ${accent}40 0%, transparent 70%)` }}
      >
        <p className="text-sm text-dust">{NODE_META[node.kind].label}</p>
        <h2 className="font-display text-[28px] leading-tight font-bold text-starlight">{node.label}</h2>
        {description && <p className="mt-2 max-w-prose text-[15px] text-starlight/85">{description}</p>}
        {node.kind === "move" && (
          <div className="mt-3 flex flex-wrap items-center gap-2 text-sm text-dust">
            {node.data.type && (
              <TypeChip type={node.data.type} small onClick={() => onSelect(`type:${node.data.type}`)} />
            )}
            <span>{titleCase(node.data.damage_class ?? "")}</span>
            {node.data.power ? <span className="tabular-nums">{node.data.power} power</span> : null}
          </div>
        )}
      </header>

      <div className="space-y-6 px-5 pb-6">
        {node.kind === "type" && (
          <>
            <TypeRelation title="Super effective against" types={related.strongAgainst} onSelect={onSelect} />
            <TypeRelation title="Not very effective against" types={related.weakAgainst} onSelect={onSelect} />
            <TypeRelation title="No effect on" types={related.noEffectOn} onSelect={onSelect} />
            <TypeRelation title="Takes super-effective damage from" types={related.weakTo} onSelect={onSelect} />
            <TypeRelation title="Resists" types={related.resists} onSelect={onSelect} />
            <TypeRelation title="Immune to" types={related.immuneTo} onSelect={onSelect} />
          </>
        )}

        <Section
          title={
            node.kind === "move"
              ? `Learned by ${related.members.length} Pokémon`
              : `${related.members.length} Pokémon`
          }
        >
          {related.members.length === 0 ? (
            <p className="text-sm text-dust">No Pokémon in the knowledge base has this {NODE_META[node.kind].label.toLowerCase()}.</p>
          ) : (
            <ul className="grid grid-cols-2 gap-1">
              {related.members.map((m) => (
                <li key={m.id}>
                  <button
                    onClick={() => onSelect(m.id)}
                    className="flex w-full items-center gap-2 rounded-lg px-1.5 py-1 text-left text-sm text-starlight hover:bg-white/[0.05]"
                  >
                    <EntityGlyph node={m} size={30} />
                    <span className="truncate">{m.label}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Section>
      </div>
    </article>
  );
}

function TypeRelation({
  title,
  types,
  onSelect,
}: {
  title: string;
  types: GraphNode[];
  onSelect: (id: string) => void;
}) {
  if (types.length === 0) return null;
  return (
    <Section title={title}>
      <div className="flex flex-wrap gap-1.5">
        {types.map((t) => (
          <TypeChip key={t.id} type={t.id.slice(5)} small onClick={() => onSelect(t.id)} />
        ))}
      </div>
    </Section>
  );
}

// --- Shared bits --------------------------------------------------------------------------------

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <h3 className="mb-2 font-display text-[15px] font-semibold text-starlight">{title}</h3>
      {children}
    </section>
  );
}

function TypeChip({ type, small, onClick }: { type: string; small?: boolean; onClick: () => void }) {
  const color = typeColor(type);
  return (
    <button
      onClick={onClick}
      className={`inline-flex items-center gap-1.5 rounded-full font-display font-semibold transition hover:brightness-110 ${
        small ? "min-h-6 py-0.5 pr-2.5 pl-1 text-xs" : "min-h-7 py-1 pr-3 pl-1 text-sm"
      }`}
      style={{
        backgroundColor: color,
        color: readableTextOn(color),
        boxShadow: `0 0 16px -4px ${color}`,
      }}
    >
      <TypeIcon type={type} size={small ? 18 : 22} className="ring-1 ring-white/40" />
      {titleCase(type)}
    </button>
  );
}

function Chip({
  children,
  onClick,
  accent,
}: {
  children: React.ReactNode;
  onClick: () => void;
  accent: string;
}) {
  return (
    <button
      onClick={onClick}
      className="rounded-full border px-3 py-1 text-sm text-starlight transition hover:bg-white/5"
      style={{ borderColor: `color-mix(in oklab, ${accent} 55%, transparent)` }}
    >
      {children}
    </button>
  );
}

function PokemonRow({
  node,
  name,
  note,
  onSelect,
}: {
  node: GraphNode | undefined;
  name: string;
  note: string;
  onSelect: (id: string) => void;
}) {
  return (
    <li>
      <button
        onClick={() => node && onSelect(node.id)}
        disabled={!node}
        className="flex w-full items-center gap-3 rounded-lg px-1.5 py-1 text-left hover:bg-white/[0.05] disabled:cursor-default"
      >
        {node && <EntityGlyph node={node} size={34} />}
        <span className="flex-1 truncate text-[15px] text-starlight">{titleCase(name)}</span>
        <span className="max-w-[62%] text-right text-xs leading-tight text-dust">{note}</span>
      </button>
    </li>
  );
}

function Trait({
  label,
  value,
  kind,
  onSelect,
}: {
  label: string;
  value: string | null;
  kind: "habitat" | "color" | "shape";
  onSelect: (id: string) => void;
}) {
  if (!value) return null;
  return (
    <>
      <dt className="text-dust">{label}</dt>
      <dd>
        <button onClick={() => onSelect(`${kind}:${value}`)} className="inline-flex items-center gap-2 text-starlight hover:text-cyan">
          {kind === "color" && (
            <span
              aria-hidden
              className="h-3 w-3 rounded-full ring-1 ring-white/30"
              style={{ backgroundColor: SPECIES_COLORS[value] }}
            />
          )}
          {titleCase(value)}
        </button>
      </dd>
    </>
  );
}
