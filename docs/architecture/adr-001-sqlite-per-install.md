# ADR-001: SQLite per install instead of a PostgreSQL server

- **Status:** Accepted (2026-10-28, by the project owner)
- **Scope:** desktop packaging feasibility
- **Supersedes:** "Postgres as the single source of truth, pgvector installed natively" (original
  architecture, the original MVP plan)

## Context

The app ran on a natively installed PostgreSQL 17 with pgvector compiled from source (Visual
Studio Build Tools, superuser setup, a role and two databases). That works on the owner's PC but
not for anyone else:

- **Desktop app.** Every user would need a database server, or the app would have to bundle and
  supervise one: a process, a port, a superuser, upgrades and crash recovery for each install.
- **The owner doesn't want to host anything.** Running a shared server and database would put the
  load and the attack surface on them.
- **The data is small and mostly read-only.** It covers 188 Pokémon, 551 graph entities, one
  384-dimension vector per Pokémon and about 1.7 MB in total. Only chats and settings are
  written, by one user.

The goal is no dependencies on the owner's device or database for anyone who uses the app.

## Decision

Each install keeps its data in **two SQLite files**. There is one code path for development, tests
and the desktop app, with no Postgres branch.

| File | Holds | Written by | At runtime |
|---|---|---|---|
| `reference.db` | Pokémon facts, the type chart, media URLs, semantic documents, embeddings, the FTS5 keyword index | `python -m app.ingest`, which builds a new file next to the old one and swaps it in only when complete | Attached **read-only** (`mode=ro`) as schema `ref` |
| `user.db` | Conversations, messages, tool calls, settings | The app | Read-write. Alembic migrations, with an online backup before every upgrade (newest 5 kept) |

- **Vectors** are float32 blobs. Meaning search is an exact cosine scan in NumPy, which is
  instant for 188 rows.
- **Keyword search** uses SQLite FTS5 (porter tokenizer, BM25), fused with the meaning ranking
  exactly as before (reciprocal rank fusion, keywords at half weight).
- **Transactions** follow the pysqlite recipe: `isolation_level=None` plus an explicit `BEGIN`.
  `foreign_keys` is on, with a busy timeout.
- The graph cache key is the reference file's identity plus a "this session wrote" check, in
  place of Postgres transaction ids.

## Alternatives considered

| Option | Why not |
|---|---|
| Keep PostgreSQL, user installs it | Needs a manual server install with a superuser and a C build for pgvector. Not acceptable for other users. |
| Bundle PostgreSQL in the desktop app | Tried in the desktop packaging proof of concept. It worked, but added a second supervised process, a port and a data directory to repair after crashes. It also roughly doubled what can go wrong per install, to serve 1.7 MB of data. |
| Hosted Postgres (Supabase, Neon…) | The owner would host and pay for a shared database: the load and attack surface they want to avoid. It's also an MVP non-goal. |
| SQLite plus a vector extension (sqlite-vec) | A native extension to ship and load for every platform. An exact scan in NumPy is simpler and fast enough at this size. |
| Postgres for dev, SQLite for desktop | Two code paths whose behaviour drifts apart. Rejected by the owner ("no duplicate"). |

## Consequences

- **Good:**
  - Setup is `uv sync` plus `python -m app.ingest`, with nothing to install as administrator.
  - Facts can't be changed at runtime, because the file is opened read-only.
  - Chats survive a data rebuild, because they're in a different file.
  - Tests run on throwaway temp files.
- **Verified before switching (2026-10-28):**
  - 663 of 663 recorded API answers are identical between Postgres and SQLite (`backend/tools/parity.py`).
  - The 46 retrieval eval cases pass, and 166 backend tests pass.
  - Two fixes came out of the parity check. Damage ties in counter suggestions now break
    alphabetically by move (Postgres row order had decided them before). Four Pokémon's media
    URLs were restored after a re-ingest.
- **Keyword regression, fixed 2026-10-29:**
  - Under SQLite's BM25, "psychic spoon bender" lost the Abra line to Pokémon that are only
    *weak to* Psychic. Postgres had found it partly by luck, breaking score ties by Pokédex number.
  - The keyword index now has two weighted columns: identity (name, species, type, at 2×) and
    the rest. Abra and Kadabra are back in the top 5, and the "weak to" noise (Weedle, Machamp)
    is gone.
  - On the 18 recorded queries, 76 of 90 top-5 results match Postgres. The rest are mostly
    fifth-place swaps.
  - The stored embeddings were re-checked against a fresh run of the model: identical (cosine
    1.000000 for all 188), and the meaning ranking matches pgvector.
- **Data not migrated:** the 8 conversations in the old `pokemon_kb` database. By the owner's
  choice they are backed up (`pg_dump`) before that database is dropped, and the app starts
  with fresh history. Settings are re-entered in the Models & evals panel.
- **Limits:**
  - One writer at a time, which suits a single-user desktop app.
  - Moving to multi-user hosting later would mean revisiting this decision. Nothing here
    prevents it: the schema is still explicit SQLAlchemy models.
