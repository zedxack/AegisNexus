"""Serves the built dashboard (Stage 10b, ADR 0010 s.10) from the same origin as the API.

`dist/` is produced by the Docker frontend build stage and copied to `static_dir`. When that
directory has no index.html (plain dev/test runs) nothing is mounted and only /api/v1 exists.
"""

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response

# No CDN, no inline script, nothing cross-origin: the dashboard must work offline (ADR 0010 s.10).
# No 'unsafe-inline' at all: React applies `style` props through the CSSOM (allowed by CSP), and
# the build emits only external .js/.css files. The e2e run fails on any CSP console error.
_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
_IMMUTABLE = "public, max-age=31536000, immutable"  # /assets/* file names carry a content hash
# A missing path with one of these extensions is a missing FILE (404), anything else is a client
# route for the SPA, e.g. /servers/db-01.lan (a hostname may contain dots).
_FILE_EXTENSIONS = frozenset(
    {"js", "mjs", "css", "map", "html", "json", "txt", "svg", "png", "jpg", "ico", "webp",
     "woff", "woff2", "ttf"}
)  # fmt: skip


def _file(path: Path, cache: str) -> FileResponse:
    return FileResponse(path, headers={**_SECURITY_HEADERS, "Cache-Control": cache})


def mount_dashboard(app: FastAPI, static_dir: Path) -> bool:
    root = static_dir.resolve()
    index = root / "index.html"
    if not index.is_file():
        return False

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def dashboard(path: str, request: Request) -> Response:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not Found")  # unknown API route: JSON 404, never the SPA
        try:
            candidate = (root / path).resolve()
            found = bool(path) and candidate.is_relative_to(root) and candidate.is_file()
        except (OSError, ValueError):  # e.g. an embedded NUL byte: not a file we serve
            raise HTTPException(404, "Not Found") from None
        if found:
            return _file(candidate, _IMMUTABLE if path.startswith("assets/") else "no-cache")
        last = path.rsplit("/", 1)[-1]
        if path.startswith("assets/") or last.rsplit(".", 1)[-1].lower() in _FILE_EXTENSIONS:
            raise HTTPException(404, "Not Found")  # a missing file must 404, not return HTML
        return _file(index, "no-cache")  # client-side route: the SPA decides what to render

    return True
