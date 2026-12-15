# Pokébot (Pokémon Knowledge Agent)

<p align="center">
  <img src="docs/assets/screenshots/chat-start.jpg" width="900"
       alt="Pokébot's chat tab with suggested questions, and the Models & evals panel open showing the chat model, the local embedding model and the evaluator score">
</p>

<p align="center">
  <a href="https://github.com/TyFarrington/pokemon-knowledge-agent/releases/latest/download/PokebotSetup.exe"><img src="https://img.shields.io/badge/Download-Windows%20installer-0078D6?style=for-the-badge" alt="Download for Windows"></a>
  <a href="https://github.com/TyFarrington/pokemon-knowledge-agent/releases/latest/download/Pokebot.dmg"><img src="https://img.shields.io/badge/Download-macOS%20(Apple%20Silicon)-555555?style=for-the-badge" alt="Download for macOS (Apple Silicon)"></a>
</p>

<p align="center"><a href="https://github.com/TyFarrington/pokemon-knowledge-agent/releases/latest">All downloads and release notes</a></p>

**Quick install**

- **Windows:** run `PokebotSetup.exe`. If SmartScreen appears, click **More info**, then **Run anyway**.
- **macOS (Apple Silicon):** open `Pokebot.dmg`, drag Pokébot to Applications and open it once.
  macOS blocks it, often with no message: the icon bounces, "Verifying…" can last a minute, and
  then it stops responding. Force-quit it (**⌥⌘Esc**), then go to **System Settings → Privacy &
  Security**, click **Open Anyway** and then **Open**. See [First launch on macOS](#first-launch-on-macos).

The builds are self-signed, not notarized (see [Limitations](#limitations)), so both systems
block the first launch until you allow it.

Pokébot is a desktop app with one tool-calling LLM agent that answers questions about the 188
Pokémon of Gen 1 and their evolution families. The Pokémon part is the test bed. The point of the
project is practice building an AI application you could trust on your own machine: grounded
answers, no surprise costs, and careful handling of keys and downloads.

## What I considered building this

A chatbot is easy to build. Making one you'd trust takes more thought. These are the principles I
held myself to:

- **Answers come from data, not the model's memory.** Every fact is looked up in a local
  database, and an optional built-in checker flags claims that don't match it
  ([how it works](docs/evaluator.md)).
- **No surprise costs.** Paid models are opt-in: you add your own key and choose which models to
  turn on. Every request has time, size and rate limits.
- **Keys stay in your OS's secure storage.** They never land in files, logs or the page.
- **Nothing leaves your machine** except requests to the model provider you choose, plus public
  Pokémon media: sprites, cries and battle backgrounds load from public sites.
- **A locked-down desktop shell, signed builds and checksums**, so a tampered copy is detectable.
- **Security checks run on every change:** secret scanning and dependency audits in CI. The
  [security model](docs/security/threat-model.md) lists the controls and the risks that remain.
- **Honest limits.** See [Limitations](#limitations).

## Feature tour

**Chat.** Ask a question; the agent looks the answer up with its tools and says how many lookups
it made. Provider keys are entered once in the **Models & evals** panel.

<img src="docs/assets/screenshots/models-and-keys.jpg" width="900"
     alt="A chat answer about Omastar's Special Attack and Grass weakness, next to the Model providers panel showing Anthropic connected with a masked API key and a list of models to enable">

**Evaluator.** Optional and off by default. It scores answers locally for correctness,
grounding, contradictions and coverage, and plots them over time. It is experimental; see
[Limitations](#limitations).

<img src="docs/assets/screenshots/evaluator-dashboard.jpg" width="900"
     alt="A chat answer about Dragonite's weaknesses, next to the evaluator dashboard showing a composite accuracy score, correctness, grounding, contradictions, coverage and an accuracy-over-time chart">

**Pokédex.** A searchable, filterable list with an animated 3D model per Pokémon, base stats,
type matchups, the evolution family and abilities.

<table>
  <tr>
    <td><img src="docs/assets/screenshots/pokedex-dragonite.jpg" width="440"
             alt="Pokédex entry for Dragonite: 3D model, base stats, the damage it takes from each type, and its evolution family"></td>
    <td><img src="docs/assets/screenshots/pokedex-bulbasaur.jpg" width="440"
             alt="Pokédex entry for Bulbasaur: 3D model, base stats, type matchups, evolution family and the Overgrow ability"></td>
  </tr>
</table>

**Battle.** A seeded 1v1 simulator on the same data: pick two Pokémon, their level, training,
AI and moves, then watch the fight or run it many times for a win rate.

<img src="docs/assets/screenshots/battle-setup.jpg" width="900"
     alt="Battle setup with Flareon in the red corner and Bulbasaur in the blue corner, their moves and stats at level 50, and a Fight button between the 3D models">

**Knowledge graph.** 551 entities and their relationships, built from the database on request.
Four arrangements: Network, Type wheel, Stat map and Families, with lenses, filters and a path
finder.

<table>
  <tr>
    <td><img src="docs/assets/screenshots/graph-network.jpg" width="440"
             alt="Network arrangement of the knowledge graph with type territories, and the lens toggles on the left"></td>
    <td><img src="docs/assets/screenshots/graph-type-wheel.jpg" width="440"
             alt="Type wheel arrangement with Flareon selected next to the Fire type symbol, and its detail card"></td>
  </tr>
  <tr>
    <td><img src="docs/assets/screenshots/graph-families-by-type.jpg" width="440"
             alt="Families arrangement: evolution trees grouped by type, with type, stat, rarity and evolution-stage filters"></td>
    <td><img src="docs/assets/screenshots/graph-families-focus.jpg" width="440"
             alt="Families arrangement focused on Eevee evolving into Flareon, with Flareon's detail card"></td>
  </tr>
</table>

## Install

Use the buttons and quick steps at the top of this page. Below, you can check your download
against its checksum and signature.

### First launch on macOS

Apple only lets an app open without asking if it has been notarized, which needs a paid Apple
developer account. This build isn't, so on first launch macOS checks it, blocks it and waits for
you to allow it. On macOS 26 that can look like a hang rather than a warning:

1. Drag Pokébot from `Pokebot.dmg` to **Applications**, then open it from Applications **once**.
2. Wait. "Verifying…" can take up to a minute while macOS checks with Apple. You may see a
   "Pokebot Not Opened" message (click **Done**), or nothing at all: the icon bounces, stops,
   and the app shows as not responding.
3. If it isn't responding, force-quit it: **⌥⌘Esc**, select Pokebot, **Force Quit**. Don't open
   it again while it's frozen; macOS just brings back the frozen copy.
4. Open **System Settings → Privacy & Security** (quit and reopen Settings if it was already
   open, since it doesn't refresh). Under **Security**, click **Open Anyway** next to Pokebot, enter
   your password, then click **Open**.

After that it opens normally. Keep a single copy, in Applications: macOS allows each copy
separately, and a second one (say, still inside the disk image or on the Desktop) can be the one
that opens.

<details>
<summary>Verify your download (optional)</summary>

Each release includes `SHA256SUMS.txt`. Compare your file's hash with the line for it:

```powershell
Get-FileHash .\PokebotSetup.exe -Algorithm SHA256
```

```bash
shasum -a 256 Pokebot.dmg
```

A matching checksum shows the file wasn't corrupted or swapped after it was listed. It doesn't
replace a signature, and it comes from the same release page as the file.

The public signing certificates are published as release assets: `pokebot-self-signed.cer`
(Windows) and `pokebot-self-signed-mac.cer` (macOS). Import or inspect them, then check the
signature:

- **Windows:** run `desktop/scripts/verify-signature.ps1` from this repository on the installer
  or the installed app folder:

  ```powershell
  powershell -ExecutionPolicy Bypass -File desktop\scripts\verify-signature.ps1 -Path .\PokebotSetup.exe
  ```

  It reports any file whose signature no longer matches its contents, or that was signed by a
  different certificate. Windows will still say the root isn't trusted; that's expected.
- **macOS:** after copying the app to Applications, run
  `codesign --verify --deep --strict --verbose=2 /Applications/Pokebot.app`.

A valid self-signature shows the file was signed by whoever holds this project's key. It doesn't
show that anyone else vouched for that key.

</details>

## Getting a model

Pokébot needs a chat model. Pick one in **Models & evals → Model providers**:

- **LM Studio (local, free).** Start the server in LM Studio's **Developer** tab (default
  `http://localhost:1234`) and load a model marked for **tool use**; the agent works by calling
  database tools, so models without it often can't look anything up. The default server is
  already listed: switch on the models you want. You can add servers on other machines, each with
  an optional key. With a local model, nothing leaves your machine.
- **Anthropic or OpenAI API key.** Paste the key in the panel. It is stored in the OS credential
  store, and saving checks it by listing your models, which costs no tokens. Chat requests are
  billed to your account by the provider.

Semantic search always runs locally (BAAI/bge-small-en-v1.5 on the CPU) and needs no key.

## Architecture

```mermaid
flowchart LR
  UI["Next.js<br/>chat + knowledge graph"] -- "chat stream / REST" --> API["FastAPI"]
  API --> Agent["Agent loop<br/>(LiteLLM)"]
  Agent -- "tool calls" --> Tools["13 tools"]
  Tools --> Structured["Structured retrieval"]
  Tools --> Graph["Graph retrieval<br/>(derived from FKs)"]
  Tools --> Semantic["Semantic search"]
  Structured --> REF[("reference.db (SQLite)<br/>single source of truth, read-only")]
  Graph --> REF
  Semantic --> REF
  Ingest["Ingestion<br/>(PokéAPI, cached)"] --> REF
  API --> USER[("user.db (SQLite)<br/>chats, settings")]
```

- **The database owns the truth.** Each install has two SQLite files and no database server
  ([ADR-001](docs/architecture/adr-001-sqlite-per-install.md)). `reference.db` holds the Pokémon
  facts and the semantic index and is read-only; `user.db` holds chats and settings.
- **The graph is derived, not stored.** Nodes and edges are built from foreign keys on request.
- **Vector search only discovers.** Semantic hits are candidate IDs that get re-read from the
  relational tables. Distance is never shown as confidence.
- **Desktop packaging.** Electron wraps the static frontend and the bundled Python backend
  ([ADR-002](docs/architecture/adr-002-desktop-packaging.md)).

## Source and contributions

The source is published for reference. I'm not accepting pull requests right now; bug reports are
welcome as issues.

## Limitations

- **Self-signed, not trusted, not notarized.** Windows warns on first run. macOS blocks the
  first launch, sometimes with no message and a frozen app, until you allow it in Privacy &
  Security ([steps](#first-launch-on-macos)).
- **The evaluator errs on the side of caution, and still misreads some formatting.** In testing it
  caught every planted false fact (720 of 720, in four answer formats) with no false alarms. On
  real model answers, the mistakes found so far all go the cautious way: it flags a correct
  claim, or leaves a claim unchecked, rather than passing a wrong one. In a 12-question live run
  with Claude Sonnet 5.5 (2026-12-09) it checked 29% of the claims, and all 10 of its flags
  turned out to be false alarms, caused by formatting it doesn't read yet:
  1. rows in a Markdown table are attributed to the conversation's main Pokémon;
  2. "Sp. Atk" / "Sp. Def" are read as Attack / Defense;
  3. bold markers and table pipes leak into claims, which then can't be parsed;
  4. the dashboard doesn't refresh after new scores until a filter changes.
- **Scope:** only Gen 1 and their evolution families.
- **Model dependence:** answer quality depends on the model you choose.
- **macOS:** Apple Silicon only.
- **Updates:** manual only.
- **Startup:** about 10 s.
- **Signature coverage:** files outside `app.asar` that the OS can't sign aren't covered by
  signatures.

## Future work

- Trusted signing and notarization.
- Auto-update.
- Fixing the four evaluator issues above, then re-validating.
- The optional NLI verifier.
- More generations.
- An Intel Mac build.
- Faster startup (lazy-loading litellm).

## License & notices

The code is under the MIT license ([LICENSE](LICENSE)); third-party notices are in
[NOTICE.md](NOTICE.md). Pokémon names, images, sounds and models are not covered by the MIT
license: they are © Nintendo, Creatures Inc. and GAME FREAK inc., and this is an unofficial fan
project, not affiliated with or endorsed by them.

Sprites, cries and 3D models are loaded at runtime from [PokéAPI sprites](https://github.com/PokeAPI/sprites),
[PokéAPI cries](https://github.com/PokeAPI/cries), the fan-made
[Pokémon 3D API](https://github.com/Pokemon-3D-api) and the
[Pokémon Showdown client](https://github.com/smogon/pokemon-showdown-client); the database
stores only their URLs, and they're never used as facts.
