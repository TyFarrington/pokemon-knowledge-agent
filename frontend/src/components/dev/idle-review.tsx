"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { createElement, useEffect, useState } from "react";

import { loadModelViewer } from "@/lib/model-viewer";
import { assetUrl, fetchPokemon, fetchPokemonList, type PokemonListItem } from "@/lib/api";
import { titleCase } from "@/lib/pokemon-style";

const PER_PAGE = 12;

type Card = { id: number; name: string; url: string | null; baked: boolean };

/**
 * Dev page: every 3D model playing its loop, 12 at a time, to review the generic idle
 * baked into rigged models at ingestion. Ones that look wrong go in models3d.IDLE_SKIP.
 * Not linked from the app; open /dev/idle.
 */
export function IdleReview() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const page = Math.max(1, Number(params.get("page")) || 1);
  const [list, setList] = useState<PokemonListItem[] | null>(null);
  const [cards, setCards] = useState<Card[]>([]);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let live = true;
    loadModelViewer().then(() => live && setReady(true));
    const controller = new AbortController();
    fetchPokemonList(controller.signal).then(setList).catch(() => undefined);
    return () => {
      live = false;
      controller.abort();
    };
  }, []);

  useEffect(() => {
    if (!list) return;
    const controller = new AbortController();
    const slice = list.slice((page - 1) * PER_PAGE, page * PER_PAGE);
    Promise.all(slice.map((p) => fetchPokemon(p.id, controller.signal)))
      .then((details) =>
        setCards(
          details.map((d) => {
            const url = d.media?.model_3d_url ?? null;
            // Baked models are served by the API (/media/models/…); others come from the 3D API.
            return { id: d.id, name: d.name, url: assetUrl(url), baked: Boolean(url?.startsWith("/media/")) };
          }),
        ),
      )
      .catch(() => undefined);
    return () => controller.abort();
  }, [list, page]);

  const pages = list ? Math.ceil(list.length / PER_PAGE) : 1;
  const go = (n: number) => router.replace(`${pathname}?page=${n}`, { scroll: false });

  return (
    <main className="starfield flex-1 overflow-y-auto p-4">
      <header className="mb-4 flex items-center justify-between gap-4">
        <h1 className="font-display text-xl font-bold text-starlight">
          Idle review <span className="text-sm font-normal text-dust">page {page} of {pages}</span>
        </h1>
        <div className="flex gap-2">
          <button
            onClick={() => go(page - 1)}
            disabled={page <= 1}
            className="rounded-lg bg-white/[0.06] px-3 py-1.5 text-sm text-starlight disabled:opacity-40"
          >
            Previous
          </button>
          <button
            onClick={() => go(page + 1)}
            disabled={page >= pages}
            className="rounded-lg bg-white/[0.06] px-3 py-1.5 text-sm text-starlight disabled:opacity-40"
          >
            Next
          </button>
        </div>
      </header>
      <ul className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-4">
        {cards.map((c) => (
          <li key={c.id} className="glass overflow-hidden rounded-xl">
            <p className="flex items-center justify-between px-3 pt-2 text-sm">
              <span className="text-starlight">
                #{c.id} {titleCase(c.name)}
              </span>
              <span className={c.baked ? "text-cyan" : "text-dust"}>{c.baked ? "baked idle" : "original"}</span>
            </p>
            {ready && c.url ? (
              createElement("model-viewer", {
                src: c.url,
                autoplay: true,
                "animation-name": c.baked ? "idle" : undefined,
                "camera-controls": true,
                "interaction-prompt": "none",
                "shadow-intensity": "0.6",
                style: { width: "100%", height: "240px" },
              })
            ) : (
              <p className="grid h-60 place-items-center text-sm text-dust">{c.url ? "Loading…" : "No model"}</p>
            )}
          </li>
        ))}
      </ul>
    </main>
  );
}
