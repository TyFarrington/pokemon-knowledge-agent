"""Run the eval set against the ingested database.

    uv run python -m evals.run                         # retrieval layer only (no LLM, free)
    uv run python -m evals.run --agent                 # + full agent, default model
    uv run python -m evals.run --agent --model openai/<model> --only matchup

Retrieval checks call each case's ideal tool directly. Agent checks run the real agent and
verify (1) routing: it called an acceptable tool, (2) grounding: the answer mentions the
expected facts, (3) out-of-scope questions are declined rather than invented.
"""

import argparse
import asyncio
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app import chat_store, credentials, lm_studio, settings_store
from app.agent.loop import ChatMessage, run_agent
from app.agent.tools import execute
from app.config import get_settings
from app.db import get_engine
from app.evaluator.trace import TraceRef
from evals.cases import CASES, EvalCase

DECLINE_PHRASES = ("not in", "isn't in", "is not in", "no pokémon named", "not part of", "outside")


@dataclass
class Outcome:
    case: EvalCase
    passed: bool
    detail: str = ""


def check_retrieval(session: Session, case: EvalCase) -> Outcome:
    result = execute(session, case.tool, case.args)
    if result.ok != case.expect_found:
        return Outcome(case, False, f"ok={result.ok}, expected {case.expect_found}")
    if case.category == "semantic":
        candidates = {p["name"] for p in result.content.get("pokemon", [])} if result.ok else set()
        missing = [name for name in case.expect if name not in candidates]
        return Outcome(case, not missing, f"missing candidates {missing}" if missing else "")
    text = json.dumps(result.content, default=str).lower()
    missing = [e for e in case.expect if e.lower() not in text]
    return Outcome(case, not missing, f"missing {missing}" if missing else "")


RUN_TOGETHER = re.compile(r"[a-z][.!?][A-Z]")  # "…entry.The lookups…": steps glued together


@dataclass
class _Call:
    """One tool call from an eval turn, in the shape chat history replays."""

    id: int
    name: str
    arguments: Any
    ok: bool
    result: Any


async def _run_turn(
    history: list[ChatMessage],
    session: Session,
    model: str,
    llm_kwargs: dict[str, Any],
    case_id: str,
) -> tuple[str, list[_Call], str | None]:
    answer, calls, error = "", [], None
    async for event in run_agent(
        history,
        session,
        model,
        get_settings().agent_max_steps,
        llm_kwargs=llm_kwargs,
        ref=TraceRef(mode="offline", case_id=case_id),
    ):
        if event.type == "token":
            answer += event.data["text"]
        elif event.type == "tool_result":
            audit = event.audit or {}
            calls.append(
                _Call(
                    id=len(calls) + 1,
                    name=event.data["name"],
                    arguments=audit.get("arguments"),
                    ok=event.data["ok"],
                    result=audit.get("result"),
                )
            )
        elif event.type == "error":
            error = event.data["message"]
    return answer, calls, error


def _call_key(call: _Call) -> tuple[str, str]:
    """Same tool with the same arguments (key order and name case don't matter)."""
    args = call.arguments
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            return call.name, args
    return call.name, json.dumps(args, sort_keys=True).lower()


async def check_agent(session: Session, case: EvalCase, model: str) -> Outcome:
    """Run the case as a conversation (earlier `turns` first, replayed exactly as the chat does)
    and check the final answer: routing, grounding, declines, repeated lookups, glued text."""
    servers = lm_studio.server_map(session) if model.startswith(f"{lm_studio.PROVIDER}/") else None
    llm_kwargs = credentials.call_kwargs(model, servers)
    history: list[ChatMessage] = []
    earlier: set[tuple[str, str]] = set()
    for number, question in enumerate(case.turns, start=1):
        history.append(ChatMessage(role="user", content=question))
        answer, calls, error = await _run_turn(history, session, model, llm_kwargs, case.id)
        if error:
            return Outcome(case, False, f"error on turn {number}: {error}")
        earlier |= {_call_key(c) for c in calls}
        history += chat_store.replay_tool_calls(calls, include_results=True)
        history.append(ChatMessage(role="assistant", content=answer))
    history.append(ChatMessage(role="user", content=case.question))
    answer, calls, error = await _run_turn(history, session, model, llm_kwargs, case.id)
    if error:
        return Outcome(case, False, f"error: {error}")

    problems = []
    tools_called = [c.name for c in calls]
    # Follow-ups may rightly answer from earlier lookups, so only fresh questions must route.
    if not case.turns and not set(tools_called) & case.acceptable_tools:
        problems.append(f"routing: called {tools_called or 'no tools'}")
    repeated = [c.name for c in calls if _call_key(c) in earlier]
    if repeated:
        problems.append(f"repeated an earlier lookup: {repeated}")
    if case.max_tool_calls is not None and len(calls) > case.max_tool_calls:
        problems.append(f"{len(calls)} tool calls, max {case.max_tool_calls}: {tools_called}")
    lowered = answer.lower()
    if case.expect_found:
        missing = [f for f in case.answer_facts if f.lower() not in lowered]
        if missing:
            problems.append(f"answer missing {missing}")
    elif not any(p in lowered for p in DECLINE_PHRASES):
        problems.append("did not say it's outside the knowledge base")
    opening = re.sub(r"^[\s*_#>]+", "", lowered)  # ignore leading Markdown
    if bad := [p for p in case.opening_forbid if opening.startswith(p.lower())]:
        problems.append(f"answer opens with {bad}: {answer[:60]!r}")
    if glued := RUN_TOGETHER.search(answer):
        problems.append(f"run-together text: {answer[glued.start() - 15 : glued.end() + 15]!r}")
    return Outcome(case, not problems, "; ".join(problems))


def report(title: str, outcomes: list[Outcome]) -> bool:
    by_category: dict[str, list[Outcome]] = defaultdict(list)
    for o in outcomes:
        by_category[o.case.category].append(o)
    print(f"\n{title}")
    for category, items in by_category.items():
        passed = sum(o.passed for o in items)
        print(f"  {category:<17} {passed}/{len(items)}")
    failures = [o for o in outcomes if not o.passed]
    for o in failures:
        print(f"  FAIL {o.case.id}: {o.detail}")
    total = sum(o.passed for o in outcomes)
    print(f"  total             {total}/{len(outcomes)}")
    return not failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--agent", action="store_true", help="also run the full agent (uses the LLM)"
    )
    parser.add_argument("--model", help="LiteLLM model string (default: first of LLM_MODELS)")
    parser.add_argument("--only", help="run a single category")
    args = parser.parse_args()

    cases = [c for c in CASES if not args.only or c.category == args.only]
    with Session(get_engine()) as session:
        ok = report("Retrieval", [check_retrieval(session, c) for c in cases])
        if args.agent:
            model = args.model or settings_store.enabled_models(session)[0]

            async def run_all() -> list[Outcome]:
                return [await check_agent(session, c, model) for c in cases]

            ok = report(f"Agent ({model})", asyncio.run(run_all())) and ok
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
