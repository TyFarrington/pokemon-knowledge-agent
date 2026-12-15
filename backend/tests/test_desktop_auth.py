from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app.desktop_auth import DesktopTokenMiddleware

TOKEN = "per-launch-token"

app = FastAPI()
app.add_middleware(DesktopTokenMiddleware, token=TOKEN)


@app.get("/ping")
def ping() -> dict[str, str]:
    return {"ok": "yes"}


@app.get("/stream")
def stream() -> StreamingResponse:
    return StreamingResponse(iter(["a", "b", "c"]), media_type="text/event-stream")


client = TestClient(app)


def test_rejects_missing_token() -> None:
    response = client.get("/ping")
    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}


def test_rejects_wrong_token() -> None:
    assert client.get("/ping", headers={"x-pka-token": "guess"}).status_code == 401


def test_rejects_token_in_query_string() -> None:
    assert client.get("/ping", params={"x-pka-token": TOKEN}).status_code == 401


def test_accepts_correct_token() -> None:
    response = client.get("/ping", headers={"X-PKA-Token": TOKEN})
    assert response.status_code == 200
    assert response.json() == {"ok": "yes"}


def test_streams_pass_through() -> None:
    response = client.get("/stream", headers={"x-pka-token": TOKEN})
    assert response.status_code == 200
    assert response.text == "abc"


def test_desktop_backend_never_reads_a_dotenv_file() -> None:
    # A fresh interpreter, as the desktop app starts it: config must not load any .env, so keys
    # only ever come from the OS credential store there. Dev runs (no token) still read .env.
    import os
    import subprocess
    import sys

    probe = "from app import config; print(config.ENV_FILE)"
    base = {k: v for k, v in os.environ.items() if k != "DESKTOP_API_TOKEN"}

    def env_file(extra: dict[str, str]) -> str:
        run = subprocess.run([sys.executable, "-c", probe], env=base | extra,
                             capture_output=True, text=True, check=True)  # fmt: skip
        return run.stdout.strip()

    assert env_file({"DESKTOP_API_TOKEN": "per-launch-token"}) == "None"
    assert env_file({}).endswith(".env")
