import type { Metadata } from "next";
import { Suspense } from "react";

import { GraphExplorer } from "@/components/graph/graph-explorer";

export const metadata: Metadata = { title: "Knowledge graph | Pokémon Knowledge Agent" };

export default function GraphPage() {
  return (
    // GraphExplorer reads ?focus= via useSearchParams, which needs a Suspense boundary.
    <Suspense fallback={<div className="starfield flex-1" />}>
      <GraphExplorer />
    </Suspense>
  );
}
