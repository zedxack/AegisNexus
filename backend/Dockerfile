# Build context is the REPO ROOT (see deploy/docker-compose.yml): the image also contains the
# built dashboard. Node exists only in the first stage; the runtime image has no Node.
FROM node:24-alpine AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim

# Stage 12a: pick up the distribution's security fixes that are newer than the base image (trivy found
# fixable HIGH findings in openssl, glibc and zstd). Runs as root during the build only.
RUN apt-get update && apt-get -y --no-install-recommends upgrade && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
RUN pip install --no-cache-dir uv==0.13.10

WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/alembic.ini ./
COPY backend/alembic ./alembic
COPY backend/app ./app
COPY --from=frontend /frontend/dist /app/static

ENV PATH="/app/.venv/bin:$PATH"
# Stage 12a: no process in this image runs as root. The code stays root-owned and read-only for it;
# compose also mounts the root filesystem read-only (only /tmp is writable).
RUN useradd --system --uid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin aegis
USER 10001:10001
ENV HOME=/tmp
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
