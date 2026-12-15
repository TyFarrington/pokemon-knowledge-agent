# ADR-002: Desktop app (Windows and macOS) with Electron and a bundled Python backend

- **Status:** Accepted. Installers ship for Windows (Squirrel) and macOS on Apple Silicon (`.dmg`). Both are self-signed, not signed by a trusted certificate authority.
- **Scope:** feasibility spike; desktop security and hardening; window design
- **Depends on:** [ADR-001](adr-001-sqlite-per-install.md) (no database server to ship)

## Context

The app should install and run on Windows or an Apple Silicon Mac without Python, Node, a database or the owner's
servers. It has to keep the security properties of the web app: API keys in the OS credential
store, a backend nobody else on the network can reach, and facts read-only. It should also
apply Electron's security checklist. "Secure" may only be claimed for controls that were
actually tested.

## Decision

- **Shell:** Electron 45 with Electron Forge 8. Forge was named in the packaging brief.
  - `make` produces a Squirrel per-user installer and a zip on Windows, and a `.dmg` on macOS
    (Apple Silicon).
  - Both are self-signed: Windows and macOS warn on first run (see the README's Limitations).
- **Frontend:**
  - The Next.js app is built as a static export (`PKA_DESKTOP_EXPORT=1`, into `.next-desktop/`).
  - It is served from a custom `app://pokebot` protocol, not `file://` and not a local web server.
  - The web dev build is unchanged.
- **Backend:**
  - A relocatable CPython 3.13 (uv's standalone build) with the locked dependencies, the backend
    source, the embedding model, the 3D models and `reference.db`.
  - `desktop/scripts/stage.mjs` assembles all of these into `desktop/resources/`.
  - Electron starts the backend on a random loopback port with:
    - a per-launch random token;
    - an environment allowlist;
    - `REFERENCE_DB` (the shipped file, read-only);
    - `USER_DB` (in the user's app-data folder).
  - `app://pokebot/api/*` is proxied to the backend and the token header is added there, so the
    page never sees the token.
  - A stdin watchdog makes the backend exit within about 1 s if Electron dies.
- **Window:** a hidden title bar with Windows' own window controls (`titleBarOverlay`). The nav
  works as the title bar, so the page needs no preload and no IPC.

## Security controls (Electron checklist), as tested on 2026-10-28

| Control | How | Tested |
|---|---|---|
| Sandbox, context isolation, no Node in the page | `sandbox`, `contextIsolation`, `nodeIntegration: false`, no preload | `require`/`process` absent in the page |
| Content Security Policy | Hash-based CSP on every `app://` response (plus `'wasm-unsafe-eval'` for the 3D decoder) | `eval` blocked, no errors on any tab |
| Navigation and new windows | Only `app://pokebot`; https links open in the browser; webviews blocked | `file://` and other origins refused |
| Permissions | All denied except clipboard write | Configured; not separately tested yet |
| Local backend access | Loopback only, random port, constant-time token check | A request without the token gets 401 |
| Fuses | RunAsNode, NODE_OPTIONS and `--inspect` off; cookie encryption; asar integrity; only load the app from asar | Configured in `forge.config.js`. Not yet checked on a packaged build. |
| API keys | Stay in Windows Credential Manager or macOS Keychain (`keyring`), as in the web app | Unchanged code path |
| No `.env` or keys in the build | The desktop backend never reads a `.env` file. `app.asar` packs only an allowlist (`src/`, `package.json`, dependencies). `pnpm stage` fails on any env file or real-key-shaped string in the bundle. | Test for the backend; allowlist checked on sample paths; scan run on the real bundle (clean) and on planted leaks (caught) |
| Single instance | Second launch focuses the first window | Configured; not separately tested yet |

**Not done yet:**
- trusted code signing and notarization (needs a paid certificate; builds are self-signed for now);
- auto-update channel;
- a dependency vulnerability audit (high-severity transitive advisories under `shadcn`);
- a software bill of materials;
- checking the fuses on a packaged build.

## Measurements (run from source, 2026-10-28)

- **Startup:** about 20.7 s cold and 7.5 s warm, until the first page is ready.
- **Memory:**
  - Electron processes: about 627 MB working set.
  - Backend: about 277 MB working set and 738 MB private.
- **Unpacked size:** about 1.07 GB before compression.

  | Part | Size |
  |---|---|
  | Python and dependencies | 476 MB |
  | Backend (including the embedding model and 3D models) | 234 MB |
  | Electron runtime | 357 MB |
  | Frontend | 4.3 MB |
  | `reference.db` | 1.7 MB |

- **Installer size:** not measured here; see the release page for the current download sizes.

## Alternatives considered

| Option | Trade-off |
|---|---|
| **electron-builder** instead of Forge | More built in (NSIS installer, auto-update), but a larger configuration surface. Either can produce the same app; switching later only touches `desktop/`. |
| **Tauri** (system WebView2 + Rust) | Saves about 350 MB of runtime, but the 476 MB Python backend still has to ship. Adds a Rust toolchain and a different security model to learn. |
| **Freeze the backend** (PyInstaller/Nuitka) instead of a bundled interpreter | Possibly smaller and fewer files, but slower to build. Native-library packaging (onnxruntime, numpy) is often fragile, and harder to inspect. |
| **Web app only** (no install) | Needs hosting, which [ADR-001](adr-001-sqlite-per-install.md) rules out. |

## Still open

1. Fix the keyword-search regression (ADR-001).
2. Make ingestion's 3D-model step reproducible, so every build ships identical models.
3. Reduce the bundle and backend memory: drop unused dependencies from the Python bundle and
   load heavy libraries lazily.
