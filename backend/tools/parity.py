"""Record every read-only API answer, then compare two recordings: proves a storage change
(Postgres -> SQLite,) left the app's facts, graph, battles and search untouched.

    uv run python -m tools.parity record <dir>     # against whatever database is configured
    uv run python -m tools.parity compare <before> <after>

Facts, the graph, entities, moves, families, matchups and seeded battles must match exactly.
Semantic search rankings are reported side by side instead: a different keyword engine may
reorder candidates, which the retrieval evals judge, not this file. No LLM calls, so it's free.
"""

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from evals.cases import CASES

# Probe queries from's hybrid-ranking check, plus every semantic eval case.
SEMANTIC_QUERIES = [
    "mouse",
    "pink fairy",
    "bulky water Pokemon",
    "a ghost that hides in shadows",
    "fast electric attacker",
    "sleepy giant that blocks roads",
    "fossil from ancient seas",
    "psychic spoon bender",
    "fire lizard that evolves into a dragon",
    "poisonous gas cloud",
    "rock snake",
    "evolves with a moon stone",
    *(c.args["query"] for c in CASES if c.tool == "semantic_search"),
]
BATTLE_PAIRS = 25  # matchups recorded for predict, prepare and simulate


def record(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    client = TestClient(app)
    answers: dict[str, object] = {}

    def get(path: str, **params: object) -> object:
        response = client.get(path, params=params)
        return {"status": response.status_code, "body": response.json()}

    def post(path: str, body: dict) -> object:
        response = client.post(path, json=body)
        return {"status": response.status_code, "body": response.json()}

    roster = client.get("/pokemon").json()
    answers["GET /pokemon"] = roster
    for p in roster:
        answers[f"GET /pokemon/{p['name']}"] = get(f"/pokemon/{p['name']}")
        answers[f"GET /pokemon/{p['id']}/family"] = get(f"/pokemon/{p['id']}/family")

    entities = client.get("/entities").json()
    answers["GET /entities"] = entities
    for e in entities:
        if e["kind"] == "move":
            name = e["id"].split(":", 1)[1]
            answers[f"GET /moves/{name}"] = get(f"/moves/{name}")
    for e in entities[:: max(1, len(entities) // 40)]:  # ~40 neighborhoods across every kind
        answers[f"GET /graph/neighborhood/{e['id']}"] = get(f"/graph/neighborhood/{e['id']}")

    answers["GET /graph"] = get("/graph")
    answers["GET /agent/tools"] = get("/agent/tools")
    answers["GET /evals/cases"] = get("/evals/cases")

    names = [p["name"] for p in roster]
    step = len(names) // BATTLE_PAIRS
    for i in range(BATTLE_PAIRS):
        a, b = names[i * step], names[-1 - i * step]
        answers[f"GET /battle/predict {a} {b}"] = get("/battle/predict", pokemon=a, opponent=b)
        request = {"left": {"pokemon": a}, "right": {"pokemon": b}, "seed": 7 + i, "runs": 25}
        answers[f"POST /battle/prepare {a} {b}"] = post("/battle/prepare", request)
        answers[f"POST /battle/simulate {a} {b}"] = post("/battle/simulate", request)

    for query in SEMANTIC_QUERIES:
        answers[f"GET /search/semantic {query}"] = get("/search/semantic", query=query, limit=5)

    path = out / "answers.json"
    path.write_text(json.dumps(answers, indent=1, sort_keys=True, ensure_ascii=False), "utf-8")
    print(f"Recorded {len(answers)} answers to {path}")


def _ranked(answer: dict) -> list[str]:
    body = answer["body"]
    return [p["name"] for p in body["pokemon"]] if answer["status"] == 200 else [str(body)]


def compare(before_dir: Path, after_dir: Path) -> int:
    before = json.loads((before_dir / "answers.json").read_text("utf-8"))
    after = json.loads((after_dir / "answers.json").read_text("utf-8"))
    missing = sorted(before.keys() - after.keys())
    extra = sorted(after.keys() - before.keys())
    exact = [k for k in before if not k.startswith("GET /search/semantic") and k in after]
    differ = [k for k in exact if before[k] != after[k]]

    print(f"{len(exact) - len(differ)}/{len(exact)} exact answers identical")
    for key in differ[:20]:
        print(f"  DIFFERS: {key}")
    for key in missing:
        print(f"  MISSING: {key}")
    for key in extra:
        print(f"  NEW: {key}")

    print("\nSemantic search (top 5, before -> after):")
    for key in sorted(k for k in before if k.startswith("GET /search/semantic")):
        old, new = _ranked(before[key]), _ranked(after.get(key, {"status": 0, "body": "missing"}))
        mark = "same" if old == new else ("same set" if set(old) == set(new) else "CHANGED")
        print(f"  [{mark}] {key.removeprefix('GET /search/semantic ')}: {old} -> {new}")
    return 1 if differ or missing else 0


if __name__ == "__main__":
    command, *dirs = sys.argv[1:]
    if command == "record":
        record(Path(dirs[0]))
    elif command == "compare":
        sys.exit(compare(Path(dirs[0]), Path(dirs[1])))
    else:
        sys.exit(__doc__)
