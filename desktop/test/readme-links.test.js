// node --test  (Node's built-in runner; no dependencies). Checks the README's download links,
// screenshots and wording before it ships in the public repo.
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const ROOT = path.resolve(__dirname, "..", "..");
const README = fs.readFileSync(path.join(ROOT, "README.md"), "utf8");

const DOWNLOADS = [
  "https://github.com/TyFarrington/pokemon-knowledge-agent/releases/latest/download/PokebotSetup.exe",
  "https://github.com/TyFarrington/pokemon-knowledge-agent/releases/latest/download/Pokebot.dmg",
];

test("readme download badges point at fixed latest-release assets", () => {
  for (const url of DOWNLOADS) {
    assert.ok(README.includes(`(${url})`) || README.includes(`href="${url}"`), `link to ${url}`);
  }
});

test("every screenshot the readme references exists", () => {
  const shots = [...README.matchAll(/docs\/assets\/screenshots\/[\w.-]+/g)].map((m) => m[0]);
  assert.ok(shots.length > 0, "the readme shows at least one screenshot");
  for (const shot of shots) {
    assert.ok(fs.existsSync(path.join(ROOT, shot)), `${shot} exists`);
  }
});

test('"trusted signing" appears only under Limitations and Future work', () => {
  const start = README.indexOf("\n## Limitations");
  const end = README.indexOf("\n## License");
  assert.ok(start !== -1 && end > start, "Limitations comes before License");
  const outside = README.slice(0, start) + README.slice(end);
  assert.doesNotMatch(outside, /trusted signing/i);
});

test("the readme carries no private tracker references", () => {
  assert.doesNotMatch(README, /\bty-\d+/i);
  assert.doesNotMatch(README, /tyfarrington01\//i);
  assert.doesNotMatch(README, /\bLinear\b/);
});
