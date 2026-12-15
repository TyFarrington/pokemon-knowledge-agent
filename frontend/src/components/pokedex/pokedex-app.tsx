"use client";

import { MessageSquare, Network, Swords } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";

import { PokemonModel3D } from "@/components/pokedex/model-3d";
import { PokedexList } from "@/components/pokedex/pokedex-list";
import { PokemonCard, TypePill } from "@/components/pokedex/pokemon-card";
import {
  fetchFamily,
  fetchPokemon,
  fetchPokemonList,
  type EvolutionFamily,
  type PokemonDetail,
  type PokemonListItem,
} from "@/lib/api";
import { dexNumber } from "@/lib/pokemon-format";
import { titleCase, typeColor } from "@/lib/pokemon-style";

/**
 * The Pokédex: list on the left, the Pokémon in 3D in the middle, its model card on the right.
 * The selection lives in the URL (?pokemon=25) so it's shareable and survives reloads.
 */
export function PokedexApp() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [pokemon, setPokemon] = useState<PokemonListItem[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [detail, setDetail] = useState<PokemonDetail | null>(null);
  const [family, setFamily] = useState<EvolutionFamily | null>(null);
  // Keyed to the Pokémon it's about, so switching selection never shows a stale error.
  const [detailError, setDetailError] = useState<{ id: number; message: string } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchPokemonList(controller.signal)
      .then(setPokemon)
      .catch((e: Error) => e.name !== "AbortError" && setListError(e.message));
    return () => controller.abort();
  }, []);

  const byName = useMemo(() => new Map((pokemon ?? []).map((p) => [p.name, p])), [pokemon]);
  const param = searchParams.get("pokemon");
  const selected = useMemo(() => {
    if (!pokemon) return null;
    const wanted = param ? (/^\d+$/.test(param) ? pokemon.find((p) => p.id === Number(param)) : byName.get(param)) : null;
    return wanted ?? pokemon[0] ?? null;
  }, [pokemon, param, byName]);

  const select = useCallback(
    (id: number) => {
      const params = new URLSearchParams(searchParams.toString());
      params.set("pokemon", String(id));
      router.replace(`${pathname}?${params}`, { scroll: false });
    },
    [pathname, router, searchParams],
  );
  const selectName = useCallback((name: string) => {
    const p = byName.get(name);
    if (p) select(p.id);
  }, [byName, select]);

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    // The family is a nice-to-have: if it fails, the card still shows.
    const family = fetchFamily(selected.id, controller.signal).catch(() => null);
    Promise.all([fetchPokemon(selected.id, controller.signal), family])
      .then(([d, f]) => {
        setDetail(d);
        setFamily(f);
      })
      .catch((e: Error) => e.name !== "AbortError" && setDetailError({ id: selected.id, message: e.message }));
    return () => controller.abort();
  }, [selected]);

  if (listError) {
    return (
      <main className="starfield grid flex-1 place-items-center p-6 text-center text-dust">
        <p>
          The Pokédex didn&apos;t load: {listError}. Start the backend with{" "}
          <code className="text-starlight">uv run uvicorn app.main:app</code> in backend/.
        </p>
      </main>
    );
  }

  const current = detail && selected && detail.id === selected.id ? detail : null;
  const error = detailError && detailError.id === selected?.id ? detailError.message : null;
  const primary = typeColor(selected?.types[0]);

  // Layout follows the space the Pokédex actually has (container queries), not the window: the
  // Models & evals panel or a smaller window can take ~500px away.
  //   wide   (>= 72rem): list | 3D | card, each column scrolling on its own
  //   medium (>= 48rem): list | 3D above the card, scrolling together
  //   narrow           : everything stacked in one scrolling column
  return (
    <main className="@container starfield flex min-h-0 min-w-0 flex-1">
      <div className="flex h-full w-full flex-col overflow-y-auto @3xl:grid @3xl:grid-cols-[17rem_minmax(0,1fr)] @3xl:overflow-hidden @6xl:grid-cols-[19rem_minmax(24rem,1fr)_minmax(22rem,27rem)]">
        <aside
          aria-label="Pokédex list"
          className="h-[60vh] min-h-[24rem] shrink-0 border-b border-white/[0.06] @3xl:h-auto @3xl:min-h-0 @3xl:border-r @3xl:border-b-0"
        >
          {pokemon ? (
            <PokedexList pokemon={pokemon} selectedId={selected?.id ?? null} onSelect={select} />
          ) : (
            <p className="p-4 text-sm text-dust">Opening the Pokédex…</p>
          )}
        </aside>

        {/* Medium: one scrolling column for the 3D view and the card. Wide: `contents`, so both
            become grid columns of their own. */}
        <div className="flex min-w-0 flex-col @3xl:min-h-0 @3xl:overflow-y-auto @6xl:contents">
          <section
            aria-label={selected ? `${titleCase(selected.name)} in 3D` : "Pokémon"}
            className="flex h-[34rem] min-w-0 shrink-0 flex-col @6xl:h-auto @6xl:min-h-0"
          >
            {selected && (
              <>
                <header className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2 px-6 pt-5">
                  <div className="min-w-0">
                    <p className="text-sm text-dust tabular-nums">{dexNumber(selected.id)}</p>
                    <h1 className="font-display text-[34px] leading-tight font-bold break-words text-starlight">
                      {titleCase(selected.name)}
                    </h1>
                    {current?.genus && <p className="text-sm text-dust">{current.genus}</p>}
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {selected.types.map((t) => (
                        <TypePill key={t} type={t} />
                      ))}
                      {(selected.is_legendary || selected.is_mythical) && (
                        <span className="inline-flex min-h-7 items-center rounded-full border border-[#FFD95A]/50 px-2.5 text-xs text-[#FFD95A]">
                          {selected.is_mythical ? "Mythical" : "Legendary"}
                        </span>
                      )}
                    </div>
                  </div>
                  <p className="text-right">
                    <span className="block font-display text-[34px] leading-none font-bold tabular-nums" style={{ color: primary }}>
                      {selected.stats.total}
                    </span>
                    <span className="text-xs text-dust">base stat total</span>
                  </p>
                </header>
                <div className="min-h-0 flex-1">
                  <PokemonModel3D key={selected.id} name={titleCase(selected.name)} types={selected.types} media={current?.media} />
                </div>
              </>
            )}
          </section>

          <aside
            aria-label="Model card"
            className="flex min-w-0 flex-col border-t border-white/[0.06] @6xl:min-h-0 @6xl:border-t-0 @6xl:border-l"
          >
            <div className="pt-4 @6xl:min-h-0 @6xl:flex-1 @6xl:overflow-y-auto">
              {error && <p className="px-5 text-sm text-[#FF4D6D]">Details didn&apos;t load: {error}</p>}
              {!current && !error && <p className="px-5 pb-4 text-sm text-dust">Reading Pokédex entry…</p>}
              {current && (
                <PokemonCard
                  detail={current}
                  family={family?.pokemon.some((p) => p.id === current.id) ? family : null}
                  byName={byName}
                  onSelect={selectName}
                />
              )}
            </div>
            {selected && (
              <div className="sticky bottom-0 grid grid-cols-3 gap-2 border-t border-white/[0.06] bg-void/85 p-3 backdrop-blur">
                <Link
                  href={`/?ask=${encodeURIComponent(`pokemon:${selected.id}`)}`}
                  className="flex items-center justify-center gap-2 rounded-xl bg-cyan/90 px-3 py-2.5 font-display text-sm font-semibold text-void transition hover:bg-cyan"
                >
                  <MessageSquare className="size-4" aria-hidden />
                  Ask in chat
                </Link>
                <Link
                  href={`/graph?focus=${encodeURIComponent(`pokemon:${selected.id}`)}`}
                  className="flex items-center justify-center gap-2 rounded-xl border border-white/15 px-3 py-2.5 font-display text-sm font-semibold text-starlight transition hover:bg-white/5"
                >
                  <Network className="size-4" aria-hidden />
                  In the graph
                </Link>
                <Link
                  href={`/battle?left=${selected.id}`}
                  className="flex items-center justify-center gap-2 rounded-xl border border-white/15 px-3 py-2.5 font-display text-sm font-semibold text-starlight transition hover:bg-white/5"
                >
                  <Swords className="size-4" aria-hidden />
                  Battle it
                </Link>
              </div>
            )}
          </aside>
        </div>
      </div>
    </main>
  );
}
