from fastapi.testclient import TestClient

from app.main import app


def test_requests_addressed_to_another_host_are_refused() -> None:
    # DNS rebinding: the attacker's domain resolves to 127.0.0.1, but the browser still sends it
    # as Host. Refused before any route runs, whether or not a desktop token is configured.
    client = TestClient(app)
    for host in (
        "evil.example",
        "evil.example:8000",
        "127.0.0.1.evil.example",
        "localhost.evil.example",
    ):
        assert client.get("/health", headers={"host": host}).status_code == 400, host


def test_requests_addressed_to_this_computer_pass_the_host_check() -> None:
    client = TestClient(app)
    for host in ("localhost:8000", "127.0.0.1:51234", "[::1]:8000", "localhost"):
        assert client.get("/health", headers={"host": host}).status_code != 400, host
