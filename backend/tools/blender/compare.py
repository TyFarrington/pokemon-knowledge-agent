"""Original rip next to the baked model, in the open Blender, as one cropped sheet per run:
python tools/blender/compare.py 106,97 [FRONT|RIGHT|BACK]  ->  tools/blender/out/compare.png
"""

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

OUT = HERE / "out"


def main() -> None:
    ids, view = sys.argv[1].split(","), (sys.argv[2] if len(sys.argv) > 2 else "FRONT")
    OUT.mkdir(exist_ok=True)
    template = (HERE / "compare_blender.py").read_text(encoding="utf-8")
    template = template.replace("__ROOT__", HERE.parents[1].as_posix())
    for dex in ids:
        bmcp.call(
            "execute_code", {"code": template.replace("__ID__", dex).replace("__VIEW__", view)}
        )
        shot = (OUT / f"cmp_{dex}.png").as_posix()
        bmcp.call("get_viewport_screenshot", {"max_size": 700, "filepath": shot, "format": "png"})
    subprocess.run(
        [sys.executable, str(HERE / "crop.py"), str(OUT / "compare.png"), *ids], cwd=OUT, check=True
    )
    print(OUT / "compare.png")


if __name__ == "__main__":
    main()
