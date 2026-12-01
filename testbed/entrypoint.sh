#!/bin/sh
# Starts the node's real service in the background and the agent as the main process.
# tini (PID 1) reaps zombies and forwards signals. If the service dies the agent keeps running,
# so the outage is visible as service.up = 0 (that is what the testbed is for).
set -eu

start_service() {
  case "$NODE_SERVICE" in
    nginx)
      mkdir -p /run/nginx
      nginx -g 'daemon off;' &
      ;;
    postgres)
      PGDATA=/var/lib/postgresql/data
      mkdir -p "$PGDATA" /run/postgresql
      chown -R postgres:postgres /var/lib/postgresql /run/postgresql
      chmod 700 "$PGDATA"
      # WARNING: trust auth (no password) - acceptable ONLY because the testbed network is isolated.
      if [ ! -s "$PGDATA/PG_VERSION" ]; then
        su-exec postgres initdb -D "$PGDATA" --auth=trust >/dev/null
      fi
      # The loadgen container (Stage 7) queries this server over the testbed network with a
      # dedicated NON-superuser role `loadgen`, trust auth from the attached subnet only (the
      # superuser `postgres` stays local-only). The role is created once the server is up.
      grep -q '^host postgres loadgen samenet trust' "$PGDATA/pg_hba.conf" \
        || echo 'host postgres loadgen samenet trust' >> "$PGDATA/pg_hba.conf"
      (
        until su-exec postgres pg_isready -q; do sleep 1; done
        su-exec postgres psql -d postgres -qAt \
          -c "SELECT 1 FROM pg_roles WHERE rolname = 'loadgen'" | grep -q 1 \
          || su-exec postgres psql -d postgres -q -c "CREATE ROLE loadgen LOGIN"
      ) &
      su-exec postgres postgres -D "$PGDATA" -c listen_addresses='*' &
      ;;
    httpd)
      httpd -f -p 8080 -h /srv/files &
      ;;
    *)
      echo "unknown NODE_SERVICE=$NODE_SERVICE" >&2
      exit 1
      ;;
  esac
}

start_service
SERVICE_PID=$!

python -m aegis_agent --config /etc/aegis-agent/agent.yml &
AGENT_PID=$!

stop() {
  kill -TERM "$AGENT_PID" "$SERVICE_PID" 2>/dev/null || true
  wait "$AGENT_PID" 2>/dev/null || true
  wait "$SERVICE_PID" 2>/dev/null || true
  exit 0
}
trap stop TERM INT

wait "$AGENT_PID"
