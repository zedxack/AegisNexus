"""Background workload for the testbed (Stage 7, ADR 0007 section 7).

Realistic noise so that detection is not trivially easy:
  * web-01 : HTTP requests, rate = base * (1 + amp * sin(2*pi*t/period)) (compressed day/night)
             plus random bursts (Poisson arrivals, bounded length). Two kinds: cheap `GET /` and
             CPU-costly `GET /report` (nginx gzips ~100 KB per request)
  * db-01  : periodic SELECTs of varying size
  * file-01: periodic downloads of /sample.bin

Profile = name read every second from /run/loadgen/profile (written by the experiment runner;
falls back to $LOADGEN_PROFILE). A burst can be forced by writing "<seconds> <multiplier>" into
/run/loadgen/burst (consumed once). Targets that are down (fault injection!) are tolerated.
Only the standard library + asyncpg. Never touches anything but the three testbed services.
"""

import asyncio
import contextlib
import math
import os
import random
import time
from dataclasses import dataclass
from pathlib import Path

CONTROL_DIR = Path(os.environ.get("LOADGEN_CONTROL_DIR", "/run/loadgen"))
WEB = (os.environ.get("LOADGEN_WEB_HOST", "web-01"), 80)
DB = (os.environ.get("LOADGEN_DB_HOST", "db-01"), 5432)
FILE = (os.environ.get("LOADGEN_FILE_HOST", "file-01"), 8080)


@dataclass(frozen=True)
class Profile:
    web_rps: float  # mean `GET /` rate at the middle of the day/night cycle
    report_rps: (
        float  # mean `GET /report` (gzip, CPU-costly on the server) rate, same shape
    )
    amplitude: float  # 0..1 relative swing of the sine
    period_s: float  # compressed "day" length
    burst_per_min: float  # Poisson rate of random bursts
    burst_s: tuple[
        float, float
    ]  # burst length range (benign: must stay below the rule windows)
    burst_mult: float  # rate multiplier while a burst is on
    db_qps: float
    db_rows: tuple[int, int]
    dl_per_min: float


PROFILES: dict[str, Profile] = {
    "idle": Profile(0.5, 0.05, 0.0, 600, 0.0, (5, 10), 1.0, 0.05, (1_000, 5_000), 0.2),
    "normal": Profile(
        22, 3.3, 0.5, 900, 0.5, (8, 25), 2.5, 0.4, (50_000, 300_000), 20.0
    ),
    "busy": Profile(47, 7, 0.3, 900, 0.5, (8, 25), 1.8, 1.0, (150_000, 600_000), 40.0),
}


def cycle_angle(epoch_seconds: float, period_s: float) -> float:
    """Phase of the compressed "day" in radians, tied to the wall clock: (epoch mod period).

    The analyzer's seasonal buckets use the same definition (adaptive.detectors.bucket_of), so
    the load cycle stays aligned with them across loadgen restarts (ADR 0008 section 2.2)."""
    return 2 * math.pi * ((epoch_seconds % period_s) / period_s)


class State:
    def __init__(self) -> None:
        self.profile_name = os.environ.get("LOADGEN_PROFILE", "normal")
        self.burst_until = 0.0
        self.burst_mult = 1.0
        self.counts = {
            "web": 0,
            "web_err": 0,
            "db": 0,
            "db_err": 0,
            "dl": 0,
            "dl_err": 0,
        }

    @property
    def profile(self) -> Profile:
        return PROFILES[self.profile_name]

    def web_rate(self, base: float | None = None, now: float | None = None) -> float:
        p = self.profile
        wall = time.time() if now is None else now
        rate = (p.web_rps if base is None else base) * (
            1 + p.amplitude * math.sin(cycle_angle(wall, p.period_s))
        )
        return rate * (self.burst_mult if time.monotonic() < self.burst_until else 1.0)

    def report_rate(self) -> float:
        return self.web_rate(self.profile.report_rps)


async def control_loop(st: State) -> None:
    """Re-reads the profile name every second; consumes a forced-burst request."""
    while True:
        with contextlib.suppress(OSError):
            name = (CONTROL_DIR / "profile").read_text().strip()
            if name in PROFILES and name != st.profile_name:
                print(f"profile -> {name}", flush=True)
                st.profile_name = name
        with contextlib.suppress(OSError, ValueError):
            f = CONTROL_DIR / "burst"
            if f.exists():
                secs, mult = f.read_text().split()
                f.unlink()
                st.burst_until = time.monotonic() + float(secs)
                st.burst_mult = float(mult)
                print(f"forced burst {secs}s x{mult}", flush=True)
        await asyncio.sleep(1)


async def burst_loop(st: State) -> None:
    """Random benign bursts (Poisson arrivals)."""
    while True:
        p = st.profile
        if p.burst_per_min <= 0:
            await asyncio.sleep(2)
            continue
        await asyncio.sleep(random.expovariate(p.burst_per_min / 60))
        p = st.profile
        if p.burst_per_min > 0 and time.monotonic() >= st.burst_until:
            length = random.uniform(*p.burst_s)
            st.burst_until = time.monotonic() + length
            st.burst_mult = p.burst_mult


async def web_worker(
    st: State, workers: int, path: str = "/", report: bool = False
) -> None:
    extra = "Accept-Encoding: gzip\r\n" if report else ""
    req = (
        f"GET {path} HTTP/1.1\r\nHost: {WEB[0]}\r\n{extra}Connection: keep-alive\r\n\r\n"
    ).encode()
    reader: asyncio.StreamReader | None = None
    writer: asyncio.StreamWriter | None = None
    while True:
        rate = st.report_rate() if report else st.web_rate()
        await asyncio.sleep(random.expovariate(rate / workers) if rate > 0.01 else 1.0)
        try:
            if writer is None or reader is None:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(*WEB), 3
                )
            writer.write(req)
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 3)
            length, chunked = 0, False
            for line in head.lower().split(b"\r\n"):
                if line.startswith(b"content-length:"):
                    length = int(line.split(b":")[1])
                elif line.startswith(b"transfer-encoding:") and b"chunked" in line:
                    chunked = True
            if chunked:  # gzip responses of /report
                while True:
                    size = int(
                        (await asyncio.wait_for(reader.readuntil(b"\r\n"), 3)).strip(),
                        16,
                    )
                    await asyncio.wait_for(
                        reader.readexactly(size + 2), 3
                    )  # data + CRLF
                    if size == 0:
                        break
            elif length:
                await asyncio.wait_for(reader.readexactly(length), 3)
            st.counts["web"] += 1
        except (TimeoutError, OSError, asyncio.IncompleteReadError, ValueError):
            st.counts["web_err"] += 1
            if writer is not None:
                with contextlib.suppress(Exception):
                    writer.close()
            reader = writer = None
            await asyncio.sleep(1)


async def db_worker(st: State) -> None:
    import asyncpg

    conn = None
    while True:
        p = st.profile
        await asyncio.sleep(random.expovariate(p.db_qps) if p.db_qps > 0 else 1.0)
        try:
            if conn is None or conn.is_closed():
                conn = await asyncpg.connect(
                    host=DB[0],
                    port=DB[1],
                    user="loadgen",
                    database="postgres",
                    timeout=3,
                )
            n = random.randint(*p.db_rows)
            await asyncio.wait_for(
                conn.fetchval(
                    "SELECT count(*) + sum(g) FROM generate_series(1, $1) g", n
                ),
                10,
            )
            st.counts["db"] += 1
        except Exception:  # noqa: BLE001 - a load generator must survive any target failure
            st.counts["db_err"] += 1
            if conn is not None:
                with contextlib.suppress(Exception):
                    conn.terminate()
            conn = None
            await asyncio.sleep(1)


async def download_worker(st: State) -> None:
    req = f"GET /sample.bin HTTP/1.0\r\nHost: {FILE[0]}\r\n\r\n".encode()
    while True:
        p = st.profile
        await asyncio.sleep(
            random.expovariate(p.dl_per_min / 60) if p.dl_per_min > 0 else 1.0
        )
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(*FILE), 3)
            writer.write(req)
            await writer.drain()
            while await asyncio.wait_for(reader.read(65536), 10):
                pass
            writer.close()
            st.counts["dl"] += 1
        except (TimeoutError, OSError):
            st.counts["dl_err"] += 1
            await asyncio.sleep(1)


async def reporter(st: State) -> None:
    while True:
        await asyncio.sleep(60)
        print(
            f"profile={st.profile_name} web_rate={st.web_rate():.0f}/s "
            f"report_rate={st.report_rate():.1f}/s "
            + " ".join(f"{k}={v}" for k, v in st.counts.items()),
            flush=True,
        )


async def main() -> None:
    CONTROL_DIR.mkdir(parents=True, exist_ok=True)
    st = State()
    if st.profile_name not in PROFILES:
        raise SystemExit(
            f"unknown LOADGEN_PROFILE {st.profile_name!r}; one of {sorted(PROFILES)}"
        )
    workers = 4
    print(f"loadgen start, profile={st.profile_name}", flush=True)
    await asyncio.gather(
        control_loop(st),
        burst_loop(st),
        db_worker(st),
        download_worker(st),
        reporter(st),
        *(web_worker(st, workers) for _ in range(workers)),
        *(web_worker(st, 2, "/report", True) for _ in range(2)),
    )


if __name__ == "__main__":
    asyncio.run(main())
