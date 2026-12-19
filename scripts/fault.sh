#!/usr/bin/env bash
# Fault injection for the testbed.   scripts/fault.sh <node> cpu|mem|disk|stop-service <seconds>
#
#   cpu           busy loop (one core; the node is limited to 0.5 CPU => cpu.percent ~100)
#   mem           allocates + touches memory up to ~93% of the container's cgroup limit
#   disk          fills the 32 MB tmpfs /data immediately, or gradually with ramp_kib_per_sec=N
#   stop-service  kills the node's service (nginx / postgres / httpd), restarts it afterwards
#
# Held-out kinds (Stage 9; payloads come from backend/app/experiments/faultcode.py, needs `uv`):
#   cpu-mem       +cpu_percent CPU and mem.percent -> mem_percent at the same time (below the rules)
#   disk-io       ~target_mbps MB/s read + write on a bounded file in /var/tmp (disk is not filled)
#   net-burst     ~target_mbps MB/s of egress UDP towards the loadgen container
#   mem-sawtooth  repeated leak (to high_percent over 80 % of period_seconds) and release
#   optional parameters: scripts/fault.sh web-01 cpu-mem 120 cpu_percent=25 mem_percent=50
#
# FAULT_TESTBED_PROJECT selects an isolated Compose testbed (default: aegisnexus-testbed).
# Everything runs INSIDE the testbed container and cleans up after itself (also on Ctrl-C /
# kill of this script): burner killed, fill file deleted, service restarted.
# Prints start/end timestamps in UTC.  Needs `make testbed-up`.
set -euo pipefail

usage() {
  echo "usage: $0 <web-01|db-01|file-01> <cpu|mem|disk|stop-service|cpu-mem|disk-io|net-burst|mem-sawtooth> <seconds 1..3600> [key=value ...]" >&2
  exit 64
}
[[ $# -ge 3 ]] || usage
node=$1 kind=$2 secs=$3
shift 3
extra=("$@")
if ! [[ $secs =~ ^[0-9]+$ ]] || ((secs < 1 || secs > 3600)); then usage; fi

case $node in
  web-01)  service=nginx;    start_cmd="nginx -g 'daemon off;'" ;;
  db-01)   service=postgres; start_cmd="su-exec postgres postgres -D /var/lib/postgresql/data -c listen_addresses='*'" ;;
  file-01) service=httpd;    start_cmd="httpd -f -p 8080 -h /srv/files" ;;
  *) usage ;;
esac
case $kind in cpu | mem | disk | stop-service | cpu-mem | disk-io | net-burst | mem-sawtooth) ;; *) usage ;; esac
case $kind in
  cpu | mem | stop-service) [[ ${#extra[@]} -eq 0 ]] || usage ;;
  disk)
    ramp=0
    if ((${#extra[@]})); then
      [[ ${#extra[@]} -eq 1 && ${extra[0]} =~ ^ramp_kib_per_sec=([1-9][0-9]{0,3})$ ]] || usage
      ramp=${BASH_REMATCH[1]}
      ((ramp <= 1024)) || usage
    fi
    ;;
esac

project=${FAULT_TESTBED_PROJECT:-aegisnexus-testbed}
[[ $project =~ ^[a-z0-9][a-z0-9_-]*$ ]] || usage
c="${project}-${node}-1"
[[ $(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null) == true ]] || {
  echo "error: container $c is not running (make testbed-up)" >&2
  exit 1
}
dx() { docker exec "$c" "$@"; }
ts() { date -u +%Y-%m-%dT%H:%M:%SZ; }
MARK=aegis-fault   # appears in the command line of legacy injected processes (pkill -f)
if [[ $kind == disk ]] && ((ramp)); then
  MARK="aegis-forecast-ramp-$(</proc/sys/kernel/random/uuid)"
fi

service_running() { dx sh -c "ps -o stat=,comm= | awk '\$1 !~ /^Z/ && \$2 == \"$service\" {f=1} END {exit !f}'"; }

cleanup() {
  case $kind in
    cpu | mem | cpu-mem | net-burst | mem-sawtooth) dx pkill -f "$MARK" 2>/dev/null || true ;;
    disk-io)
      dx pkill -f "$MARK" 2>/dev/null || true
      dx rm -f /var/tmp/aegis-fault-io.bin 2>/dev/null || true
      ;;
    disk)
      dx pkill -f "$MARK" 2>/dev/null || true # the holder can survive a killed docker-exec client
      if ((!ramp)); then dx rm -f /data/aegis-fault.fill 2>/dev/null || true; fi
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
    if ((ramp)); then
      dx python -c '
import errno
import signal
import sys
import tempfile
import time

def terminate(_signum, _frame):
    raise SystemExit(143)

signal.signal(signal.SIGTERM, terminate)
with open("/proc/mounts") as mounts:
    if not any(fields[1:3] == ["/data", "tmpfs"] for fields in (line.split() for line in mounts)):
        raise SystemExit("disk ramp requires the testbed /data tmpfs")
duration, rate = map(int, sys.argv[1:3])
block = bytes(rate * 1024)
end = time.monotonic() + duration
with tempfile.NamedTemporaryFile(dir="/data", prefix=".aegis-forecast-", buffering=0) as out:
    while time.monotonic() < end:
        tick = time.monotonic()
        try:
            if out.write(block) < len(block):
                break
        except OSError as error:
            if error.errno != errno.ENOSPC:
                raise
            break
        time.sleep(max(0, min(end, tick + 1) - time.monotonic()))
    time.sleep(max(0, end - time.monotonic()))
' "$secs" "$ramp" "$MARK"
    else
      dx sh -c "dd if=/dev/zero of=/data/aegis-fault.fill bs=1M 2>/dev/null; df -m /data | tail -1; python -c 'import sys, time; time.sleep(int(sys.argv[1]))' $secs $MARK" || true
    fi
    ;;
  cpu-mem | disk-io | net-burst | mem-sawtooth)
    root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
    code=$(cd "$root/backend" && uv run --quiet python -m app.experiments.faultcode "$kind" "$secs" "${extra[@]}") || exit 64
    dx python -c "$code" || true # the marker is in argv, so `pkill -f` (cleanup) finds it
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
