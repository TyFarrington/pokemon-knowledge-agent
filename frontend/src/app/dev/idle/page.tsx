import type { Metadata } from "next";
import { Suspense } from "react";

import { IdleReview } from "@/components/dev/idle-review";

export const metadata: Metadata = { title: "Idle review | Pokémon Knowledge Agent" };

export default function IdleReviewPage() {
  return (
    <Suspense fallback={<div className="starfield flex-1" />}>
      <IdleReview />
    </Suspense>
  );
}
