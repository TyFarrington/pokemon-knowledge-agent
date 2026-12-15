// node --test  (Node's built-in runner; no dependencies). Threat-model F2.
"use strict";

const assert = require("node:assert/strict");
const { test } = require("node:test");

const { apiAllowed } = require("../src/api-allowlist");

test("routes the UI calls are forwarded", () => {
  for (const [method, path] of [
    ["POST", "/chat"],
    ["GET", "/pokemon"],
    ["GET", "/pokemon/pikachu"],
    ["GET", "/pokemon/25/family"],
    ["PUT", "/settings/keys/anthropic"],
    ["DELETE", "/conversations/1f3448c5-3b82-4f6c-9363-84c6b05a27ab"],
    ["GET", "/evaluations/trend"],
    ["GET", "/media/models/182-shiny.glb"],
    ["HEAD", "/media/models/25.glb"],
  ]) {
    assert.ok(apiAllowed(method, path), `${method} ${path}`);
  }
});

test("everything else is refused", () => {
  for (const [method, path] of [
    ["GET", "/docs"],
    ["GET", "/openapi.json"],
    ["GET", "/health"],
    ["GET", "/search/semantic"],
    ["GET", "/moves/surf"],
    ["DELETE", "/evaluations/aggregates"],
    ["DELETE", "/settings"], // a real path, the wrong method
    ["GET", "/chat"],
    ["POST", "/pokemon"],
    ["GET", "/pokemon/25/family/extra"], // a parameter never spans a slash
    ["GET", "/graphs"],
    ["GET", "/pokemon/a%2Fb"], // an encoded slash could decode into another route
    ["GET", "/pokemon/a%5cb"],
    ["GET", "/media/models/"],
    ["GET", "/media/models/sub/25.glb"],
    ["GET", "/media/models/..%2F..%2Fuser.db"],
    ["POST", "/media/models/25.glb"],
  ]) {
    assert.ok(!apiAllowed(method, path), `${method} ${path}`);
  }
});
