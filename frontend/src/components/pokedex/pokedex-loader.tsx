"use client";

import dynamic from "next/dynamic";

// The 3D viewer (<model-viewer>) touches `window`, so the Pokédex renders only in the browser.
export const PokedexLoader = dynamic(
  () => import("@/components/pokedex/pokedex-app").then((m) => m.PokedexApp),
  { ssr: false, loading: () => <div className="starfield flex-1" /> },
);
