# Speech service of the assistant (optional, ADR 0012). The models are mounted, never in the image.
FROM python:3.12-slim

RUN apt-get update && apt-get -y --no-install-recommends upgrade && rm -rf /var/lib/apt/lists/*

# onnxruntime's official builds report usage by default; the network has no route out anyway.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    ORT_DISABLE_TELEMETRY=1
RUN pip install --no-cache-dir uv==0.13.10

WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY aegis_voice ./aegis_voice

ENV PATH="/app/.venv/bin:$PATH" HOME=/tmp
RUN useradd --system --uid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin aegis
USER 10001:10001
EXPOSE 8080
CMD ["uvicorn", "aegis_voice.server:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
