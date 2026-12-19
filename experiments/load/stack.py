"""Disposable Compose scope. Use the normal services, TLS and three real testbed agents."""

import asyncio
import hashlib
import json
import os
import secrets
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import asyncpg
from app.core.config import get_settings
from app.experiments.runner import EXPERIMENT_LOCK_KEY

ROOT = Path(__file__).resolve().parents[2]
REAL = {"web-01": "web", "db-01": "db", "file-01": "file"}
MODEL = "aegisnexus-assistant-llm-1"


async def command(*args, env=None):
    proc = await asyncio.create_subprocess_exec(
        *args, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        output, _ = await proc.communicate()
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        raise
    if proc.returncode:
        # Compose/SQL diagnostics may contain credentials. Report only command and exit status.
        raise RuntimeError(f"{args[0]} {args[1]} exited {proc.returncode}")
    return output.decode().strip()


async def locked(db):
    if not await db.fetchval("SELECT pg_try_advisory_lock($1)", EXPERIMENT_LOCK_KEY):
        raise RuntimeError("another experiment owns the run lock")
    if await db.fetchval("SELECT count(*) FROM experiment_runs WHERE status='running'"):
        raise RuntimeError("experiment_runs contains a running experiment")


def observed(name, folder):
    trace = folder / (name + ".jsonl")
    trace.touch(mode=0o600)
    # Parent stays 0700. Only this empty measurement file is bind-mounted writable.
    trace.chmod(0o666)
    return {
        "volumes": [
            f"{ROOT}/experiments/load/observer:/l1:ro",
            f"{trace}:/tmp/l1.jsonl",
        ],
        "environment": {
            "PYTHONPATH": ("/l1:/app" if name == "analyzer" else "/l1:/opt/agent"),
            "L1_TRACE": "/tmp/l1.jsonl",
        },
    }


@asynccontextmanager
async def stack():
    conf = get_settings()
    live = await asyncpg.connect(
        host=conf.postgres_host,
        port=conf.postgres_port,
        user=conf.postgres_user,
        password=conf.postgres_password,
        database=conf.postgres_db,
    )
    project = "aegisl1" + uuid4().hex[:12]
    web = project + "-nodes"
    db = None
    restart_model = False
    with tempfile.TemporaryDirectory(prefix="aegis-l1-") as scratch:
        folder = Path(scratch)
        # All interpolation inputs come from this process, never the operator's .env.
        env = {
            k: os.environ[k]
            for k in (
                "PATH",
                "HOME",
                "DOCKER_HOST",
                "DOCKER_CONTEXT",
                "XDG_RUNTIME_DIR",
            )
            if k in os.environ
        }
        env.update(
            POSTGRES_USER="load_owner",
            POSTGRES_DB="aegis_l1",
            POSTGRES_PORT="0",
            BACKEND_PORT="0",
            PROXY_HTTP_PORT="0",
            PROXY_HTTPS_PORT="0",
            PROXY_UID=str(os.getuid()),
            PROXY_GID=str(os.getgid()),
            AUTOREMEDIATION_ENABLED="false",
            ASSISTANT_ENABLED="false",
        )
        for k in (
            "POSTGRES_PASSWORD",
            "ANALYZER_DB_PASSWORD",
            "RESPONDER_DB_PASSWORD",
            "BACKEND_DB_PASSWORD",
            "WEB_01_TOKEN",
            "DB_01_TOKEN",
            "FILE_01_TOKEN",
        ):
            env[k] = secrets.token_urlsafe(32)
        svc = {
            n: {"image": "aegis-l1-backend:local"}
            for n in ("backend", "analyzer", "responder", "migrate")
        }
        svc["analyzer"].update(observed("analyzer", folder))
        nodes = {
            n: {"image": "aegisnexus-testbed-" + n, **observed(n, folder)} for n in REAL
        }
        nodes["loadgen"] = {"image": "aegisnexus-testbed-loadgen"}
        for n in REAL:
            nodes[n]["volumes"].append(
                f"{ROOT}/agent/aegis_agent:/opt/agent/aegis_agent:ro"
            )
        (folder / "app.json").write_text(json.dumps({"services": svc}))
        (folder / "nodes.json").write_text(
            json.dumps(
                {
                    "services": nodes,
                    "networks": {
                        "default": {"external": True, "name": project + "_default"}
                    },
                }
            )
        )

        def compose(proj, base, overlay):
            return (
                "docker",
                "compose",
                "-p",
                proj,
                "--env-file",
                "/dev/null",
                "-f",
                str(ROOT / "deploy" / base),
                "-f",
                str(folder / overlay),
            )

        app = compose(project, "docker-compose.yml", "app.json")
        bed = compose(web, "docker-compose.testbed.yml", "nodes.json")
        try:
            await locked(live)
            running = (
                await command("docker", "ps", "--format", "{{.Names}}")
            ).splitlines()
            if MODEL in running:
                restart_model = True
                await command("docker", "stop", MODEL)
            print("Experiment lock held; assistant-llm off", flush=True)
            await command(
                *app,
                "up",
                "-d",
                "--no-build",
                "--wait",
                "proxy",
                "analyzer",
                "responder",
                env=env,
            )

            async def port(service, internal):
                address = await command(*app, "port", service, internal, env=env)
                if not address.startswith("127.0.0.1:"):
                    raise RuntimeError("expected loopback port")
                return int(address.split(":")[-1])

            db = await asyncpg.connect(
                host="127.0.0.1",
                port=await port("db", "5432"),
                database="aegis_l1",
                user="load_owner",
                password=env["POSTGRES_PASSWORD"],
            )
            await locked(db)
            for node, role in REAL.items():
                token = env[node.upper().replace("-", "_") + "_TOKEN"]
                await db.execute(
                    "INSERT INTO servers(hostname,role,agent_token_hash) VALUES($1,$2,$3)",
                    node,
                    role,
                    hashlib.sha256(token.encode()).hexdigest(),
                )
            await command(*bed, "up", "-d", "--no-build", env=env)
            url = f"https://localhost:{await port('proxy', '8443')}"
            for _ in range(75):
                if all(
                    (folder / (n + ".jsonl")).stat().st_size
                    for n in (*REAL, "analyzer")
                ):
                    break
                await asyncio.sleep(1)
            else:
                raise RuntimeError(
                    "missing observer traces: "
                    + ", ".join(
                        n
                        for n in (*REAL, "analyzer")
                        if not (folder / (n + ".jsonl")).stat().st_size
                    )
                )
            yield db, project, web, folder, url
        finally:
            try:
                if db is not None:
                    await db.close()
                try:
                    await command(*bed, "down", "-v", env=env)
                finally:
                    await command(*app, "down", "-v", env=env)
            finally:
                try:
                    if restart_model:
                        await command("docker", "start", MODEL)
                finally:
                    await live.close()
