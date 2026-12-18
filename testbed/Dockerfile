# One image per testbed node: a real service + the AegisNexus agent in ONE container.
# Build context = repository root (needs agent/).
FROM python:3.12-alpine AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
RUN apk add --no-cache tini su-exec \
 && pip install --no-cache-dir uv==0.13.10

WORKDIR /opt/agent
COPY agent/pyproject.toml agent/uv.lock agent/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY agent/aegis_agent ./aegis_agent
RUN uv sync --frozen --no-dev
ENV PATH="/opt/agent/.venv/bin:$PATH"

COPY testbed/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh && mkdir -m 700 /var/lib/aegis-agent
ENTRYPOINT ["/sbin/tini", "--", "/entrypoint.sh"]

# --- web-01: nginx ---------------------------------------------------------------
FROM base AS web
RUN apk add --no-cache nginx
COPY testbed/nodes/web/nginx.conf /etc/nginx/nginx.conf
# ~100 KB of base64 text (compresses poorly => gzip costs real CPU); used by the loadgen /report
RUN mkdir -p /srv/www && head -c 75000 /dev/urandom | base64 > /srv/www/report.txt
COPY testbed/nodes/web/agent.yml /etc/aegis-agent/agent.yml
ENV NODE_SERVICE=nginx

# --- db-01: PostgreSQL (Alpine package) -----------------------------------------------
FROM base AS db
RUN apk add --no-cache postgresql
COPY testbed/nodes/db/agent.yml /etc/aegis-agent/agent.yml
ENV NODE_SERVICE=postgres

# --- file-01: busybox httpd serving /srv/files ----------------------------------------
FROM base AS file
RUN apk add --no-cache busybox-extras && mkdir -p /srv/files && head -c 2097152 /dev/urandom > /srv/files/sample.bin \
 && echo "AegisNexus testbed file server" > /srv/files/README.txt
COPY testbed/nodes/file/agent.yml /etc/aegis-agent/agent.yml
ENV NODE_SERVICE=httpd
