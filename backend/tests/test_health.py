from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_is_ok_without_database() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_data_health_reports_both_files(migrated_engine: object) -> None:
    from app.db import get_engine

    get_engine.cache_clear()
    response = client.get("/health/data")
    body = response.json()
    # The test reference.db has the schema but no Pokémon until a test seeds some.
    assert response.status_code == 503
    assert body["reference_ready"] is False and body["user_data_ready"] is True
    assert body["pokemon"] == 0 and body["sqlite_version"]
