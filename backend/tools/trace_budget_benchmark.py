"""Capture-budget benchmark for the evaluator trace (follow-up, spec Section G2).

    uv run python -m tools.trace_budget_benchmark --golden path/to/golden-v1.json \
        --out ../docs/benchmarks/trace-capture-budget.md          (from backend/)

Replays identical scripted turns through the real agent loop and real tools against reference.db
under each capture profile, with no model provider at all (no paid calls, no keys). Turns:
the golden benchmark cases (when a dataset file is given), the 46 legacy diagnostic cases,
worst-case single payloads (semantic, graph, structured, battle) and multi-call stress turns.

What it measures is capture, not accuracy: whether the evidence a verifier would need survives
the limits. It never claims a claim was verified; the deterministic checker is.
Required-evidence retention is judged against an unbounded reference run of the same turns, so
"lost" means lost to the limits, not missing from the tools.

Units: KB = 1,000 bytes, MB = 1,000,000; KiB = 1,024, MiB = 1,048,576. Byte limits count the
UTF-8 size of a tool result's compact JSON.
"""

import argparse
import asyncio
import json
import re
import sys
import time
import tracemalloc
from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any

from sqlalchemy.orm import Session

from app.agent.loop import ChatMessage, run_agent
from app.db import get_engine
from app.evaluator.trace import EvalTrace, ListSink, TraceLimits, TraceRef
from app.retrieval import graph
from evals.cases import CASES

KIB, MIB = 1_024, 1_048_576
PROFILES = [
    TraceLimits(name="A (current)", tool_result_bytes=256_000, turn_evidence_bytes=1_000_000),
    TraceLimits(name="B", tool_result_bytes=512 * KIB, turn_evidence_bytes=1_000_000),
    TraceLimits(name="C", tool_result_bytes=256_000, turn_evidence_bytes=5 * MIB),
    TraceLimits(name="D", tool_result_bytes=512 * KIB, turn_evidence_bytes=5 * MIB),
]
REFERENCE = TraceLimits(
    name="reference (unbounded)", tool_result_bytes=10**12, turn_evidence_bytes=10**12
)
GOLDEN = Path(__file__).resolve().parents[1] / "evals" / "golden" / "golden-v1.json"
SEMANTIC_QUERIES = (
    "fast glass cannon",
    "bulky water pokemon",
    "legendary bird",
    "sleepy pink",
    "dragon",
)


@dataclass
class Turn:
    """One scripted turn: rounds of tool calls, then an answer. Identical under every profile."""

    id: str
    kind: str  # golden / legacy / worst / stress
    question: str
    rounds: list[list[tuple[str, dict]]]
    answer: str
    category: str = ""
    turns: list[str] = field(default_factory=list)
    facts: list[tuple[str, Any]] = field(default_factory=list)  # (fact id, value) to look for
    claims: list[tuple[str, str, list[str]]] = field(default_factory=list)  # (id, label, fact ids)


# --- Building the turns ---------------------------------------------------------------------


def golden_turns(path: Path) -> list[Turn]:
    data = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for case in data["cases"]:
        calls = [(c["tool"], c["arguments"]) for c in case["replay_calls"]]
        facts = (
            []
            if case.get("expect_decline")
            else [(f["id"], f["value"]) for f in case["required_facts"]]
        )
        out.append(
            Turn(
                id=case["id"],
                kind="golden",
                category=case["intent"],
                question=case["question"],
                turns=case.get("turns", []),
                rounds=[calls] if calls else [],
                answer=case["reference_answer"],
                facts=facts,
                claims=[(c["id"], c["label"], c["fact_ids"]) for c in case["claims"]],
            )
        )
    return out


def legacy_turns() -> list[Turn]:
    """The 46 diagnostic cases: their ideal tool call, and their expected strings as the facts."""
    return [
        Turn(
            id=f"legacy:{c.id}",
            kind="legacy",
            category=c.category,
            question=c.question,
            turns=list(c.turns),
            rounds=[[(c.tool, c.args)]],
            answer=" ".join(c.answer_expect or c.expect),
            facts=[(f"legacy:{c.id}/{i}", e) for i, e in enumerate(c.expect)],
        )
        for c in CASES
    ]


def worst_turns() -> list[Turn]:
    """The largest single payloads each capability produces (tools/measure_tool_payloads.py)."""
    calls = [
        *(("semantic_search", {"query": q, "limit": 20}) for q in SEMANTIC_QUERIES),
        ("graph_neighborhood", {"entity": "golem"}),
        ("graph_neighborhood", {"entity": "fighting", "depth": graph.MAX_DEPTH}),
        ("get_pokemon", {"pokemon": "mew"}),
        ("get_counters", {"pokemon": "tyrogue", "limit": 20}),
        ("simulate_battle", {"pokemon": "mewtwo", "opponent": "mew"}),
    ]
    return [
        Turn(
            id=f"worst:{t}:{json.dumps(a, sort_keys=True)}",
            kind="worst",
            category=t,
            question="(worst case)",
            rounds=[[(t, a)]],
            answer="(scripted)",
        )
        for t, a in calls
    ]


def stress_turns() -> list[Turn]:
    """Many large results in one turn: what the per-turn budget is for. 7 rounds stays within
    the agent's 8-step limit."""
    semantic = [("semantic_search", {"query": q, "limit": 20}) for q in SEMANTIC_QUERIES[:3]]
    graphs = [("graph_neighborhood", {"entity": n}) for n in ("golem", "geodude", "graveler")]
    mixed = [
        ("semantic_search", {"query": "dragon", "limit": 20}),
        ("graph_neighborhood", {"entity": "golem"}),
        ("get_pokemon", {"pokemon": "mew"}),
        ("simulate_battle", {"pokemon": "mewtwo", "opponent": "mew"}),
    ]
    return [
        Turn(
            id="stress:semantic-7x3",
            kind="stress",
            category="semantic_search",
            question="(stress)",
            rounds=[semantic] * 7,
            answer="(scripted)",
        ),
        Turn(
            id="stress:graph-7x3",
            kind="stress",
            category="graph_neighborhood",
            question="(stress)",
            rounds=[graphs] * 7,
            answer="(scripted)",
        ),
        Turn(
            id="stress:mixed-4x4",
            kind="stress",
            category="mixed",
            question="(stress)",
            rounds=[mixed] * 4,
            answer="(scripted)",
        ),
    ]


# --- Replaying a turn -----------------------------------------------------------------------


class Scripted:
    """Stands in for the provider: each round's tool calls, then the answer. No network."""

    def __init__(self, turn: Turn) -> None:
        self.rounds = [
            [
                NS(
                    choices=[
                        NS(
                            delta=NS(
                                content=None,
                                tool_calls=[
                                    NS(
                                        index=i,
                                        id=f"r{r}c{i}",
                                        function=NS(name=t, arguments=json.dumps(a)),
                                    )
                                ],
                            )
                        )
                    ]
                )
                for i, (t, a) in enumerate(calls)
            ]
            for r, calls in enumerate(turn.rounds)
        ]
        self.rounds.append([NS(choices=[NS(delta=NS(content=turn.answer, tool_calls=None))])])

    async def __call__(self, **_: Any) -> AsyncIterator[NS]:
        chunks = self.rounds.pop(0)

        async def stream() -> AsyncIterator[NS]:
            for chunk in chunks:
                yield chunk

        return stream()


def history(turn: Turn) -> list[ChatMessage]:
    msgs: list[ChatMessage] = []
    for earlier in turn.turns:
        msgs += [
            ChatMessage(role="user", content=earlier),
            ChatMessage(role="assistant", content="(earlier)"),
        ]
    return [*msgs, ChatMessage(role="user", content=turn.question)]


async def run_turn(
    session: Session, turn: Turn, limits: TraceLimits | None, cancel_after: str | None = None
) -> EvalTrace | None:
    """Replay one turn. limits=None runs with the evaluator off (no sink)."""
    sink = ListSink() if limits is not None else None
    agen = run_agent(
        history(turn),
        session,
        "replay/scripted",
        len(turn.rounds) + 1,
        Scripted(turn),
        sink=sink,
        ref=TraceRef(mode="offline", case_id=turn.id),
        limits=limits,
    )
    async for event in agen:
        if cancel_after and event.type == cancel_after:
            break
    await agen.aclose()
    return sink.traces[0] if sink else None


# --- Measuring --------------------------------------------------------------------------------


def mentions(evidence: str, value: Any) -> bool | None:
    """Whether evidence text mentions a fact's value; None when a text match can't judge it."""
    if isinstance(value, bool) or value is None or isinstance(value, dict):
        return None
    if isinstance(value, list):
        found = [mentions(evidence, v) for v in value]
        return None if None in found else all(found)
    if isinstance(value, int | float):
        n = int(value) if float(value).is_integer() else value
        return re.search(rf"(?<![\d.]){re.escape(str(n))}(?:\.0)?(?![\d])", evidence) is not None
    return str(value).lower() in evidence


def kept_evidence(trace: EvalTrace) -> str:
    return " ".join(
        json.dumps(s.result, default=str).lower()
        for s in trace.steps
        if s.kind == "tool" and s.result is not None
    )


def found_facts(turn: Turn, trace: EvalTrace) -> set[str]:
    evidence = kept_evidence(trace)
    return {fid for fid, value in turn.facts if mentions(evidence, value)}


def peak_process_bytes() -> int | None:
    """Peak resident memory of this process so far (Windows working set, else ru_maxrss)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                *(
                    (n, ctypes.c_size_t)
                    for n in (
                        "PeakWorkingSetSize",
                        "WorkingSetSize",
                        "QuotaPeakPagedPoolUsage",
                        "QuotaPagedPoolUsage",
                        "QuotaPeakNonPagedPoolUsage",
                        "QuotaNonPagedPoolUsage",
                        "PagefileUsage",
                        "PeakPagefileUsage",
                    )
                ),
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        current = ctypes.windll.kernel32.GetCurrentProcess
        current.restype = wintypes.HANDLE  # a pointer-sized pseudo-handle, not a 32-bit int
        info = ctypes.windll.psapi.GetProcessMemoryInfo
        info.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        info.restype = wintypes.BOOL
        ok = info(current(), ctypes.byref(counters), counters.cb)
        return int(counters.PeakWorkingSetSize) if ok else None
    try:
        import resource
    except ImportError:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak * 1024 if sys.platform.startswith("linux") else peak


@dataclass
class ProfileResult:
    limits: TraceLimits
    traces: dict[str, EvalTrace] = field(default_factory=dict)
    seconds: float = 0.0


def run_all(turns: list[Turn], limits: TraceLimits | None) -> ProfileResult:
    result = ProfileResult(limits or TraceLimits(name="off"))
    with Session(get_engine()) as session:
        started = time.perf_counter()
        for turn in turns:
            trace = asyncio.run(run_turn(session, turn, limits))
            if trace is not None:
                result.traces[turn.id] = trace
        result.seconds = time.perf_counter() - started
    return result


def capture_memory(turns: list[Turn], limits: TraceLimits | None) -> int:
    """Peak Python allocations (tracemalloc) while replaying `turns` one after another,
    keeping every finished trace alive, as a sink queue would."""
    held: list[EvalTrace] = []
    with Session(get_engine()) as session:
        asyncio.run(run_turn(session, turns[0], limits))  # warm caches outside the measurement
        tracemalloc.start()
        for turn in turns:
            trace = asyncio.run(run_turn(session, turn, limits))
            if trace is not None:
                held.append(trace)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    return peak


def concurrent_memory(turn: Turn, limits: TraceLimits | None, n: int) -> tuple[int, int, float]:
    """(peak Python allocations, evidence bytes held, seconds) for n copies of a turn run
    concurrently. Tools are synchronous, so turns interleave between streamed chunks, not inside
    a tool call: this measures how much evidence is live at once, not parallel CPU."""
    engine = get_engine()
    sessions = [Session(engine) for _ in range(n)]

    async def go() -> list[EvalTrace | None]:
        return await asyncio.gather(*(run_turn(s, turn, limits) for s in sessions))

    try:
        asyncio.run(run_turn(sessions[0], turn, limits))  # warm up
        tracemalloc.start()
        started = time.perf_counter()
        traces = asyncio.run(go())
        seconds = time.perf_counter() - started
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    finally:
        for s in sessions:
            s.close()
    return peak, sum(t.evidence_bytes for t in traces if t), seconds


# --- Report -----------------------------------------------------------------------------------


def fmt_bytes(n: float | None) -> str:
    if n is None:
        return "n/a"
    for unit, size in (("MB", 1e6), ("KB", 1e3)):
        if n >= size:
            return f"{n / size:,.2f} {unit}"
    return f"{n:,.0f} B"


def pct(part: int, whole: int) -> str:
    return "N/A" if whole == 0 else f"{part}/{whole} ({100 * part / whole:.1f}%)"


def table(header: Iterable[str], rows: Iterable[Iterable[Any]]) -> list[str]:
    header = list(header)
    return [
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
        *("| " + " | ".join(str(c) for c in row) + " |" for row in rows),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--golden",
        type=Path,
        default=GOLDEN if GOLDEN.exists() else None,
        help="golden dataset JSON (default: evals/golden/golden-v1.json when present)",
    )
    parser.add_argument("--out", type=Path, help="write the markdown report here (default: stdout)")
    parser.add_argument(
        "--concurrency", default="1,2,8", help="concurrent copies of the stress turn"
    )
    args = parser.parse_args(argv)

    golden = golden_turns(args.golden) if args.golden else []
    dataset = "no golden dataset given"
    if args.golden:
        meta = json.loads(args.golden.read_text(encoding="utf-8"))
        dataset = (
            f"`{meta['dataset_id']}` v{meta['dataset_version']}, generator "
            f"v{meta['generator_version']}, reference data "
            f"`{meta['source']['reference_fingerprint'][:16]}`"
        )
    turns = golden + legacy_turns() + worst_turns() + stress_turns()
    by_id = {t.id: t for t in turns}
    print(
        f"{len(turns)} turns: {len(golden)} golden, {len(CASES)} legacy, {len(worst_turns())} worst-case, "
        f"{len(stress_turns())} stress",
        file=sys.stderr,
    )

    reference = run_all(turns, REFERENCE)
    off = run_all(turns, None)
    results = [run_all(turns, p) for p in PROFILES]
    ref_found = {tid: found_facts(by_id[tid], tr) for tid, tr in reference.traces.items()}

    lines = [
        "# Evaluator trace capture budget: benchmark",
        "",
        f"Generated by `python -m tools.trace_budget_benchmark` on {time.strftime('%Y-%m-%d')}. "
        f"{len(turns)} scripted turns replayed through the real agent loop and real tools against "
        f"reference.db: {len(golden)} golden cases"
        + f" ({dataset})"
        + f", {len(CASES)} legacy diagnostics, {len(worst_turns())} worst-case payloads and "
        f"{len(stress_turns())} multi-call stress turns. No provider, no paid calls, no keys.",
        "",
        (
            "This measures **capture**: whether evidence a verifier would need survives the limits. It "
            "doesn't verify any claim (that's the deterministic checker). \"Lost\" means present in an unbounded "
            "reference run of the same turns and missing under the profile."
        ),
        "",
        (
            "Units: KB = 1,000 bytes, MB = 1,000,000; KiB = 1,024, MiB = 1,048,576. Limits count the "
            "UTF-8 size of each tool result's compact JSON."
        ),
        "",
        "## Profiles",
        "",
        *table(
            ["Profile", "Per tool result", "Per turn (all results)"],
            [
                (p.name, f"{p.tool_result_bytes:,} B", f"{p.turn_evidence_bytes:,} B")
                for p in PROFILES
            ],
        ),
        "",
    ]

    # 1-2. Truncation.
    rows, cut_rows = [], []
    for r in results:
        steps = [(tid, s) for tid, tr in r.traces.items() for s in tr.steps if s.kind == "tool"]
        cut = [(tid, s) for tid, s in steps if s.result_truncated]
        turns_cut = {tid for tid, _ in cut}
        reasons = Counter(s.result_cut_reason for _, s in cut)
        rows.append(
            (
                r.limits.name,
                pct(len(cut), len(steps)),
                pct(len(turns_cut), len(r.traces)),
                reasons.get("tool_cap", 0),
                reasons.get("turn_budget", 0),
                reasons.get("unserialisable", 0),
            )
        )
        for tid, s in cut:
            cut_rows.append(
                (
                    r.limits.name,
                    tid,
                    s.name,
                    f"{s.result_bytes:,}" if s.result_bytes else "n/a",
                    s.result_cut_reason,
                )
            )
    lines += [
        "## 1. Truncation",
        "",
        *table(
            [
                "Profile",
                "Tool results cut",
                "Turns with any cut",
                "Over per-result cap",
                "Over per-turn budget",
                "Unserialisable",
            ],
            rows,
        ),
        "",
    ]
    cut_by = defaultdict(Counter)
    for name, tid, tool, size, reason in cut_rows:
        cut_by[name][(by_id[tid].kind, tool, reason)] += 1
    lines += ["## 2. What was cut, and why", ""]
    if not cut_rows:
        lines += ["Nothing was cut under any profile.", ""]
    for name in (p.name for p in PROFILES):
        if cut_by[name]:
            lines += [
                f"**{name}:** "
                + "; ".join(
                    f"{n}× {tool} in {kind} turns ({reason})"
                    for (kind, tool, reason), n in sorted(cut_by[name].items())
                ),
                "",
            ]
    sizes = sorted(
        (
            (s.result_bytes or 0, s.name, tid)
            for tid, tr in reference.traces.items()
            for s in tr.steps
            if s.kind == "tool"
        ),
        reverse=True,
    )[:5]
    turn_sizes = sorted(
        ((tr.evidence_bytes, tid) for tid, tr in reference.traces.items()), reverse=True
    )[:5]
    lines += [
        "Largest single results (unbounded run): "
        + ", ".join(f"{t} {fmt_bytes(b)}" for b, t, _ in sizes)
        + ".",
        "",
        "Largest per-turn totals (unbounded run): "
        + ", ".join(f"`{tid}` {fmt_bytes(b)}" for b, tid in turn_sizes)
        + ".",
        "",
    ]

    # 3-5. Evidence retention, claims, assessability.
    rows = []
    for r in results:
        kinds = defaultdict(lambda: [0, 0])  # kind -> [kept, reference]
        lost_claims = claims_total = 0
        assessable = Counter()
        for tid, tr in r.traces.items():
            turn = by_id[tid]
            found = found_facts(turn, tr)
            kinds[turn.kind][0] += len(found & ref_found[tid])
            kinds[turn.kind][1] += len(ref_found[tid])
            lost = ref_found[tid] - found
            for _, label, fids in turn.claims:
                if label == "unknown":
                    continue
                claims_total += 1
                lost_claims += bool(set(fids) & lost)
            assessable[turn.kind] += tr.complete
        rows.append(
            (
                r.limits.name,
                pct(*kinds["golden"]) if golden else "no dataset",
                pct(*kinds["legacy"]),
                pct(lost_claims, claims_total) if golden else "no dataset",
                pct(sum(assessable.values()), len(r.traces)),
            )
        )
    lines += [
        "## 3–5. Required evidence, claims at risk, assessability",
        "",
        (
            "Required evidence: golden required facts and legacy expected strings that a text match can "
            "judge, found in the kept tool evidence (denominator: those found in the unbounded run). "
            "Claims at risk: supported or contradicted golden claims with at least one such fact lost. "
            "Assessable turns: traces that are `complete` (answer, every tool result and every step "
            "intact), the precondition for grounding and for CAI."
        ),
        "",
        *table(
            [
                "Profile",
                "Golden facts kept",
                "Legacy evidence kept",
                "Golden claims losing evidence",
                "Assessable turns",
            ],
            rows,
        ),
        "",
    ]

    # 6-7. Size, memory and time.
    rows = []
    off_mem = capture_memory(turns, None)
    for r in results:
        serialised = sum(len(tr.model_dump_json()) for tr in r.traces.values())
        evidence = sum(tr.evidence_bytes for tr in r.traces.values())
        mem = capture_memory(turns, r.limits)
        rows.append(
            (
                r.limits.name,
                fmt_bytes(serialised),
                fmt_bytes(evidence),
                fmt_bytes(mem),
                f"+{fmt_bytes(mem - off_mem)}",
                f"{(mem - off_mem) / evidence:.1f}×" if evidence else "N/A",
                f"{r.seconds:.2f} s",
                f"{100 * (r.seconds - off.seconds) / off.seconds:+.1f}%",
            )
        )
    lines += [
        "## 6–7. Size, memory and time (all turns, one after another)",
        "",
        (
            f"Evaluator off: {off.seconds:.2f} s, peak Python allocations {fmt_bytes(off_mem)} "
            "(tools and replay, no traces). Peak allocations below keep every finished trace alive, "
            "as an evaluator queue would."
        ),
        "",
        *table(
            [
                "Profile",
                "Trace records (serialised)",
                "Evidence held (compact JSON)",
                "Peak Python allocations",
                "vs off",
                "Allocations per evidence byte",
                "Time",
                "Time vs off",
            ],
            rows,
        ),
        "",
        (
            f"Peak process working set over the whole run: {fmt_bytes(peak_process_bytes())} (includes the "
            "embedding model and reference.db cache; shown for scale, not attributable to tracing)."
        ),
        "",
    ]

    # 8. Concurrency.
    stress = by_id["stress:mixed-4x4"]
    ns = [int(x) for x in args.concurrency.split(",")]
    rows = []
    for limits in (None, PROFILES[0], PROFILES[-1]):
        for n in ns:
            peak, held, seconds = concurrent_memory(stress, limits, n)
            rows.append(
                (
                    limits.name if limits else "off",
                    n,
                    fmt_bytes(peak),
                    fmt_bytes(held),
                    f"{seconds:.2f} s",
                )
            )
    lines += [
        "## 8. Concurrent turns",
        "",
        (
            f"`{stress.id}`: {sum(len(r) for r in stress.rounds)} large tool calls in one turn, run as n "
            "concurrent copies. Tools are synchronous, so turns interleave between streamed chunks, "
            "not inside a tool call: this measures how much evidence is live at once."
        ),
        "",
        *table(
            ["Profile", "Concurrent turns", "Peak Python allocations", "Evidence held", "Time"],
            rows,
        ),
        "",
    ]

    # 9. Cancellation, failure, oversize.
    rows = []
    for p in PROFILES:
        with Session(get_engine()) as s:
            cancelled = asyncio.run(run_turn(s, stress, p, cancel_after="tool_result"))
        trace = EvalTrace(provider="x", model="x/x", prompt_version="x", limits=p)
        over = [trace.admit_result({"blob": "x" * size})[2] for size in (300_000, 600_000)]
        rows.append(
            (
                p.name,
                f"{cancelled.outcome}, complete={cancelled.complete}",
                ", ".join(str(o) for o in over),
            )
        )
    lines += [
        "## 9. Cancellation and oversized results",
        "",
        (
            "Cancelled: the stress turn closed after its first tool result (the client went away). "
            "Oversized: synthetic 300 KB and 600 KB results offered to an empty trace."
        ),
        "",
        *table(["Profile", "Cancelled turn", "300 KB / 600 KB result"], rows),
        "",
    ]

    # 10. Off.
    lines += [
        "## 10. Evaluator off",
        "",
        (
            f"No sink: no trace object, no step records, no sizing (asserted by "
            f"`test_evaluator_off_builds_no_trace`). Replay time off {off.seconds:.2f} s versus "
            f"{results[0].seconds:.2f} s with profile A; peak allocations {fmt_bytes(off_mem)} off."
        ),
        "",
    ]

    report = "\n".join(lines)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8", newline="\n")
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
