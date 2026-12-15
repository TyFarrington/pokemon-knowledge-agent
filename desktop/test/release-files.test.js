// node --test  (Node's built-in runner; no dependencies).
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");

const CERTS = ["pokebot-self-signed.cer", "pokebot-self-signed-mac.cer"];

async function fixture({ exe = true, dmg = true } = {}) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "release-files-"));
  const outDir = path.join(root, "out");
  const signingDir = path.join(root, "signing");
  const destDir = path.join(root, "release");
  await fs.mkdir(path.join(outDir, "make", "x"), { recursive: true });
  await fs.mkdir(path.join(outDir, "make", "y"), { recursive: true });
  await fs.mkdir(signingDir);
  if (exe) await fs.writeFile(path.join(outDir, "make", "x", "PokebotSetup.exe"), "a");
  if (dmg) await fs.writeFile(path.join(outDir, "make", "y", "Pokebot-1.0.0-arm64.dmg"), "b");
  for (const cer of CERTS) await fs.writeFile(path.join(signingDir, cer), cer);
  return { root, outDir, signingDir, destDir };
}

async function collect(opts) {
  const { collectReleaseFiles } = await import("../scripts/release-files.mjs");
  const f = await fixture(opts);
  try {
    return { f, written: await collectReleaseFiles(f.outDir, f.destDir, f.signingDir) };
  } catch (err) {
    await fs.rm(f.root, { recursive: true, force: true });
    throw err;
  }
}

test("writes fixed names and sums", async () => {
  const { f, written } = await collect();
  try {
    assert.deepEqual(written, ["Pokebot.dmg", "PokebotSetup.exe", "SHA256SUMS.txt", ...[...CERTS].reverse()]);
    const sums = await fs.readFile(path.join(f.destDir, "SHA256SUMS.txt"), "utf8");
    assert.ok(sums.includes("ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb  PokebotSetup.exe"));
    assert.ok(sums.includes("3e23e8160039594a33894f6564e1b1348bbd7a0088d42c4acb73eeaed59c009d  Pokebot.dmg"));
    assert.equal(await fs.readFile(path.join(f.destDir, "PokebotSetup.exe"), "utf8"), "a");
  } finally {
    await fs.rm(f.root, { recursive: true, force: true });
  }
});

test("throws when no installer", async () => {
  await assert.rejects(collect({ exe: false, dmg: false }), /no installer found in /);
});

test("windows only", async (t) => {
  const log = t.mock.method(console, "warn", () => {});
  const { f, written } = await collect({ dmg: false });
  try {
    assert.ok(!written.includes("Pokebot.dmg"));
    const sums = (await fs.readFile(path.join(f.destDir, "SHA256SUMS.txt"), "utf8")).trim().split("\n");
    assert.equal(sums.length, 1);
    assert.deepEqual(log.mock.calls.map((c) => c.arguments[0]), ["missing: Pokebot.dmg"]);
  } finally {
    await fs.rm(f.root, { recursive: true, force: true });
  }
});
