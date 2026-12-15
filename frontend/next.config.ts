import type { NextConfig } from "next";

// The desktop app (desktop/) loads a static export from disk instead of running a Next server.
// Its own distDir keeps that build from touching the dev server's .next/.
const desktop = process.env.PKA_DESKTOP_EXPORT === "1";

const nextConfig: NextConfig = {
  // Static export can't do partial prerendering, which Cache Components switches on; nothing
  // here uses "use cache", so the desktop build just turns both off.
  ...(desktop ? { output: "export", distDir: ".next-desktop" } : {}),
  cacheComponents: !desktop,
  partialPrefetching: !desktop,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
