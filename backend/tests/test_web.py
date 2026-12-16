"""Stage 10b: the dashboard bundle is served from the API origin (SPA fallback, no traversal)."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest_asyncio

from app.db.session import dispose_engine
from app.main import create_app


@pytest_asyncio.fixture
async def web(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>SPA</title>")
    (dist / "assets" / "app-abc123.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("outside the static root")
    transport = httpx.ASGITransport(app=create_app(dist))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await dispose_engine()  # like conftest's api/client: never reuse a closed loop's pool


async def test_root_and_client_routes_get_index_html_uncached(web: httpx.AsyncClient) -> None:
    for path in ("/", "/incidents/9f1c", "/servers/db-01", "/servers/db-01.corp.lan"):
        r = await web.get(path)
        assert r.status_code == 200 and "<title>SPA</title>" in r.text, path
        assert r.headers["cache-control"] == "no-cache"


async def test_hashed_assets_are_immutable(web: httpx.AsyncClient) -> None:
    r = await web.get("/assets/app-abc123.js")
    assert r.status_code == 200 and "immutable" in r.headers["cache-control"]


async def test_missing_asset_is_404_not_html(web: httpx.AsyncClient) -> None:
    for path in ("/assets/nope.js", "/assets/nope", "/favicon.ico", "/robots.txt"):
        assert (await web.get(path)).status_code == 404, path


async def test_head_and_odd_paths(web: httpx.AsyncClient) -> None:
    r = await web.head("/")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert (await web.get("/a%00b")).status_code == 404  # NUL byte: 404, not a 500


async def test_unknown_api_path_stays_json_404(web: httpx.AsyncClient) -> None:
    r = await web.get("/api/v1/nope")
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
    assert (await web.get("/api/v1/health")).status_code == 200  # the real API still wins


async def test_no_path_traversal_out_of_the_static_root(web: httpx.AsyncClient) -> None:
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"):
        r = await web.get(path)
        assert "outside the static root" not in r.text, path


async def test_security_headers_forbid_every_external_origin(web: httpx.AsyncClient) -> None:
    r = await web.get("/")
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "http" not in csp  # no CDN/analytics origin anywhere
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert r.headers["x-content-type-options"] == "nosniff"


async def test_nothing_is_mounted_without_a_build(tmp_path: Path) -> None:
    transport = httpx.ASGITransport(app=create_app(tmp_path / "missing"))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        assert (await c.get("/")).status_code == 404
