import httpx
import pytest

from app.core.config import get_settings
from app.db.session import dispose_engine


async def test_health_reports_real_database_ok(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "version": get_settings().app_version,
        "database": "ok",
    }


async def test_health_degraded_503_when_database_unreachable(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Point settings at a closed port; the real SQLAlchemy/asyncpg stack must fail to connect.
    await dispose_engine()
    monkeypatch.setenv("POSTGRES_PORT", "1")
    get_settings.cache_clear()
    try:
        resp = await client.get("/api/v1/health")
    finally:
        await dispose_engine()
        monkeypatch.undo()
        get_settings.cache_clear()
    assert resp.status_code == 503
    assert resp.json()["status"] == "degraded"
    assert resp.json()["database"] == "error"
