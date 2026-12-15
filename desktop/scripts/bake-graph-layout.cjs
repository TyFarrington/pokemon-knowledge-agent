// Bake the knowledge graph's network layout into the frontend (frontend/src/lib/graph-layout.json),
// so the graph page opens on a ready-made map instead of laying out ~7 s in the user's browser.
//
//   pnpm bake:layout [-- --url=http://localhost:3000/graph]
//
// Needs the backend and the frontend running (uvicorn on :8000, `pnpm dev` on :3000). Re-bake after
// the graph data changes (a new reference.db) or the layout code does; until then the page notices
// the map no longer fits (its key differs) and lays out in the browser as before.
//
// It runs the page's own layout code in a hidden Electron window (labels are measured the same way
// a browser measures them, which a headless Node layout can't do), with Math.random seeded, so the
// same data and code bake the same map.
const { app, BrowserWindow } = require("electron");
const { writeFileSync } = require("node:fs");
const path = require("node:path");

const PAGE = process.argv.find((a) => a.startsWith("--url="))?.slice(6) ?? "http://localhost:3000/graph";
const OUT = path.resolve(__dirname, "../../frontend/src/lib/graph-layout.json");
const CACHE = "graph-layout:v3"; // LAYOUT_CACHE in frontend/src/components/graph/cytoscape-canvas.tsx
const TIMEOUT_MS = 180_000;

// mulberry32, installed before any page script runs.
const SEEDED_RANDOM = `(() => {
  let s = 20261030;
  Math.random = () => {
    s = (s + 0x6d2b79f5) | 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
})();`;

async function bake() {
  const win = new BrowserWindow({
    show: false,
    width: 1600,
    height: 1000,
    // In-memory storage: nothing saved from an earlier run can stand in for a fresh layout.
    webPreferences: { partition: `bake-${Date.now()}`, backgroundThrottling: false },
  });
  await win.loadURL("about:blank"); // DevTools commands hang on a window that has no page yet
  const cdp = win.webContents.debugger;
  cdp.attach("1.3");
  await cdp.sendCommand("Page.enable");
  await cdp.sendCommand("Page.addScriptToEvaluateOnNewDocument", { source: SEEDED_RANDOM });

  const url = new URL(PAGE);
  url.searchParams.set("relayout", ""); // ignore the map being replaced
  await win.loadURL(url.href);

  const deadline = Date.now() + TIMEOUT_MS;
  let raw = null;
  while (!raw) {
    if (Date.now() > deadline) throw new Error(`no layout after ${TIMEOUT_MS / 1000} s: is ${PAGE} up, with the backend?`);
    await new Promise((r) => setTimeout(r, 500));
    raw = await win.webContents.executeJavaScript(`localStorage.getItem(${JSON.stringify(CACHE)})`);
  }

  const { key, positions } = JSON.parse(raw);
  const ids = Object.keys(positions).sort();
  // One node per line, sorted, so a re-bake diffs readably.
  const lines = ids.map((id) => `    ${JSON.stringify(id)}: ${JSON.stringify(positions[id])}`);
  writeFileSync(OUT, `{\n  "key": ${JSON.stringify(key)},\n  "positions": {\n${lines.join(",\n")}\n  }\n}\n`);
  console.log(`baked ${ids.length} node positions (key ${key}) -> ${OUT}`);
}

app.whenReady().then(() =>
  bake().then(
    () => app.exit(0),
    (err) => {
      console.error(err.message ?? err);
      app.exit(1);
    },
  ),
);
