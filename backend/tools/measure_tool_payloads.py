"""Largest output each agent tool can return, against the real reference.db (read-only).

    uv run python -m tools.measure_tool_payloads   (from backend/)

Exits 1 if any output is over the evaluator trace's cap (app.evaluator.trace.
DEFAULT_LIMITS.tool_result_bytes), so the cap can be re-checked whenever tools or data change. Unit tests
use a small seeded database, so this check lives here rather than in the test suite.
"""

import json
import sys

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.agent.tools import execute
from app.db import get_engine
from app.evaluator.trace import DEFAULT_LIMITS
from app.retrieval import graph

QUERIES = ("fast glass cannon", "bulky water pokemon", "legendary bird", "sleepy pink", "dragon")


def main() -> int:
    largest: dict[str, tuple[int, dict]] = {}
    with Session(get_engine()) as s:
        names = list(s.scalars(text("SELECT name FROM ref.pokemon ORDER BY id")))
        types = list(s.scalars(text("SELECT name FROM ref.types")))

        def measure(tool: str, args: dict) -> None:
            result = execute(s, tool, json.dumps(args))
            if not result.ok:
                return
            size = len(json.dumps(result.content, default=str, separators=(",", ":")).encode())
            if size > largest.get(tool, (0, {}))[0]:
                largest[tool] = (size, args)

        for name in names:
            measure("get_pokemon", {"pokemon": name})
            measure("get_counters", {"pokemon": name, "limit": 20})
            measure("get_similar_stats", {"pokemon": name, "limit": 20})
            measure("get_evolution_chain", {"pokemon": name})
            measure("graph_neighborhood", {"entity": name})
            measure("graph_neighborhood", {"entity": name, "depth": graph.MAX_DEPTH})
        for t in types:
            measure("search_pokemon", {"types": [t]})
            measure("graph_neighborhood", {"entity": t, "depth": graph.MAX_DEPTH})
        for q in QUERIES:
            measure("semantic_search", {"query": q, "limit": 20})
        measure("count_by_type", {})
        measure("simulate_battle", {"pokemon": "mewtwo", "opponent": "mew"})
        measure("compare_matchup", {"pokemon": "mewtwo", "opponent": "mew"})

    over = False
    for tool, (size, args) in sorted(largest.items(), key=lambda kv: -kv[1][0]):
        flag = "OVER CAP" if size > DEFAULT_LIMITS.tool_result_bytes else ""
        over = over or bool(flag)
        print(f"{tool:22s} {size:>9,d} B  {args}  {flag}")
    print(f"cap: {DEFAULT_LIMITS.tool_result_bytes:,d} B")
    return 1 if over else 0


if __name__ == "__main__":
    sys.exit(main())
