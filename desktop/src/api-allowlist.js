// Which /api requests the app:// proxy forwards to the backend (threat-model F2). The list
// itself is api-allowlist.json; backend/tests/test_desktop_api_allowlist.py keeps it in step with
// the backend's routes. No Electron imports, so `node --test` can check it.
"use strict";

const LIST = require("./api-allowlist.json");

const escape = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** "GET /pokemon/{name_or_id}" -> { method: "GET", re: /^\/pokemon\/[^/]+$/ } */
function compile(entry) {
  const [method, template] = entry.split(" ");
  const pattern = template
    .split("/")
    .map((segment) => (/^\{[^}]+\}$/.test(segment) ? "[^/]+" : escape(segment)))
    .join("/");
  return { method, re: new RegExp(`^${pattern}$`) };
}

const ROUTES = LIST.exposed.map(compile);
const PREFIXES = LIST.static_prefixes.map((entry) => {
  const [method, prefix] = entry.split(" ");
  return { method, prefix };
});
const FILE_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

/**
 * Whether the window may send `method` to the backend path `path` (the part after /api, still
 * percent-encoded, as URL.pathname gives it). An encoded slash or backslash is refused outright,
 * so a single segment can never be decoded into a different route by the backend.
 */
function apiAllowed(method, path) {
  if (/%2f|%5c/i.test(path)) return false;
  if (ROUTES.some((r) => r.method === method && r.re.test(path))) return true;
  return PREFIXES.some(
    ({ method: m, prefix }) =>
      (method === m || (m === "GET" && method === "HEAD")) &&
      path.startsWith(prefix) &&
      FILE_NAME.test(path.slice(prefix.length)),
  );
}

module.exports = { apiAllowed };
