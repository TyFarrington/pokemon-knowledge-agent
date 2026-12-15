# Security model: what Pokébot protects, and what it doesn't

**Applies to:** Pokébot 1.0.0, the Windows and macOS desktop app, its bundled Python backend and its
two SQLite files.

This is a summary of the controls that are in the code today and the risks that remain. It is not a
claim of absolute security. Each control names the file that implements it, so you can check it.

## How the pieces trust each other

```mermaid
flowchart LR
  subgraph NET["Untrusted: network and web"]
    WEB["Other websites"]
    PROV["Model providers\n(Anthropic, OpenAI)"]
    LMS["LM Studio servers\n(address you type)"]
    MEDIA["Public Pokémon media hosts"]
  end
  subgraph APP["Pokébot (per-user install)"]
    MAIN["Electron main process\napp:// handler + API allowlist"]
    UI["Page (sandboxed renderer)"]
    BE["Python backend\n127.0.0.1, random port"]
    DATA[("reference.db (read-only)\nuser.db, logs, backups")]
  end
  VAULT[("OS credential store")]

  UI -- "allowlisted /api calls" --> MAIN
  MAIN -- "adds per-launch token" --> BE
  BE --> VAULT
  BE --> DATA
  BE -- "HTTPS, your key" --> PROV
  BE -- "optional key" --> LMS
  UI -- "images and audio only" --> MEDIA
  WEB -. "no token: refused" .-> BE
```

## Controls in place

| Area | Control | Where |
|---|---|---|
| Window | `sandbox`, `contextIsolation`, no Node, no preload script, no IPC | `desktop/src/main.js` |
| Window | Loads only `app://pokebot`; navigation locked; new windows denied; external links open in your browser, https only | `desktop/src/main.js` |
| Window | DevTools and the default menu are off in installed builds | `desktop/src/main.js` |
| Window | Electron fuses: no RunAsNode, no `NODE_OPTIONS`, no inspector; app.asar integrity checked; code loads only from app.asar | `desktop/forge.config.js` |
| Page | Content Security Policy with script hashes on every page; `object-src 'none'`, `frame-ancestors 'none'` | `desktop/src/app-protocol.js` |
| API | The page can call only an allowlisted set of backend routes, and never sees the port or the token | `desktop/src/app-protocol.js`, `desktop/src/api-allowlist.json` |
| Backend | Listens on 127.0.0.1 only, on a random port, and checks a new random token on every request before any route runs | `desktop/src/services.js`, `backend/app/desktop_auth.py` |
| Backend | Starts with an allowlisted environment; no `.env` file is read in the desktop app | `desktop/src/services.js`, `backend/app/config.py` |
| Keys | Stored in the OS credential store (Windows Credential Manager, macOS Keychain) and read per request; the app only ever shows whether a key is set | `backend/app/credentials.py` |
| Keys | Provider error messages are scrubbed of keys before they are shown or saved | `backend/app/agent/loop.py` |
| Keys | An LM Studio key is tied to its server address and deleted when the address changes | `backend/app/lm_studio.py` |
| Cost | Time, output-size, retry, rate and concurrency limits on every model call | `backend/app/agent/limits.py` |
| Data | `reference.db` is opened read-only; `user.db` is backed up before each upgrade | `backend/app/db.py`, `backend/app/user_data.py` |
| Data | The answer evaluator is off by default and stores counts and positions, not your text | [`docs/evaluator.md`](../evaluator.md) |
| Model tools | The model gets a fixed set of read-only lookups over `reference.db`; no file, shell or web access | `backend/app/agent/` |
| Builds | Self-signed code signatures: Authenticode with a timestamp on Windows, codesign on macOS (not notarized by Apple). SHA-256 checksums are published with each release | `desktop/forge.config.js`, `desktop/scripts/verify-signature.ps1` |
| Builds | Packaging fails if it finds env files or key-shaped strings | `desktop/scripts/stage.mjs` |
| CI | Secret scanning, blocking dependency audits, SHA-pinned Actions, read-only token | `.github/workflows/ci.yml` |

## Risks that remain

| Risk | Why it is accepted or open |
|---|---|
| **Self-signed builds, not notarized.** Windows and macOS warn on first run. The signature shows a file is unchanged since it was signed by this project's key; it isn't a publicly trusted publisher identity, and Apple hasn't notarized the macOS app. | Accepted for 1.0. Compare the SHA-256 with `SHA256SUMS.txt` from the release. |
| **Other programs running as you** can read your stored keys and the session token. | Accepted. OS credential stores don't protect against code running as the same user; nothing in an app can. |
| **App data is not encrypted** (`user.db`, backups, logs), and chats are kept until you delete them. | Open. Standard per-user folder permissions apply. |
| **Files outside app.asar** (the Python runtime, backend and page files) have no integrity check of their own beyond the installer signature. | Open. Changing them requires write access to your user folder. |
| **No spending cap.** The limits slow down runaway use but don't cap a bill. | Accepted. Set a budget with your model provider. |
| **The LM Studio address can be any host.** | Open. Only you can set it, and the page can reach it only through the allowlisted API. |
| **The session token lasts for the whole session.** | Accepted. It never leaves the machine, is never logged, and works only on 127.0.0.1. |
| **Images and audio load from two public hosts.** | Accepted. No personal data is in those requests. |
| **Python dependencies are installed without hash pinning,** and there's no SBOM yet. | Open. Lockfiles and blocking audits run in CI. |
| **Updates are manual.** | Accepted. There's no auto-updater, so there's no update channel to attack. Download new versions only from this repository's Releases page. |

## Reporting a problem

Please open an issue for anything that doesn't involve a working exploit. For a vulnerability, use
GitHub's **Report a vulnerability** button on the Security tab, so it isn't public before it's fixed.
