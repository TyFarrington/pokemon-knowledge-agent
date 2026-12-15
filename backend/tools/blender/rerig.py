"""Re-rig skeleton-less models in the open Blender (BlenderMCP add-on running), then bake their
idles and point their rows at them. From backend/:

    PYTHONPATH=. uv run python tools/blender/rerig.py 143,35        # rig + bake
    PYTHONPATH=. uv run python tools/blender/rerig.py 143 --no-bake

Free: Blender and this machine only. See the 3d-model-rigging skill.
"""

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp
import traits

BACKEND = HERE.parents[1]


def main() -> None:
    ids = [int(i) for i in sys.argv[1].split(",")]
    locked = [i for i in ids if i in traits.LOCKED]
    if locked and "--force" not in sys.argv:
        sys.exit(
            f"locked (approved by the user): {locked}. Pass --force only if they asked for it."
        )
    code = (
        (HERE / "rerig_blender.py")
        .read_text(encoding="utf-8")
        .replace("__CFG__", json.dumps(traits.for_blender(ids)))
        .replace("__ROOT__", BACKEND.as_posix())
    )
    result = bmcp.call("execute_code", {"code": code})
    if result.get("status") != "success":
        sys.exit(f"Blender failed: {result}")
    report = json.loads(result["result"]["result"].strip().splitlines()[-1])
    for dex, info in report.items():
        print(dex, info)
    if "--no-bake" not in sys.argv:
        subprocess.run(
            [sys.executable, str(HERE / "bake.py"), sys.argv[1]], cwd=BACKEND, check=True
        )


if __name__ == "__main__":
    main()
