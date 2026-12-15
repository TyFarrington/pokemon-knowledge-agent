// Collects the installers `pnpm make` built under fixed names, so release links never change:
//   node scripts/release-files.mjs [destDir=out/release]
// Each platform builds on its own machine, so one installer may be missing; the other is still collected.
import { createHash } from "node:crypto";
import { copyFile, mkdir, readdir, readFile, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

async function newest(makeDir, matches) {
  let entries;
  try {
    entries = await readdir(makeDir, { recursive: true });
  } catch (err) {
    if (err.code === "ENOENT") return null;
    throw err;
  }
  let best = null;
  for (const rel of entries.filter((e) => matches(path.basename(e)))) {
    const file = path.join(makeDir, rel);
    const info = await stat(file);
    if (info.isFile() && (!best || info.mtimeMs > best.mtimeMs)) best = { file, mtimeMs: info.mtimeMs };
  }
  return best?.file ?? null;
}

export async function collectReleaseFiles(outDir, destDir, signingDir) {
  const makeDir = path.join(outDir, "make");
  const installers = [
    ["PokebotSetup.exe", await newest(makeDir, (n) => n === "PokebotSetup.exe")],
    ["Pokebot.dmg", await newest(makeDir, (n) => n.endsWith(".dmg"))],
  ];
  const found = installers.filter(([, src]) => src);
  if (found.length === 0) throw new Error(`no installer found in ${outDir}`);
  for (const [name, src] of installers) if (!src) console.warn(`missing: ${name}`);

  await mkdir(destDir, { recursive: true });
  const names = [];
  const sums = [];
  for (const [name, src] of found) {
    await copyFile(src, path.join(destDir, name));
    sums.push(`${createHash("sha256").update(await readFile(src)).digest("hex")}  ${name}`);
    names.push(name);
  }
  for (const cer of (await readdir(signingDir)).filter((n) => n.endsWith(".cer"))) {
    await copyFile(path.join(signingDir, cer), path.join(destDir, cer));
    names.push(cer);
  }
  sums.sort((a, b) => a.split("  ")[1].localeCompare(b.split("  ")[1]));
  await writeFile(path.join(destDir, "SHA256SUMS.txt"), sums.join("\n") + "\n");
  names.push("SHA256SUMS.txt");
  return names.sort();
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const desktop = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
  const destDir = path.resolve(process.argv[2] ?? path.join(desktop, "out", "release"));
  for (const name of await collectReleaseFiles(path.join(desktop, "out"), destDir, path.join(desktop, "signing"))) {
    console.log(`${destDir}/${name}`);
  }
}
