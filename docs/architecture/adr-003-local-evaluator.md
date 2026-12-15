# ADR-003: Optional local accuracy evaluator with router-level traces

- **Status:** Accepted design. Owner decisions on scope recorded on 2026-10-29 (see
  [Owner decisions](#owner-decisions-2026-10-29)). Implementation in progress.
- **Decision record of origin:** an earlier internal ADR, "Router-instrumented optional local Pokébot accuracy
  evaluator and desktop delivery" (decided 2026-10-28). This file is its versioned copy in the repo,
  adapted to [ADR-001](adr-001-sqlite-per-install.md) (SQLite instead of Postgres).
- **Scope:**
  - This record.
  - Router traces.
  - Storage.
  - Deterministic checks.
  - Local NLI verifier.
  - Retrieval scores.
  - Side-panel analytics.
  - Model install and uninstall.
  - The reviewed golden set (deferred).
- **Supersedes:** the paid LLM-as-judge proposal in an earlier internal proposal, "Model evaluator: research and
  recommendation". **No paid model ever judges, and the evaluator never calls a paid API.**

## Context

Today's evaluator (`backend/evals/`) has 46 cases, each written around one ideal tool, and it
checks two things: was that tool picked, and do expected strings appear in the answer? It tests
tool routing more than accuracy. The owner wants to evaluate how the model *uses* the data: are
the facts in an answer correct, are they grounded in what the tools returned, and did retrieval
find the right evidence?

## Decision

One **native** evaluator in the existing Python backend:

- **No new frameworks:** no Ragas, DeepEval, Phoenix, Langfuse or Inspect AI.
- **No new services or stores:** no new running service and no new vector store.
- **No paid judge.**
- **Off by default.**

It has two layers on one engine, fed by the routers, and shows results in the side panel.

```mermaid
flowchart LR
  subgraph Agent["Agent turn (unchanged behaviour)"]
    LLM["Model router<br/>LiteLLM: Claude / OpenAI / LM Studio"]
    Tools["Tool dispatcher<br/>structured · semantic · graph · battle"]
  end
  LLM -- "model steps" --> Sink
  Tools -- "tool calls + results" --> Sink
  Sink{"Trace sink"}
  Sink -- "evaluator Off" --> Noop["No-op: nothing kept or run"]
  Sink -- "evaluator On" --> Queue["Job queue (user.db)"]
  Queue --> Claims["Claim extraction"]
  Static["Static layer<br/>generated labelled claims ·<br/>tool / graph / battle checks"] --> Claims
  Claims --> Exact["Deterministic checks (final)<br/>vs this turn's tool outputs,<br/>then reference.db / graph / battle"]
  Exact -- "unresolved claims only" --> NLI["Local NLI model<br/>(only if installed and on)"]
  Exact --> Verdicts["Verdicts + method + evidence"]
  NLI -- "confident" --> Verdicts
  NLI -- "below threshold" --> Unres["unresolved"]
  Verdicts --> Store[("user.db")]
  Store --> Panel["Models & evals side panel<br/>(the only evaluator UI)"]
  Manager["Model manager<br/>install · verify · uninstall"] -. "provides weights" .-> NLI
```

### Routers: observe, hand off, never judge

1. **Model router** (`app/agent/loop.py`, LiteLLM). For each model step it records:
   - provider, model and response id;
   - a hash of the system prompt and its version;
   - timing, plus token counts when the provider reports them (never estimated, and never
     assumed comparable across providers);
   - how the step ended.
2. **Tool dispatcher** (`app/agent/tools.py`). For each call it records:
   - tool name, arguments, `ok` and errors;
   - duration and the entities returned;
   - the full result, which is the evidence.
3. **One-way handoff.** When a turn ends, however it ends (answered, error, step limit,
   cancelled), the finished `EvalTrace` goes to a sink:
   - **evaluator Off:** a no-op;
   - **evaluator On:** it saves the trace, queues a job and returns.

   Routers never change tool choice, the answer, the provider, streaming or latency, and never
   wait for the evaluator.
4. **Typed contracts:** `EvalTrace`, `ModelStep`, `ToolStep`, `Claim` and `Verdict`, versioned, with
   stable trace ids.
5. **What is never stored:**
   - credentials;
   - raw provider payloads;
   - provider error messages (only their class name);
   - the prompt (only its hash).

### Dynamic layer: real answers, checked in the background

Triggered automatically for each answer while the evaluator is on, or by "Check this answer" in
the panel. There is one worker with a capped, persistent, cancellable queue that resumes after a
restart. If the queue is full, the answer is marked *not checked*. Chat is never delayed.

1. **Claim extraction.** Split the answer into sentences, bind each to the Pokémon, types, moves
   and abilities it names, and tag its kind:
   - **number:** "Gengar's Speed is 110";
   - **relation:** "weak to Ground", "evolves into Raichu";
   - **category:** "Ghost/Poison type";
   - **free text:** "Gengar lurks in shadows".

   Display forms (Double-Edge / double edge) and rounding (61 vs 61.0) are normalised.
2. **Evidence, kept as two separate questions:**
   - **grounded:** is it in this turn's tool results?
   - **correct:** is it true per `reference.db`, the graph, type multipliers and seeded battle
     replays? Tools can be wrong too, so correct is checked independently.
3. **Deterministic checks first; these are final:**
   - **supported**;
   - **contradicted:** the entity matches but the value differs;
   - **unsupported:** not in the evidence;
   - **self-knowledge:** true, but never retrieved;
   - **unresolved:** anything that can't be decided exactly.
4. **Semantic step, for unresolved claims only,** when the model is installed and on.
   - **Input:** the claim (the hypothesis) paired with the nearest evidence text from this turn's
     tool results (the premise).
   - **Output:** entailment (supported), contradiction (contradicted) or neutral (unsupported).
   - **Abstaining:** below the calibrated confidence threshold, the claim stays *unresolved*.
   - **Labelling:** semantic verdicts are always labelled "semantic" with their confidence.
   - **Precedence:** a semantic verdict can never overrule an exact one.
5. **Store** each verdict with its method, evidence path and versions.

### Static layer: no agent calls, no paid calls

- **Generated labelled claims** (owner's choice, option A), built from `reference.db`:
  - true facts, phrased several ways (*supported*);
  - the same facts with one detail changed: a stat, type, evolution or matchup (*contradicted*);
  - facts about a different Pokémon (*not enough info*).
- **These claims are used to:**
  - test the deterministic checker against its targets: at least 95% of planted mistakes
    caught, with at most 5% false alarms;
  - measure the NLI model (the NLI verifier's targets: at least 90% balanced accuracy, at least 95% recall on
    contradictions; plus calibration and abstention), with the threshold set on one half and
    results reported on the other;
  - measure what the model adds over deterministic checks alone.

  All of these results are labelled **"measured on generated claims"**.
- **Retrieval checks per capability:**
  - structured exactness on the 46 existing cases;
  - semantic recall@k, precision@k and MRR on labelled concept queries;
  - every graph edge exists as a relation;
  - battle reproducibility;
  - tool routing kept as a diagnostic.

### Scoring: two different accuracies

1. **The chatbot's accuracy, per provider and model.** The evaluator is the referee: every answer
   from Claude, OpenAI or LM Studio is checked the same way, and verdicts are tallied per model.
   Each scorecard shows:
   - **verified correct:** right claims out of the claims that could be checked;
   - **grounded:** claims backed by this turn's tool results;
   - **contradiction rate;**
   - **coverage:** the share of the answer that could be checked.

   Every number shows its sample size and how much came from exact versus semantic checks.
   **There is no single blended "accuracy %"**, because it would hide unchecked claims.
   Scorecards from the dynamic layer cover whatever questions were asked of each model, so the
   panel says they are not a like-for-like comparison. A fair head-to-head needs every model to
   answer the same questions:
   - free with a local LM Studio model;
   - paid providers only with the owner's explicit approval of the call count.
2. **The evaluator's own accuracy:** how far the referee can be trusted. This comes from the
   static layer, and is shown next to the scorecards.

### The semantic model and its install / uninstall

- **Model:** [`cross-encoder/nli-deberta-v3-xsmall`](https://hf.co/cross-encoder/nli-deberta-v3-xsmall).
  - Apache-2.0; 70.8M parameters; trained on MultiNLI and SNLI.
  - Labels: contradiction, entailment, neutral.
  - Pinned at revision `a150876415327c80daeff35ca6f68f5ed8cf5c24`.
  - Quantised ONNX builds for each CPU type (AVX2, AVX-512, AVX-512 VNNI, ARM64), 87.4 MB each,
    plus an 8.7 MB tokenizer.
  - Runs on ONNX Runtime and the `tokenizers` library, which the app already ships for semantic
    search, so **it adds no new dependency**.
  - Measured on a desktop Ryzen 7 (AVX2 build): loads in 1.5 s, checks 5 claims in 49 ms.
- **HHEM-2.1-open comparison: skipped by the owner (2026-10-29).** HHEM was the other candidate. It is
  438.5 MB, needs PyTorch and Transformers, and runs custom repository code on load, so it could
  not be shipped as-is. The model is chosen on its own measured results; the comparison can be
  revisited later.
- **Evaluator setting** in the side panel:
  - **Off** (default): nothing is recorded or run, and no model is used.
  - **Exact checks:** deterministic checks only. No download.
  - **Exact checks + semantic model:** offered once the model is installed.
- **Install:**
  - Never automatic. "Install…" opens a consent card showing the size, the pinned source and
    revision, the license, the storage location, the memory needed and a CPU check. The app
    chooses the right build for the CPU.
  - Files download to a temporary folder. Each is verified against a SHA-256 fixed in the code,
    then moved into place in one step. Cancel and retry are supported, and an interrupted
    download resumes safely after a restart.
- **Storage:** per-user app data (desktop) or `backend/.data/models/` (development). Never the
  repository, git or system Python.
- **Running:** the model loads once, on the first semantic check, never at startup. Turning the
  semantic step off unloads it and frees the memory.
- **Uninstall:** finishes the batch in progress, then deletes the folder. Pending checks fall back
  to exact checks. Past results stay, marked with the model revision that produced them.
- **Fallback:** offline, a failed download or an unsupported CPU leaves the semantic option
  unavailable, with the reason shown. Exact checks keep working.
- **The router is the same** whether or not the model is installed.

### Storage

New tables in `user.db`, via an Alembic migration. `reference.db` stays read-only.

- `eval_runs`: layer, versions (source data, agent prompt, evaluator, model revision) and timing.
- `eval_jobs`: the persistent dynamic queue.
- `eval_results`: one per answer, linked to its message and trace.
- `eval_claims`: claim, verdict, method, confidence and evidence path.

Retention is local and bounded.

### UI

The **Models & evals side panel is the only evaluator UI**. It holds:

- the evaluator setting and model install controls;
- static and dynamic run controls and status;
- per-model scorecards with sample sizes;
- the evaluator's own measured accuracy;
- trends and retrieval diagnostics;
- a claim inspector, where clicking a claim shows its evidence and verdict method.

Every chart has a text or table equivalent. Unchecked claims are never shown as correct.

## Owner decisions (2026-10-29)

- **No paid API calls.** The evaluator never calls one, and nothing re-asks a paid provider
  without explicit approval of the call count.
- **Generated labelled claims** (option A) replace the hand-reviewed golden set for now.
  **Deferred:** a reviewed golden set of 100+ questions and 300+ independently reviewed claims.
  Consequence: the evaluator's accuracy is measured on generated claims, which are tidier than
  real answers, and is labelled as such.
- **HHEM comparison skipped** (see above).
- **Model download approved for development:** nli-deberta-v3-xsmall, AVX2 build, to
  `backend/.data/models/` (gitignored).

## Acceptance (this phase)

1. **Evaluator Off (the default):**
   - chat behaves exactly as before;
   - nothing is recorded or run;
   - no model is loaded or downloaded.
2. **One trace contract** for Claude, OpenAI and LM Studio responses (tested with a fake model, no
   paid calls). It covers streaming, errors, cancellation, the step limit and multi-step tool
   calls.
3. **Static layer:**
   - deterministic checker: at least 95% caught and at most 5% false alarms;
   - NLI: precision, recall, balanced accuracy and calibration reported on the held-out half;
   - retrieval scores reproducible on re-run.
4. **Dynamic layer:**
   - asynchronous, bounded and cancellable;
   - recovers after a restart;
   - never delays chat.
5. **Model manager:**
   - consent card;
   - checksum-verified, all-or-nothing install;
   - cancel and retry;
   - uninstall that keeps past results;
   - offline and unsupported-CPU fallback.
6. **Side panel:** per-model scorecards with sample sizes and verdict methods, the evaluator's own
   measured accuracy, and text alternatives for every chart.

## Addendum (2026-11-13): metric dictionary, CAI-v1 and trace contract v2

The internal metric dictionary, "Pokébot Evaluator — Metric Dictionary, Trace Retention & Static/Dynamic
Acceptance Criteria" is now the authority for formulas, denominators, eligibility, retention and
the side-panel chart. Where it conflicts with the 2026-10-29 decisions above, it wins. In
particular, the owner accepted one product-defined composite, the **Composite Accuracy Index
(CAI-v1)**, as the chart's default line:
`100 × C × (0.70 + 0.20 × G + 0.10 × V)`, computed from integer claim counts. It is always
labelled as an index, never as accuracy, and every component metric stays visible beside it.

**Storage engines, checked against the code (2026-11-13).** Both files are SQLite (`app/db.py`):

| File | Opened | Schema | Holds |
|---|---|---|---|
| `reference.db` | read-only (`mode=ro`), attached to every connection as `ref` | built whole by `python -m app.ingest` | Pokémon facts, embeddings, FTS5: the canonical truth for exact checks |
| `user.db` | read-write | Alembic (`alembic/versions/0001_user_data.py`) | chats, tool calls, settings; evaluator tables will go here (storage work) |

The Postgres and pgvector wording in older planning notes describes the pre-ADR-001 design and
doesn't apply.

**Trace contract v2 (`app/evaluator/trace.py`).**
- **Stable references.** `TraceRef` holds the mode (dynamic or offline), the conversation id and
  the id of the user message that started the turn.
  - The assistant reply is saved only after the turn ends. So the caller may choose the
    `trace_id` up front, and the storage work stamps that same id on the saved reply.
  - "The message after the question" is only a fallback: two turns in one conversation could
    interleave.
  - Offline runs set `case_id` (and `run_id` once runs are stored).
- **Steps.** Every step has a `step_id`. Tool steps carry `parent_step_id` (the model step that
  asked for them), `tool_call_id` and the tool's capability.
- **Bounded capture.**
  - Caps: 256 KB per tool result, 4,000-character arguments, a 32,000-character answer and 64
    steps.
  - The tool-result cap is sized from measurement. The largest real outputs, at each tool's
    maximum arguments, are `semantic_search` at limit 20 (95.5 KB) and `graph_neighborhood`
    (60.8 KB). `backend/tools/measure_tool_payloads.py` re-checks this against `reference.db`.
  - A turn's tool results share a 1 MB evidence budget. With the answer, step and argument
    caps, one trace holds at most about 1.5 MB.
  - `truncated_parts` records which cap was hit. Each tool step also carries
    `arguments_truncated`, so only that call's routing and argument diagnostics are invalidated.
  - `complete` means answered, with the answer, every tool result and every step intact. Only
    complete traces may be scored. Cut arguments affect routing diagnostics only, so they don't
    make a trace incomplete.
- **Outcomes.** A crash inside the turn (a tool bug, an unwrapped network error) is recorded as
  `error`. Only a closed stream (Stop, or the client disconnecting) is recorded as `cancelled`.
- **Unknown numbers stay null.** Token counts and the response id are recorded only when the
  provider sends them.
- **Never captured:** keys, raw provider payloads, provider error messages (only the error's
  class) and the system prompt (only a fingerprint of the fixed template). Key-shaped strings in
  tool arguments (a key pasted into the chat and copied into a tool call) are redacted on capture.
- **Persistence boundary.** The answer text and raw tool outputs are held in memory for
  evaluation but excluded from serialisation. A dumped trace carries only metadata, counts, ids
  and evidence references. The storage work must store fields from an allowlist, never a whole trace.
- **Sinks.** `NoopSink` is the default (evaluator off). `BoundedSink` is the collector: a
  fixed-size queue that never blocks and counts what it drops. A sink is called exactly once per
  turn, after the last event has streamed. If a sink fails, the error's class is logged and the
  chat carries on.
- **Not persisted here.** The trace lives in memory only. What gets stored, and for how long, is
  the storage work's job.

## Offline golden benchmark v1 (2026-11-13)

**Where things live.** `backend/evals/golden/`:
- `schema.py`: the data contract.
- `generate.py`: builds the dataset from `reference.db`.
- `replay.py`: runs cases with no provider.
- `golden-v1.json`: the committed dataset.

The 46 cases in `evals/cases.py` stay unchanged, as routing and retrieval diagnostics.

**What a case holds.**
- A question a person would ask. Some cases are multi-turn follow-ups.
- The facts a complete answer must state.
- Labelled claims:
  - `supported`: the data establishes it;
  - `contradicted`: one detail of a true fact changed, with the change recorded;
  - `unknown`: the data has no field that could settle it, with the reason.
- A reference answer made of the supported claims, with each claim's character span, so claim
  extraction can be measured against it later.
- Acceptable tools, and the tool calls used for replay.

**v1 numbers.**
- 125 cases across 14 intents: lookup, stats, abilities, evolution, matchup, type chart,
  comparison, learnset, move, ranking, count, biology, multi-turn and out-of-scope.
- 449 claims: 193 supported, 125 contradicted, 131 unknown.
- Boundary cases are built in on purpose: 4× weaknesses, immunities, resisted (0.5×) and neutral
  (1×) type pairs, dual types, hidden abilities, item and level evolutions, can't-learn moves,
  close comparisons, multi-turn follow-ups and out-of-scope Pokémon.

**Independence and versioning.**
- Facts are read with plain SQL on a read-only connection, never through the agent's tools. The
  benchmark checks the tools; it doesn't inherit their bugs.
- The dataset records `reference_fingerprint`: a sha256 of the fact tables' rows, in a fixed
  order and excluding presentation columns. It also records row counts, `dataset_version` and
  `generator_version`.
- Generation is deterministic. `python -m evals.golden.generate --check` fails when the committed
  file no longer matches `reference.db`.

**Leakage controls.**
- Each Pokémon's whole evolution family is in one split, either calibration or held-out, so no
  subject appears in both.
- Every intent appears in both splits.
- Questions are unique; follow-ups are compared together with their earlier turns.
- Each question family uses several phrasings. The templates themselves are shared across
  splits (all 22), which is a known limitation. Type subjects (for example `type:fire`) also
  appear in both splits, through the type-chart, ranking and count cases. Pokémon never do.

**Replay is not a model benchmark.**
- `python -m evals.golden.replay` runs each case's tool calls through the real agent loop and real
  tools, then answers with the reference answer from a scripted model.
- The result is a genuine offline `EvalTrace` for the scoring stages to work on, at zero
  provider cost.
- Its one diagnostic is whether the tools' evidence contains each required fact. v1 result:
  144 of 144 checkable facts found, 0 incomplete traces. The other 59 required facts are
  structured values, flags or absences, which a text match can't judge; the deterministic checker's exact checks
  cover them.
- Live agent runs on Claude or OpenAI can incur the primary provider's normal charges. They run
  only with the owner's approval and are reported separately.

**Static and offline are kept apart.**
- `tests/test_golden_dataset.py` holds static contract checks: size, label coverage, versions,
  uniqueness, split leakage, spans, perturbations, valid tool calls and replay on the seeded test
  database. They pass or fail, and never report model accuracy.

**Human review is a separate, explicit subset.**
- `python -m evals.golden.review` writes `review/golden-v1-review.md`: 3 cases per intent (42),
  chosen to cover the boundary cases. Each fact shows the SQL that establishes it and what that
  SQL returns from `reference.db`.
- `human-review-v1.json` is the ledger. A case counts as human-reviewed only when the ledger holds
  an `approved` review for it, made against the same dataset version and data fingerprint. A
  stale or rejected review counts for nothing.
- Reviewing a subset never relabels the rest. The dataset's `review_status` stays
  `generated-unreviewed`, and results must report the reviewed and generated subsets separately.

**Owner review, 2026-11-14.** The owner approved all 42 pack cases. Each approval is in the
ledger with its content hash. So 42 of 125 cases are human-reviewed, and 83 remain generated and
cross-checked by code only. Results must report the two subsets separately.

**Not yet.**
- The NLI judge, persistent scores and the dashboard.
- Battle and semantic-search cases, which need their own labelled sets.

## Capture-budget benchmark and limits (trace-contract follow-up, 2026-11-14)

**What was measured.**
- 184 scripted turns, replayed through the real agent loop and tools with no provider:
  - the 125 golden cases;
  - the 46 legacy diagnostic cases;
  - 10 worst-case payloads (semantic, graph, structured, battle);
  - 3 multi-call stress turns.
- Four profiles:
  - A: 256,000 B per result, 1,000,000 B per turn (current);
  - B: 512 KiB per result, 1 MB per turn;
  - C: 256 KB per result, 5 MiB per turn;
  - D: 512 KiB per result, 5 MiB per turn.
- An unbounded reference run of the same turns.
- Full report: `docs/benchmarks/trace-capture-budget.md`, from `backend/tools/trace_budget_benchmark.py`.

**Findings.**
- **No real single result is near either per-result cap.** The largest is `semantic_search` at limit 20: 95,450 B, which is 37% of 256 KB. 512 KiB per result (B, D) changed nothing on real payloads; it only admits a synthetic 300 KB result.
- **Only one turn was ever cut:** a deliberate stress turn with 21 maximum-size searches (1.92 MB). Under A and B it lost 11 results to the per-turn budget; C and D kept everything. All golden, legacy and worst-case turns fit under every profile.
- **Required evidence survived everywhere.**
  - Golden facts: 144 of 144 kept, under every profile.
  - Legacy expected strings: 92 of 92 kept, under every profile.
  - Golden claims that lost evidence: 0 of 318.
  - Assessable turns: 183 of 184 (A, B) and 184 of 184 (C, D).
  - This is evidence *retention*, not verification: no claim has been checked yet.
- **Memory.** Python allocations come to about 2.3–2.4× the compact-JSON evidence bytes. So the 1 MB per-turn cap means at most about 2.4 MB of Python memory per held trace, and 5 MiB would mean about 12.6 MB.
  - Eight concurrent copies of a 655 KB turn peaked at 18.0 MB of allocations (A) and 17.8 MB (D), against 5.4 MB with the evaluator off.
  - The process working set peaked at 517 MB over the run. That's dominated by the embedding model and data caches, not by tracing.
- **Time overhead** was within run-to-run noise: −5.5% to +0.6% against the evaluator off, across two runs.
- **Off really means off.** No trace object, no step records and no result sizing (`test_evaluator_off_builds_no_trace`).

**Reproducibility.** Three full runs gave identical results in every deterministic section: the profiles, truncation, what was cut, evidence retention, and the cancellation and oversize checks. Timing and memory varied slightly between runs: allocations 2.3–2.4× the evidence bytes, overhead from −5.5% to +1.4%, and a working-set peak of 517–519 MB.
- The report header records the golden dataset version and its data fingerprint.
- To reproduce: `uv run python -m tools.trace_budget_benchmark` from `backend/`. It uses `evals/golden/golden-v1.json` automatically; pass `--golden` to use another file.

**Decision (owner, 2026-11-14): keep A** as the production default (256,000 B per result, 1,000,000 B per turn).
- A retains every required fact in the benchmark.
- Raising either limit buys nothing on real payloads, and 5 MiB would multiply the worst-case memory per held trace by about 5.
- Revisit only if real traffic shows `turn_budget` cuts. The cut reason is recorded per result, so that's countable.

**Limits of this benchmark.**
- Scripted turns, not real model behaviour: how many large searches a real model makes per turn is unmeasured.
- One Windows machine.
- Tools are synchronous, so "concurrent" turns interleave between streamed chunks, not inside tool calls.
- Text matching can't judge structured or flag facts (57 of 201 golden facts).
- Python allocation tracing measures allocations, not exact RSS attribution.

## Evaluator resource management: decisions (2026-11-14, owner targets)

**Targets, all configurable. None is enforced yet unless marked.**

| Resource | Target | Status |
|---|---|---|
| One tool result in a trace | 256,000 B (compact JSON) | **enforced** (`TraceLimits`) |
| One response trace's evidence | 1,000,000 B (compact JSON) | **enforced** (`TraceLimits`) |
| Active and pending trace buffers together | 64 MiB of estimated memory | target. To be enforced by the evaluation queue, by summing each trace's evidence bytes × a measured 2.5 factor; part of the 256 MiB below |
| Core evaluator processing | 256 MiB | target. Accounted, not a hard cap (see below) |
| Evaluator-owned history in `user.db` | 250 MiB logical | target (storage work) |
| Concurrent evaluation workers | 2 | target (storage work) |
| Local NLI model | its own budget, measured with the NLI verifier | never loaded while disabled |

**Accounting versus enforcement.**
- In one Python process, a byte counter is an *application-level budget*. It decides admission and backpressure, but it can't stop the interpreter, NumPy or ONNX Runtime from allocating more. It will never be described as a RAM cap.
- A hard cap would need process isolation: a separate evaluator worker process under an OS limit (a Windows Job Object with a memory limit, or `RLIMIT_AS` on Unix), with the evaluator talking to it over a local pipe.
  - Benefits: a true cap, and a crash can't take the chat with it.
  - Costs: a second Python interpreter's baseline memory (tens of MB, plus the NLI model if loaded), sending traces across processes, and more packaging work.
- Decision: start in-process with accounted budgets. Measure in the storage and NLI verifier work, and move to a worker process only if measurements or the NLI model's footprint justify it.

**Lifecycle (the storage work implements; the deterministic checker supplies the verdict and score interfaces).**
1. The finished turn's trace is offered to a bounded queue. The queue checks its job count and estimated bytes, and never blocks. If it's full, the turn is recorded as `eval_skipped` (queue full) and its evidence is released immediately.
2. Each queued trace has exactly one owner. Traces are never shared or overwritten. Up to 2 workers take jobs.
3. A worker runs the deterministic checks, then the NLI model only if it's enabled and installed, then the pure scoring functions (counts, then metrics, then CAI-v1). A per-job timeout ends the job as `eval_interrupted`.
4. The result is committed to `user.db` in one transaction: ids, versions, integer counts, verdicts and methods, evidence references, status and N/A reasons. Only after the commit, or after a recorded terminal failure (write failed after retry), is the job's evidence released. Evidence is never released while a worker still uses it.
5. Cancellation, shutdown and timeouts release buffers and record a status when possible. There's no disk spool: a crash loses only uncommitted evaluations, by design.

**History storage.**
- Kept: per-response scores with raw integer counts, verdicts and methods, provider and model, trace and chat-message references, timestamps, and data, evaluator and formula versions.
- Not kept: raw tool output, a second copy of the answer or question, keys.
- CAI is always recomputable from the stored counts and formula version. Aggregates sum compatible counts first.
- The 250 MiB quota covers only evaluator-owned rows, measured from the evaluator tables' pages (SQLite `dbstat`), not the whole file. It is **not** a hard physical cap: the WAL file and free pages can grow, and database maintenance (checkpoint, incremental vacuum) runs outside chat turns.
- As usage nears the quota, the documented, user-configurable retention policy applies:
  - detailed claim rows older than the retention window are compacted into per-day cohort summaries (the summed integer counts per version cohort), so trends survive;
  - nothing is deleted silently;
  - deleting a chat removes its linked claim detail;
  - the user can delete or export history.

**Side panel (after the data contracts are stable).** The panel will show evaluator memory in use against its budget, evaluator-owned storage against its quota, the configured limits, active, queued and skipped evaluations, and the retention settings. The accuracy chart reads only stored scores, so it keeps working after the raw buffers are released.
