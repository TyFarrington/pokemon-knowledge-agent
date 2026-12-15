// app://pokebot/ — the window's only origin (Electron security checklist #18: no file://).
//
//   /api/*     forwarded to FastAPI on its random loopback port, with the per-launch token added
//              here. The page never learns the port or the token, and every call is same-origin.
//              Only the method and path pairs in api-allowlist.json are forwarded (F2).
//   /starting  the startup screen
//   anything else: a file from the static Next.js export, with a Content-Security-Policy
"use strict";

const { net, protocol } = require("electron");
const crypto = require("node:crypto");
const fs = require("node:fs/promises");
const path = require("node:path");

const { apiAllowed } = require("./api-allowlist");

const SCHEME = "app";
const HOST = "pokebot";
const ORIGIN = `${SCHEME}://${HOST}`;

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".txt": "text/x-component; charset=utf-8", // Next's RSC payloads for client-side navigation
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
};

// Hosts the app loads media from (sprites, artwork, cries, 3D models, battle backgrounds). See the
// README's media table.
const MEDIA_HOSTS = ["https://raw.githubusercontent.com", "https://play.pokemonshowdown.com"];

/** Next's static export inlines its bootstrap scripts. Allow exactly those by hash instead of
 * 'unsafe-inline', so injected markup still can't run script. */
function csp(html) {
  const hashes = [...html.matchAll(/<script(?![^>]*\ssrc=)[^>]*>([\s\S]*?)<\/script>/g)]
    .map(([, body]) => `'sha256-${crypto.createHash("sha256").update(body).digest("base64")}'`);
  return [
    "default-src 'self'",
    // 'wasm-unsafe-eval' lets the 3D viewer compile its Draco decoder (WebAssembly, served from
    // public/draco/); it does not allow eval() or new Function().
    `script-src 'self' 'wasm-unsafe-eval' ${hashes.join(" ")}`,
    "style-src 'self' 'unsafe-inline'",
    `img-src 'self' data: blob: ${MEDIA_HOSTS.join(" ")}`,
    `media-src 'self' blob: ${MEDIA_HOSTS.join(" ")}`,
    `connect-src 'self' blob: ${MEDIA_HOSTS.join(" ")}`, // blob: textures unpacked from .glb models
    "font-src 'self'",
    "worker-src 'self' blob:",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

const STARTING = `<!doctype html><meta charset="utf-8"><title>Pokebot</title>
<body style="margin:0;height:100vh;display:grid;place-items:center;background:#070A1A;color:#F4F6FF;font:16px system-ui">
<p>Starting Pokebot…</p></body>`;

function register() {
  protocol.registerSchemesAsPrivileged([
    { scheme: SCHEME, privileges: { standard: true, secure: true, supportFetchAPI: true, stream: true } },
  ]);
}

function notFound() {
  return new Response("Not found", { status: 404, headers: { "content-type": "text/plain" } });
}

/** Resolve a URL path to a file in the export, refusing anything outside it. */
async function exportFile(root, pathname) {
  const candidates = pathname === "/" ? ["/index.html"] : path.extname(pathname) ? [pathname] : [`${pathname}.html`, `${pathname}/index.html`];
  // Client-side navigation asks for /battle/__next.battle.__PAGE__.txt; the export writes it as
  // /battle/__next.battle/__PAGE__.txt.
  const segment = pathname.match(/^(.*\/__next\.[^./]+)\.(__PAGE__\.txt)$/);
  if (segment) candidates.push(`${segment[1]}/${segment[2]}`);
  for (const candidate of candidates) {
    const file = path.resolve(root, `.${decodeURIComponent(candidate)}`);
    const relative = path.relative(root, file);
    if (!relative || relative.startsWith("..") || path.isAbsolute(relative)) return null;
    try {
      if ((await fs.stat(file)).isFile()) return file;
    } catch {
      // try the next candidate
    }
  }
  return null;
}

function handle({ frontendDir, services }) {
  protocol.handle(SCHEME, async (request) => {
    const url = new URL(request.url);
    if (url.host !== HOST) return notFound();

    if (url.pathname === "/api" || url.pathname.startsWith("/api/")) {
      // F2: only the routes the UI uses (api-allowlist.json). Anything else looks like any other
      // unknown path, so a compromised page can't reach the rest of the backend through here.
      if (!apiAllowed(request.method, url.pathname.slice(4) || "/")) return notFound();
      if (!services.apiPort) return new Response("Starting", { status: 503 });
      const headers = new Headers(request.headers);
      headers.set("x-pka-token", services.token);
      return net.fetch(`http://127.0.0.1:${services.apiPort}${url.pathname.slice(4) || "/"}${url.search}`, {
        method: request.method,
        headers,
        body: request.body,
        duplex: "half",
        redirect: "manual",
        bypassCustomProtocolHandlers: true,
      });
    }

    if (url.pathname === "/starting") {
      return new Response(STARTING, { headers: { "content-type": TYPES[".html"], "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'" } });
    }

    const file = await exportFile(frontendDir, url.pathname);
    if (!file) return notFound();
    const body = await fs.readFile(file);
    const type = TYPES[path.extname(file)] ?? "application/octet-stream";
    const headers = { "content-type": type, "x-content-type-options": "nosniff" };
    if (type.startsWith("text/html")) headers["content-security-policy"] = csp(body.toString("utf8"));
    return new Response(body, { headers });
  });
}

module.exports = { register, handle, ORIGIN, HOST, SCHEME };
