"""Split a multi-creature model into whole pieces in the open Blender (see split_blender.py):
python tools/blender/split.py 102 6      # Exeggcute: six eggs  ->  assets/rigged/102.glb"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

dex, count = sys.argv[1], sys.argv[2]
code = (HERE / "split_blender.py").read_text(encoding="utf-8")
code = (
    code.replace("__ROOT__", HERE.parents[1].as_posix())
    .replace("__ID__", dex)
    .replace("__COUNT__", count)
)
result = bmcp.call("execute_code", {"code": code})
print(
    result.get("result", {}).get("result", result)[-400:]
    if isinstance(result.get("result"), dict)
    else result
)
