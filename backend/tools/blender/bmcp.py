"""Tiny client for the BlenderMCP add-on socket (localhost:9876), so this session can drive the
visible Blender window before the MCP tools load. Usage:

    python bmcp.py get_scene_info
    python bmcp.py execute_code path/to/script.py
"""

import json
import socket
import sys


def call(kind: str, params: dict | None = None, timeout: float = 600.0) -> dict:
    with socket.create_connection(("127.0.0.1", 9876), timeout=timeout) as sock:
        sock.sendall(json.dumps({"type": kind, "params": params or {}}).encode())
        buf = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf += chunk
            try:
                return json.loads(buf)
            except json.JSONDecodeError:
                continue
    return json.loads(buf)


if __name__ == "__main__":
    kind = sys.argv[1]
    params = {}
    if kind == "execute_code":
        with open(sys.argv[2], encoding="utf-8") as f:
            params = {"code": f.read()}
    print(json.dumps(call(kind, params), indent=1)[:4000])
