"""Run the four L1 plateaus and retain only non-secret measurements."""

import argparse
import asyncio
import json
import secrets
import signal
import ssl
from datetime import UTC, datetime
from uuid import uuid4

import httpx
from app.auth.passwords import hash_password
from measure import phase
from simulator import cleanup, register
from stack import ROOT, stack


async def measure(scope, targets=(0, 10, 50, 100)):
    db, _, _, _, url = scope
    out = (
        ROOT / "experiments/results" / datetime.now(UTC).strftime("load-%Y%m%dT%H%M%SZ")
    )
    out.mkdir()
    print("Results:", out.relative_to(ROOT), flush=True)
    marker = "l1-" + uuid4().hex
    pw = secrets.token_urlsafe(32)
    await db.execute(
        "INSERT INTO users(username,role,password_hash) VALUES('l1-viewer','viewer',$1)",
        hash_password(pw),
    )
    tls = ssl.create_default_context(cafile=ROOT / "deploy/certs/ca.pem")
    tokens = {}
    try:
        async with (
            httpx.AsyncClient(base_url=url, verify=tls, trust_env=False) as dashboard,
            httpx.AsyncClient(base_url=url, verify=tls, trust_env=False) as agents,
        ):
            auth = await dashboard.post(
                "/api/v1/auth/login", json={"username": "l1-viewer", "password": pw}
            )
            auth.raise_for_status()
            for target in targets:
                names = [f"sim-{i:03d}" for i in range(len(tokens) + 1, target + 1)]
                tokens.update(await register(db, names, marker))
                print(
                    f"Starting 3 + {target} at {datetime.now(UTC).isoformat()}",
                    flush=True,
                )
                result = await phase(scope, dashboard, agents, tokens)
                (out / f"stage-{target:03d}.json").write_text(
                    json.dumps(result, indent=2) + "\n"
                )
                print(
                    f"Finished 3 + {target}: {result['elapsed_s']} s, "
                    f"{result['ingest']['errors']} errors, MTTD {result['mttd_s']} s, "
                    f"boundary={result['boundary']}",
                    flush=True,
                )
                if result["boundary"] or result["quality_issues"]:
                    break
    finally:
        removed = await cleanup(db, marker)
        retained = await db.fetchval(
            "SELECT count(*) FROM servers WHERE hostname=ANY($1::text[])",
            ["web-01", "db-01", "file-01"],
        )
        if retained != 3 or removed != len(tokens):
            raise RuntimeError("simulation cleanup count mismatch")
        print(
            f"Removed {removed} registered simulations; all 3 testbed identities retained",
            flush=True,
        )


async def main(targets):
    task = asyncio.current_task()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    async with stack() as scope:
        await measure(scope, targets)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--virtual", type=int, metavar="N", help="run only 3 + N servers (0..100)"
    )
    args = parser.parse_args()
    if args.virtual is not None and not 0 <= args.virtual <= 100:
        parser.error("--virtual must be in 0..100")
    asyncio.run(main((args.virtual,) if args.virtual is not None else (0, 10, 50, 100)))
