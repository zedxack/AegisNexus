#!/usr/bin/env bash
# Fault injection for the testbed.   scripts/fault.sh <node> cpu|mem|disk|stop-service <seconds>
#
#   cpu           busy loop (one core; the node is limited to 0.5 CPU => cpu.percent ~100)
#   mem           allocates + touches memory up to ~93% of the container's cgroup limit
#   disk          fills the 32 MB tmpfs /data (reported as disk.used_percent label /data) to 100%
#   stop-service  kills the node's service (nginx / postgres / httpd), restarts it afterwards
#
# Everything runs INSIDE the testbed container and cleans up after itself (also on Ctrl-C /
# kill of this script): burner killed, fill file deleted, service restarted.
# Prints start/end timestamps in UTC.  Needs `make testbed-up`.
set -euo pipefail

usage() {
  echo "usage: $0 <web-01|db-01|file-01> <cpu|mem|disk|stop-service> <seconds 1..3600>" >&2
  exit 64
}
[[ $# -eq 3 ]] || usage
node=$1 kind=$2 secs=$3
if ! [[ $secs =~ ^[0-9]+$ ]] || ((secs < 1 || secs > 3600)); then usage; fi

case $node in
  web-01)  service=nginx;    start_cmd="nginx -g 'daemon off;'" ;;
  db-01)   service=postgres; start_cmd="su-exec postgres postgres -D /var/lib/postgresql/data -c listen_addresses='*'" ;;
  file-01) service=httpd;    start_cmd="httpd -f -p 8080 -h /srv/files" ;;
  *) usage ;;
esac
case $kind in cpu | mem | disk | stop-service) ;; *) usage ;; esac

c="aegisnexus-testbed-${node}-1"
[[ $(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null) == true ]] || {
  echo "error: container $c is not running (make testbed-up)" >&2
  exit 1
}
dx() { docker exec "$c" "$@"; }
ts() { date -u +%Y-%m-%dT%H:%M:%SZ; }
MARK=aegis-fault   # appears in the command line of every injected process (pkill -f)

service_running() { dx sh -c "ps -o stat=,comm= | awk '\$1 !~ /^Z/ && \$2 == \"$service\" {f=1} END {exit !f}'"; }

cleanup() {
  case $kind in
    cpu | mem) dx pkill -f "$MARK" 2>/dev/null || true ;;
    disk)
      dx pkill -f "$MARK" 2>/dev/null || true # the python holder survives a killed docker-exec client
      dx rm -f /data/aegis-fault.fill 2>/dev/null || true
      ;;
    stop-service)
      if ! service_running 2>/dev/null; then
        docker exec -d "$c" sh -c "$start_cmd" || true
      fi
      ;;
  esac
}
trap cleanup EXIT
trap 'exit 130' INT TERM

echo "fault=$kind node=$node duration=${secs}s"
echo "start_utc=$(ts)"
case $kind in
  cpu)
    # `timeout` makes the burner self-limiting even if this script is killed hard.
    dx timeout "$secs" sh -c "while :; do :; done # $MARK" || true
    ;;
  mem)
    dx python -c "
# $MARK
import time
try:
    limit = int(open('/sys/fs/cgroup/memory.max').read())
except ValueError:
    limit = 256 * 1024 * 1024
current = int(open('/sys/fs/cgroup/memory.current').read())
want = max(0, int(limit * 0.93) - current)
buf = bytearray(want)
buf[::4096] = b'\x01' * len(buf[::4096])   # touch every page so it is really resident
print(f'allocated {want // 2**20} MiB (limit {limit // 2**20} MiB)', flush=True)
time.sleep($secs)
" || true
    ;;
  disk)
    dx sh -c "dd if=/dev/zero of=/data/aegis-fault.fill bs=1M 2>/dev/null; df -m /data | tail -1; python -c 'import sys, time; time.sleep(int(sys.argv[1]))' $secs $MARK" || true
    ;;
  stop-service)
    # `pkill -x` does not match nginx (it rewrites its process title); select by comm via ps.
    dx sh -c "ps -o pid=,comm= | awk '\$2 == \"$service\" {print \$1}' | xargs -r kill"
    echo "killed $service"
    sleep "$secs"
    ;;
esac
cleanup
trap - EXIT
echo "end_utc=$(ts)"
