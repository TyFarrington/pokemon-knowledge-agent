import type { Metadata } from "next";
import { Suspense } from "react";

import { BattleLoader } from "@/components/battle/battle-loader";

export const metadata: Metadata = { title: "Battle | Pokémon Knowledge Agent" };

export default function BattlePage() {
  return (
    // BattleApp reads ?left=&right=&seed= via useSearchParams, which needs a Suspense boundary.
    <Suspense fallback={<div className="starfield flex-1" />}>
      <BattleLoader />
    </Suspense>
  );
}
