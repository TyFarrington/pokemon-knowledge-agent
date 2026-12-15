"""Replay golden cases through the real agent loop with a scripted model: no provider, no cost.

    uv run python -m evals.golden.replay              # every case
    uv run python -m evals.golden.replay --case g001-lookup

Each case's `replay_calls` run as real tool calls against reference.db, then the scripted model
"answers" with the case's reference answer. The result is a genuine `EvalTrace`: real tool
evidence, a known answer, mode "offline". That is what later stages score, and here it
gives one diagnostic: whether the evidence the tools returned contains each required fact.

Replay is not a live benchmark. It measures the evaluator and the tools, never a model: the
answer is the reference answer, not something a model wrote. Live agent runs on a paid provider
are a separate, owner-approved step.
"""

import argparse
import asyncio
import json
import re
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any

from sqlalchemy.orm import Session

from app.agent.loop import ChatMessage, run_agent
from app.evaluator.trace import EvalTrace, ListSink, TraceRef
from evals.golden.schema import Fact, GoldenCase, GoldenDataset

DATASET = Path(__file__).with_name("golden-v1.json")


def load(path: Path = DATASET) -> GoldenDataset:
    return GoldenDataset.model_validate_json(path.read_text(encoding="utf-8"))


class ScriptedModel:
    """Stands in for the provider: first the case's tool calls, then the reference answer."""

    def __init__(self, case: GoldenCase) -> None:
        self.rounds: list[list[NS]] = []
        if case.replay_calls:
            self.rounds.append(
                [
                    NS(
                        choices=[
                            NS(
                                delta=NS(
                                    content=None,
                                    tool_calls=[
                                        NS(
                                            index=i,
                                            id=f"replay_{i}",
                                            function=NS(
                                                name=c.tool, arguments=json.dumps(c.arguments)
                                            ),
                                        )
                                    ],
                                )
                            )
                        ]
                    )
                    for i, c in enumerate(case.replay_calls)
                ]
            )
        self.rounds.append(
            [NS(choices=[NS(delta=NS(content=case.reference_answer, tool_calls=None))])]
        )

    async def __call__(self, **_: Any) -> AsyncIterator[NS]:
        chunks = self.rounds.pop(0)

        async def stream() -> AsyncIterator[NS]:
            for chunk in chunks:
                yield chunk

        return stream()


def history_for(case: GoldenCase) -> list[ChatMessage]:
    history: list[ChatMessage] = []
    for turn in case.turns:
        history.append(ChatMessage(role="user", content=turn))
        history.append(ChatMessage(role="assistant", content="(earlier answer)"))
    history.append(ChatMessage(role="user", content=case.question))
    return history


def replay(session: Session, case: GoldenCase, run_id: str | None = None) -> EvalTrace:
    sink = ListSink()

    async def go() -> None:
        async for _ in run_agent(
            history_for(case),
            session,
            "replay/scripted",
            len(case.replay_calls) + 2,
            ScriptedModel(case),
            sink=sink,
            ref=TraceRef(mode="offline", case_id=case.id, run_id=run_id),
        ):
            pass

    asyncio.run(go())
    return sink.traces[0]


def _mentions(evidence: str, value: Any) -> bool | None:
    """Whether the evidence text mentions the value; None when this check can't judge it."""
    if isinstance(value, bool) or value is None or isinstance(value, dict):
        return None
    if isinstance(value, list):
        found = [_mentions(evidence, v) for v in value]
        return None if None in found else all(found)
    if isinstance(value, int | float):
        number = int(value) if float(value).is_integer() else value
        return (
            re.search(rf"(?<![\d.]){re.escape(str(number))}(?:\.0)?(?![\d])", evidence) is not None
        )
    return str(value).lower() in evidence


@dataclass
class EvidenceCheck:
    case_id: str
    complete: bool
    found: int
    checkable: int
    missing: list[str]


def check_evidence(case: GoldenCase, trace: EvalTrace) -> EvidenceCheck:
    evidence = " ".join(
        json.dumps(s.result, default=str).lower() for s in trace.steps if s.kind == "tool"
    )
    found, checkable, missing = 0, 0, []
    for fact in case.required_facts:
        verdict = _mentions(evidence, fact.value) if not case.expect_decline else None
        if verdict is None:
            continue
        checkable += 1
        if verdict:
            found += 1
        else:
            missing.append(_describe(fact))
    return EvidenceCheck(case.id, trace.complete, found, checkable, missing)


def _describe(fact: Fact) -> str:
    return f"{fact.subject} {fact.attribute}={fact.value!r}"


def main(argv: list[str] | None = None) -> int:
    from app.db import get_engine

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--case", help="replay one case by id")
    args = parser.parse_args(argv)
    dataset = load()
    cases = [c for c in dataset.cases if not args.case or c.id == args.case]
    if not cases:
        print(f"no case {args.case!r}")
        return 1
    total_found = total_checkable = incomplete = 0
    with Session(get_engine()) as session:
        for case in cases:
            result = check_evidence(case, replay(session, case))
            total_found += result.found
            total_checkable += result.checkable
            incomplete += not result.complete
            if result.missing or not result.complete:
                print(f"{case.id}: complete={result.complete} missing {result.missing}")
    print(
        f"{len(cases)} cases replayed ({dataset.dataset_id}, data {dataset.source.reference_fingerprint[:12]}): "
        f"{total_found}/{total_checkable} checkable facts found in tool evidence, "
        f"{incomplete} incomplete traces"
    )
    return 0 if total_found == total_checkable and not incomplete else 1


if __name__ == "__main__":
    sys.exit(main())
