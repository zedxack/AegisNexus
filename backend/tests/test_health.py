import httpx

from app.core.config import get_settings


async def test_health_reports_real_database_ok(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "version": get_settings().app_version,
        "database": "ok",
    }
