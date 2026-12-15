"use client";

import dynamic from "next/dynamic";

// The 3D models (<model-viewer>) touch `window`, so the battle simulator renders only in the browser.
export const BattleLoader = dynamic(
  () => import("@/components/battle/battle-app").then((m) => m.BattleApp),
  { ssr: false, loading: () => <div className="starfield flex-1" /> },
);
