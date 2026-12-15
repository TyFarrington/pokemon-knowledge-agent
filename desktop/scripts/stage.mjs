// Assemble desktop/resources/: everything the packaged app runs besides Electron itself.
//
//   node scripts/stage.mjs [--only=frontend,python,backend,data]
//
// frontend  static export of the Next.js app, its API pointed at app://pokebot/api
// python    a relocatable CPython (uv's standalone build) with the backend's locked dependencies
// backend   backend source, user.db migrations, eval cases, the embedding model, the 3D models
// data      reference.db: the Pokémon facts and semantic index (never chats or settings)
//
// Needs: uv, pnpm, and backend/.data/reference.db built by `uv run python -m app.ingest`.
import { execFileSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, readFileSync, readdirSync, realpathSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";

const DESKTOP = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const REPO = resolve(DESKTOP, "..");
const OUT = join(DESKTOP, "resources");
const PYTHON_VERSION = "3.13";
// Build on the platform you're building for: Windows makes the installer, macOS the .app.
const WINDOWS = process.platform === "win32";
const pythonIn = (root) => (WINDOWS ? join(root, "python.exe") : join(root, "bin", "python3"));

/** macOS: uv writes its own install path into Python's build settings (_sysconfigdata*.py and
 * _sysconfig_vars*.json). Put back python-build-standalone's neutral "/install": Python finds
 * its real home when it starts, and these settings only matter for compiling C extensions. */
function neutralisePrefix(dir, prefix) {
  for (const name of readdirSync(dir)) {
    if (!name.startsWith("_sysconfig")) continue;
    const file = join(dir, name);
    const text = readFileSync(file, "utf8");
    if (text.includes(prefix)) writeFileSync(file, text.replaceAll(prefix, "/install"));
  }
}

const only = process.argv.find((a) => a.startsWith("--only="))?.slice(7).split(",");
const wanted = (part) => !only || only.includes(part);

function run(cmd, args, opts = {}) {
  console.log(`> ${cmd} ${args.join(" ")}`);
  return execFileSync(cmd, args, { stdio: ["ignore", "pipe", "inherit"], encoding: "utf8", shell: false, ...opts });
}

function fresh(dir) {
  rmSync(dir, { recursive: true, force: true });
  mkdirSync(dir, { recursive: true });
  return dir;
}

const noPycache = (src) => !src.includes("__pycache__");
// The real-world validation harness is a developer QA tool (it drives a local model and
// writes study files); it isn't part of the app, so it never goes in the installer.
const devOnly = /[\\/]evals[\\/]realworld([\\/]|$)/;
const shipped = (src) => noPycache(src) && !devOnly.test(src);
// The embedding model's Hugging Face cache: where links are allowed (macOS, say), its snapshot files
// are links, by absolute path, into blobs/. The backend copy follows them and leaves blobs/ out; the
// model loads from snapshots/.
const hfBlobs = /[\\/]\.cache[\\/]embeddings[\\/](.+[\\/])?blobs([\\/]|$)/;

function sizeOf(dir) {
  let total = 0;
  for (const entry of readdirSync(dir, { withFileTypes: true, recursive: true })) {
    if (entry.isFile()) total += statSync(join(entry.parentPath, entry.name)).size;
  }
  return total;
}

function report(part) {
  console.log(`  ${part}: ${(sizeOf(join(OUT, part)) / 2 ** 20).toFixed(1)} MB`);
}

if (wanted("frontend")) {
  const frontend = join(REPO, "frontend");
  run("pnpm", ["build"], {
    cwd: frontend,
    shell: true, // pnpm is a .cmd shim on Windows
    stdio: "inherit",
    env: { ...process.env, PKA_DESKTOP_EXPORT: "1", NEXT_PUBLIC_PKA_DESKTOP: "1", NEXT_PUBLIC_API_URL: "app://pokebot/api" },
  });
  // A static export has no proxy to hide /dev/* (frontend/src/proxy.ts), so leave those pages out.
  const exported = join(frontend, ".next-desktop");
  cpSync(exported, fresh(join(OUT, "frontend")), {
    recursive: true,
    filter: (src) => !/^[\\/]dev([\\/.]|$)/.test(src.slice(exported.length)),
  });
  report("frontend");
}

if (wanted("python")) {
  // uv's standalone CPython runs from any folder; a python.org install or a venv doesn't.
  // uv answers with a version link (cpython-3.13-...); copy the real install it points to: the
  // folder holding python.exe on Windows, the parent of bin/ on macOS.
  const found = realpathSync(run("uv", ["python", "find", "--managed-python", PYTHON_VERSION]).trim());
  const base = WINDOWS ? dirname(found) : dirname(dirname(found));
  const dest = fresh(join(OUT, "python"));
  // tkinter (the Tk GUI toolkit) is never used: its Python code, Tcl/Tk and DLLs stay out.
  const skip =
    /[\\/]((Lib|lib[\\/]python3\.\d+)[\\/](test|idlelib|tkinter|turtledemo|ensurepip)|tcl|include|libs|DLLs[\\/](_tkinter\.pyd|tcl\d+t\.dll|tk\d+t\.dll))([\\/]|$)/;
  cpSync(base, dest, {
    recursive: true,
    verbatimSymlinks: true, // macOS: copied as links, then removed below
    filter: (src) => noPycache(src) && !skip.test(src.slice(base.length)),
  });
  const requirements = join(OUT, "requirements.txt");
  run("uv", ["export", "--frozen", "--no-dev", "--no-hashes", "--no-emit-project", "-o", requirements], {
    cwd: join(REPO, "backend"),
  });
  run("uv", [
    "pip", "install", "--python", pythonIn(dest), "--break-system-packages",
    "--link-mode", "copy", "-r", requirements,
  ], { stdio: "inherit" });
  rmSync(requirements);
  // Console-script launchers hard-code this machine's Python path: they'd leak it and wouldn't
  // run anywhere else. The app starts Python with `python -m`, so it never uses them. Windows keeps
  // them in Scripts/; macOS puts them in bin/ next to the interpreter, which stays.
  if (WINDOWS) rmSync(join(dest, "Scripts"), { recursive: true, force: true });
  else {
    for (const name of readdirSync(join(dest, "bin"))) {
      if (!/^python3(\.\d+)?$/.test(name)) rmSync(join(dest, "bin", name), { recursive: true, force: true });
    }
    // No symbolic links may ship: packaging rewrites a relative link as an absolute path on this
    // machine, so on any other Mac bin/python3 would point nowhere (and codesign --strict refuses
    // it). The interpreter itself becomes bin/python3; the man pages (share/) aren't needed.
    rmSync(join(dest, "bin", "python3"));
    renameSync(join(dest, "bin", `python${PYTHON_VERSION}`), join(dest, "bin", "python3"));
    rmSync(join(dest, "share"), { recursive: true, force: true });
    // Build-time configuration (for compiling C extensions, which the app never does); uv writes
    // this machine's install path into it.
    for (const part of ["lib/pkgconfig", `lib/python${PYTHON_VERSION}/config-${PYTHON_VERSION}-darwin`]) {
      rmSync(join(dest, part), { recursive: true, force: true });
    }
    const links = readdirSync(dest, { withFileTypes: true, recursive: true }).filter((e) => e.isSymbolicLink());
    if (links.length) throw new Error(`Symbolic links in the bundled Python: ${links.map((e) => join(e.parentPath, e.name)).join(", ")}`);
    neutralisePrefix(join(dest, "lib", `python${PYTHON_VERSION}`), base);
    // uv also writes its install path into libpython's own install name. bin/python3 doesn't link
    // it, so put back the neutral name, then re-sign ad hoc: Apple Silicon won't load an edited,
    // unsigned library.
    const libpython = join(dest, "lib", `libpython${PYTHON_VERSION}.dylib`);
    run("install_name_tool", ["-id", `/install/lib/libpython${PYTHON_VERSION}.dylib`, libpython]);
    run("codesign", ["--force", "--sign", "-", libpython]);
  }
  // Bytecode records the path it was compiled at; strip it so no build-machine path ships. -f: the
  // modules Python imported while staging already have bytecode, written with the full path.
  const lib = WINDOWS ? join(dest, "Lib") : join(dest, "lib", `python${PYTHON_VERSION}`);
  run(pythonIn(dest), ["-m", "compileall", "-q", "-f", "-s", dest, lib], { stdio: "inherit" });
  report("python");
}

if (wanted("backend")) {
  const src = join(REPO, "backend");
  const dest = fresh(join(OUT, "backend"));
  for (const part of ["app", "alembic", "alembic.ini", "evals", "assets", ".cache/embeddings", ".cache/pokemon3d/posed"]) {
    cpSync(join(src, part), join(dest, part), {
      recursive: true,
      dereference: true,
      filter: (path) => shipped(path) && !hfBlobs.test(path),
    });
  }
  run(pythonIn(join(OUT, "python")), ["-m", "compileall", "-q", "-s", dest, join(dest, "app"), join(dest, "evals"), join(dest, "alembic")], { stdio: "inherit" });
  report("backend");
}

if (wanted("data")) {
  // Shipped read-only; the app attaches it, so nothing at runtime can change a Pokémon fact.
  const source = join(REPO, "backend", ".data", "reference.db");
  if (!existsSync(source)) throw new Error("No reference.db: run `uv run python -m app.ingest` in backend/");
  const counts = run("uv", ["run", "python", "-c", [
    "import sqlite3, sys",
    "c = sqlite3.connect(f'file:{sys.argv[1]}?mode=ro', uri=True)",
    "print(*(c.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in ('pokemon', 'pokemon_embeddings', 'pokemon_documents_fts')))",
  ].join("; "), source], { cwd: join(REPO, "backend") }).trim().split(" ").map(Number);
  if (!counts[0] || counts.some((n) => n !== counts[0])) {
    throw new Error(`reference.db is incomplete (pokemon, embeddings, keywords: ${counts}): run app.ingest`);
  }
  cpSync(source, join(fresh(join(OUT, "data")), "reference.db"));
  report("data");
}

// Last, always: no symbolic links. One that points outside the app breaks its signature, and its
// target can name this machine's user folder, which the path scan below (files only) doesn't see.
const stagedLinks = readdirSync(OUT, { withFileTypes: true, recursive: true }).filter((e) => e.isSymbolicLink());
if (stagedLinks.length) {
  throw new Error(`Symbolic links in resources/ (${stagedLinks.length}):\n  ${stagedLinks.slice(0, 20).map((e) => join(e.parentPath, e.name)).join("\n  ")}`);
}
console.log("  link scan: no symbolic links");

// Then: nothing that could hold the owner's secrets ships. Fails the stage on any env file
// or a real-key-shaped string (the shapes .githooks/pre-commit blocks; the AWS and PEM shapes are
// left out, since library docs ship well-known placeholders like AKIAIOSFODNN7EXAMPLE).
const KEY_SHAPES = /sk-ant-[A-Za-z0-9_-]{20,}|sk-proj-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9]{40,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|hf_[A-Za-z0-9]{30,}/;
const NOT_TEXT = /\.(glb|onnx|wasm|png|webp|jpe?g|gif|ico|icns|dll|pyd|exe|lib|so|dylib|bin|zip|whl|ttf|woff2?)$/i;
const leaks = [];
for (const entry of readdirSync(OUT, { withFileTypes: true, recursive: true })) {
  if (!entry.isFile()) continue;
  const file = join(entry.parentPath, entry.name);
  if (/^\.env/i.test(entry.name)) leaks.push(`${file} (an env file)`);
  else if (!NOT_TEXT.test(entry.name) && KEY_SHAPES.test(readFileSync(file, "latin1"))) leaks.push(`${file} (key-shaped text)`);
}
if (leaks.length) throw new Error(`Refusing to stage possible secrets:\n  ${leaks.join("\n  ")}`);
console.log("  secret scan: no env files or key-shaped strings");

// The installer runs on other people's computers: nothing in it may name this machine's user
// folder (a personal name, and a path that doesn't exist there). Checks every file, binaries too.
const home = homedir();
const needles = [home, home.replaceAll("\\", "/"), home.replaceAll("\\", "\\\\")].map((s) => Buffer.from(s.toLowerCase()));
const pathLeaks = [];
for (const entry of readdirSync(OUT, { withFileTypes: true, recursive: true })) {
  if (!entry.isFile()) continue;
  const file = join(entry.parentPath, entry.name);
  const body = Buffer.from(readFileSync(file, "latin1").toLowerCase(), "latin1");
  if (needles.some((n) => body.includes(n))) pathLeaks.push(file);
}
if (pathLeaks.length) {
  throw new Error(`Refusing to stage files that contain this machine's home folder (${pathLeaks.length}):\n  ${pathLeaks.slice(0, 20).join("\n  ")}`);
}
console.log("  path scan: no build-machine user folder in any file");
