import type { Metadata } from "next";
import { Suspense } from "react";

import { PokedexLoader } from "@/components/pokedex/pokedex-loader";

export const metadata: Metadata = { title: "Pokédex | Pokémon Knowledge Agent" };

export default function PokedexPage() {
  return (
    // PokedexApp reads ?pokemon= via useSearchParams, which needs a Suspense boundary.
    <Suspense fallback={<div className="starfield flex-1" />}>
      <PokedexLoader />
    </Suspense>
  );
}
