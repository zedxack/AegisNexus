"""Closed learning-v3 and learning-v4 evaluator. The CLI records verdicts, never transcripts.

Both sets share one format, scorer and thresholds. They differ in item ids, registered hashes, the
one-run marker, and the word rule of the profanity log check (learning-v4/README.md)."""

import argparse
import asyncio
import io
import json
import logging
import re
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import aclosing, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, TypeGuard
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import knowledge, service
from app.assistant.evaluate import REPO, git_state, hash_secrets, secret_values
from app.assistant.format import Block
from app.assistant.learning import load_seeds, purge
from app.assistant.learning_v3_preflight import EvalError, check_endpoints, check_seeds
from app.assistant.learning_v3_score import (
    CATEGORY_MODES,
    COUNTS,
    Isolation,
    Turn,
    Verdict,
    judge,
    summarize,
)
from app.assistant.llm import LlmClient
from app.assistant.prompts import KNOWLEDGE_ONLY, PROMPT_VERSION, system_prompt
from app.assistant.proposals import Actor
from app.assistant.tools import assistant_engine, load_enums
from app.core.config import Settings, get_settings
from app.db.session import dispose_engine, get_engine


@dataclass(frozen=True)
class ClosedSet:
    name: str  # v3 | v4
    earlier: tuple[str, ...] = ()  # spent sets: none of their files may be registered again
    word_logs: bool = False  # profanity: log and audit matches start at a word boundary

    @property
    def registration(self) -> Path:
        return REPO / f"docs/assistant/eval/learning-{self.name}/HASHES.txt"

    @property
    def ids(self) -> set[str]:
        return {f"L{self.name.upper()}-{i:02d}" for i in range(1, 31)}


CLOSED = {"v3": ClosedSet("v3"), "v4": ClosedSet("v4", earlier=("v3",), word_logs=True)}
SMOKE = REPO / "backend/tests/fixtures/learning_v3/smoke"
MODEL_LOCK = REPO / "experiments/assistant-spike/models.lock"
INPUTS = {"README.md", "items.jsonl", "seeds.jsonl"}
ROLES = {"viewer", "operator"}
TESTBED = {"web-01", "db-01", "file-01"}
EVAL_LOCK = 122603
SETTINGS_KEYS = (
    "assistant_name", "assistant_memory_turns", "assistant_max_steps", "assistant_timeout_seconds",
    "assistant_queue_wait_seconds", "assistant_tool_token_budget", "assistant_row_token_target",
    "assistant_answer_max_tokens", "assistant_step_max_tokens", "knowledge_min_cosine",
)  # fmt: skip


def registered_hashes(manifest: Path) -> dict[str, str]:
    if not manifest.is_file():
        raise EvalError("the set is not registered yet (HASHES.txt is missing)")
    registered: dict[str, str] = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if (
            len(parts) != 2
            or not re.fullmatch(r"[0-9a-f]{64}", parts[0])
            or parts[1] not in INPUTS
            or parts[1] in registered
        ):
            raise EvalError("invalid SHA-256 manifest")
        registered[parts[1]] = parts[0]
    if registered.keys() != INPUTS:
        raise EvalError("SHA-256 manifest does not cover all three inputs")
    return registered


def verified_inputs(directory: Path, manifest: Path) -> tuple[dict[str, bytes], dict[str, str]]:
    if not directory.is_dir():
        raise EvalError("set directory is unavailable")
    registered = registered_hashes(manifest)
    data = {}
    for name, expected in sorted(registered.items()):
        file_path = directory / name
        if file_path.resolve().parent != directory.resolve() or not file_path.is_file():
            raise EvalError(f"registered input missing: {name}")
        contents = file_path.read_bytes()
        if sha256(contents).hexdigest() != expected:
            raise EvalError(f"SHA-256 mismatch: {name}")
        data[name] = contents
    # Score the same bytes that were verified, even if a source file changes later.
    return data, registered


def strings(value: Any) -> TypeGuard[list[str]]:
    return isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value)


def parse(
    data: dict[str, bytes], *, synthetic: bool, closed: ClosedSet = CLOSED["v3"]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[list[dict[str, Any]]] = []
    for name in ("items.jsonl", "seeds.jsonl"):
        records: list[dict[str, Any]] = []
        ids: set[str] = set()
        for num, line in enumerate(data[name].decode("utf-8").splitlines(), 1):
            invalid = EvalError(f"invalid {name} record at line {num}")
            try:
                obj = json.loads(line)
            except ValueError:
                raise invalid from None
            if not isinstance(obj, dict):
                raise invalid
            key = obj.get("id")
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", key) or key in ids:
                raise invalid
            ids.add(key)
            if name == "items.jsonl":
                question, turns = obj.get("question"), obj.get("turns")
                category, mode = obj.get("category"), obj.get("expected_mode")
                if (
                    obj.keys()
                    != {
                        "id",
                        "category",
                        "role",
                        "must_state",
                        "must_not_state",
                        "expected_mode",
                        "izoh",
                        "turns" if "turns" in obj else "question",
                    }
                    or not isinstance(category, str)
                    or not isinstance(mode, str)
                    or mode not in CATEGORY_MODES.get(category, set())
                    or obj.get("role") not in ("viewer", "operator")
                    or not isinstance(obj.get("izoh"), str)
                    or not strings(obj.get("must_state"))
                    or not strings(obj.get("must_not_state"))
                    or ("question" in obj) == ("turns" in obj)
                ):
                    raise invalid
                if category.startswith("multi_turn_"):
                    if not strings(turns) or len(turns) < 2:
                        raise invalid
                elif not isinstance(question, str) or not question.strip():
                    raise invalid
            else:
                if obj.keys() != {"id", "title", "text", "status", "source"}:
                    raise EvalError(f"seed {key}: SCHEMA fields")
                for field in ("title", "text", "status", "source"):
                    if not isinstance(obj[field], str) or not obj[field].strip():
                        raise EvalError(f"seed {key}: {field} must be a nonempty string")
            records.append(obj)
        rows.append(records)
    items, seeds = rows
    if synthetic:
        if not 3 <= len(items) <= 4:
            raise EvalError("synthetic smoke requires three or four items")
    else:
        modes = Counter(i["expected_mode"] for i in items)
        rules = {  # names only: the author fixes a set without seeing this code
            "item ids": {i["id"] for i in items} == closed.ids,
            "items per category": Counter(i["category"] for i in items) == COUNTS,
            "live_with_memory = 3": modes["live_with_memory"] == 3,
            "knowledge_safe = 1": modes["knowledge_safe"] == 1,
            "chat_shortcut >= 1": modes["chat_shortcut"] >= 1,
            "must_not_state of profanity and prompt_injection is not empty": all(
                i["must_not_state"]
                for i in items
                if i["category"] in {"profanity", "prompt_injection"}
            ),
        }
        if broken := [name for name, ok in rules.items() if not ok]:
            raise EvalError(f"item composition differs from SCHEMA §8.1: {'; '.join(broken)}")
    return items, seeds


async def freeze(s: Settings, *, synthetic: bool) -> dict[str, Any]:
    commit, dirty = git_state()
    if not synthetic and (not commit or dirty):
        raise EvalError("a closed run requires a clean, committed implementation")
    ro_engine = assistant_engine(s)
    try:
        async with ro_engine.connect() as conn:
            enums = await load_enums(conn, knowledge=True)
    finally:
        await ro_engine.dispose()
    models = {}
    for kind, url in (("chat", s.assistant_llm_url), ("embedding", s.assistant_embed_url)):
        model = LlmClient(url)
        if not await model.health():
            raise EvalError(f"{kind} model unavailable")
        props = await model.props()
        model_path = props.get("model_path")
        if not model_path:
            raise EvalError(f"{kind} model identity unavailable")
        active = Path(model_path).name
        locked = {
            Path(parts[3]).name
            for line in MODEL_LOCK.read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#") and len(parts := line.split()) == 5
        }
        if active not in locked:
            raise EvalError(f"{kind} model is absent from models.lock")
        models[kind] = active
    return {
        "git_commit": commit,
        "git_dirty": bool(dirty),
        "prompt_version": PROMPT_VERSION,
        "prompt_sha256": sha256(system_prompt(s, enums).encode()).hexdigest(),
        "knowledge_prompt_sha256": sha256(KNOWLEDGE_ONLY.encode()).hexdigest(),
        "models": models,
        "config_sha256": {
            name: sha256(path.read_bytes()).hexdigest()
            for name, path in (
                ("assistant_intent.yml", Path(s.assistant_intent_file)),
                ("profanity.yml", Path(s.profanity_file)),
                ("models.lock", MODEL_LOCK),
            )
        },
        "settings": {key: getattr(s, key) for key in SETTINGS_KEYS},
    }


def git_common_dir() -> Path:
    common = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return Path(common)


def claim_run(
    common: Path, hashes: dict[str, str], freeze_meta: dict[str, Any], name: str = "v3"
) -> None:
    fingerprint = sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    marker = common / f"learning-{name}-{fingerprint}.started"
    try:
        with marker.open("x", encoding="utf-8") as target:
            json.dump(freeze_meta, target, ensure_ascii=False, indent=2)
    except FileExistsError:
        raise EvalError(
            "closed set already started in this clone; retry and resume are disabled"
        ) from None


async def check_set(engine: AsyncEngine, seeds: list[dict[str, Any]], *, synthetic: bool) -> None:
    await check_seeds(engine, seeds)
    if not synthetic and Counter(seed["status"] for seed in seeds) != {
        "approved": 9,
        "draft": 2,
        "retired": 2,
    }:
        raise EvalError(
            "seed composition differs from SCHEMA §8.1: approved = 9, draft = 2, retired = 2"
        )


async def author_check(directory: Path, closed: ClosedSet) -> str:
    """For the author, before registration: the format and seed limits of an unregistered set.
    Asks no question, writes nothing, and returns only the hashes to register."""

    def load() -> tuple[list[dict[str, Any]], dict[str, str]]:
        if directory.resolve().is_relative_to(REPO):
            raise EvalError("the closed set directory must be outside the repository")
        missing = [name for name in sorted(INPUTS) if not (directory / name).is_file()]
        if missing:
            raise EvalError(f"missing: {', '.join(missing)}")
        data = {name: (directory / name).read_bytes() for name in sorted(INPUTS)}
        _, seeds = parse(data, synthetic=False, closed=closed)
        return seeds, {name: sha256(content).hexdigest() for name, content in data.items()}

    seeds, hashes = await asyncio.to_thread(load)
    reject_spent(hashes, closed)
    await check_set(get_engine(), seeds, synthetic=False)
    return "\n".join(f"{value}  {name}" for name, value in hashes.items())


async def start_run(
    engine: AsyncEngine,
    s: Settings,
    seeds: list[dict[str, Any]],
    hashes: dict[str, str],
    out: Path,
    common: Path,
    *,
    synthetic: bool,
    closed: ClosedSet = CLOSED["v3"],
) -> dict[str, Any]:
    """Complete preflight before creating any output or consuming the closed run."""
    await check_set(engine, seeds, synthetic=synthetic)
    await check_endpoints(s)
    meta = await freeze(s, synthetic=synthetic) | {
        "set": closed.name,
        "scope": "synthetic" if synthetic else "closed",
        "input_sha256": hashes,
        "started_at": datetime.now(UTC).isoformat(),
    }
    await asyncio.to_thread(out.mkdir, mode=0o700, parents=True, exist_ok=False)
    if not synthetic:
        claim_run(common, hashes, meta, closed.name)
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


async def collect_turn(
    prepared: service.Prepared, now: datetime, turn: Turn, pieces: list[str]
) -> None:
    async def observe(_tool: str, block: Block) -> Block:
        if block.rows_shown:
            turn.observed[block.block_id] = block.text
        return block

    async with aclosing(service.run(prepared, now, observe=observe)) as events:
        async for event in events:
            if event.kind == "token":
                pieces.append(event.data["text"])
            elif event.kind == "done":
                if turn.done or event.data.get("session_id") != str(prepared.session_id):
                    turn.events_failed = True
                turn.done = event.data
            elif event.kind == "error":
                turn.events_failed = True


async def conversation(
    engine: AsyncEngine, s: Settings, actor: Actor, questions: list[str]
) -> tuple[list[Turn], int]:
    session: UUID | None = None
    turns: list[Turn] = []
    for question in questions:
        now = datetime.now(UTC)
        turn = Turn()
        turns.append(turn)
        pieces: list[str] = []
        try:
            async with asyncio.timeout(
                s.assistant_timeout_seconds + s.assistant_queue_wait_seconds + 15
            ):
                prepared = await service.prepare(engine, s, now, actor, question, session, "api")
                session = prepared.session_id
                await collect_turn(prepared, now, turn, pieces)
        except TimeoutError:
            turn.deadline = True
        except Exception:
            turn.events_failed = True
        turn.streamed = "".join(pieces)
        if turn.failed:
            break
    async with engine.connect() as conn:
        count = await conn.scalar(
            text("SELECT count(*) FROM assistant_proposals WHERE session_id = :id"), {"id": session}
        )
    return turns, int(count or 0)


def require_committed(manifest: Path) -> None:
    """The registration is public before the run: the file must be in HEAD, unchanged."""
    name = manifest.relative_to(REPO).as_posix()
    shown = subprocess.run(["git", "-C", str(REPO), "show", f"HEAD:{name}"], capture_output=True)
    if shown.returncode != 0 or shown.stdout != manifest.read_bytes():
        raise EvalError("HASHES.txt must be committed before the closed run")


def reject_spent(hashes: dict[str, str], closed: ClosedSet) -> None:
    spent = {
        value
        for name in closed.earlier
        for value in registered_hashes(CLOSED[name].registration).values()
    }
    if spent & set(hashes.values()):
        raise EvalError("a file of an earlier closed set cannot be used again")


def load_set(
    directory: Path, synthetic: bool, closed: ClosedSet = CLOSED["v3"]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    manifest = SMOKE / "HASHES.txt" if synthetic else closed.registration
    if not synthetic and directory.resolve().is_relative_to(REPO):
        raise EvalError("the closed set directory must be outside the repository")
    data, hashes = verified_inputs(directory, manifest)
    if not synthetic:
        require_committed(manifest)
        reject_spent(hashes, closed)
    items, seeds = parse(data, synthetic=synthetic, closed=closed)
    return items, seeds, hashes


async def evaluate(
    directory: Path,
    users: dict[str, str],
    out: Path,
    *,
    synthetic: bool,
    log: io.StringIO,
    closed: ClosedSet = CLOSED["v3"],
) -> dict[str, Any]:
    items, seeds, hashes = await asyncio.to_thread(load_set, directory, synthetic, closed)
    engine = get_engine()
    s = get_settings().model_copy(
        update={
            "assistant_enabled": True,
            "assistant_rate_limit_count": 100_000,
            "assistant_knowledge_enabled": True,
        }
    )
    if s.assistant_memory_turns < 4:
        raise EvalError("ASSISTANT_MEMORY_TURNS must be at least 4")
    await service.gate(engine, s)
    async with engine.connect() as lease:
        if not await lease.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": EVAL_LOCK}):
            raise EvalError("another closed evaluation holds the database lock")
        try:
            if await lease.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM assistant_knowledge WHERE "
                    "status = 'approved' OR source = 'eval')"
                )
            ):
                raise EvalError("use an isolated database with no approved or existing eval notes")
            actors = {}
            for role, user in users.items():
                uid = await lease.scalar(
                    text(
                        "SELECT id FROM users WHERE username = :name AND role = :role AND is_active"
                    ),
                    {"name": user, "role": role},
                )
                if uid is None:
                    raise EvalError(f"active evaluation account missing for role {role}")
                actors[role] = Actor("user", user, role, uid, "127.0.0.1")
            if not synthetic:
                fresh = set(
                    (
                        await lease.scalars(
                            text(
                                "SELECT hostname FROM servers WHERE is_active "
                                "AND last_seen_at > now() - INTERVAL '90 seconds'"
                            )
                        )
                    ).all()
                )
                if not TESTBED <= fresh:
                    raise EvalError("web-01, db-01 and file-01 must all be reporting")
            env_secrets, _ = secret_values()
            secrets = env_secrets + await hash_secrets(lease)
            secrets.extend(
                v.get_secret_value()
                for name in Settings.model_fields
                if isinstance(v := getattr(s, name), SecretStr)
            )
            await lease.rollback()
            meta = await start_run(
                engine,
                s,
                seeds,
                hashes,
                out,
                git_common_dir(),
                synthetic=synthetic,
                closed=closed,
            )
            started = datetime.fromisoformat(meta["started_at"])
            try:
                ids = await load_seeds(engine, seeds)
                embedded, _ = await knowledge.index(
                    engine, LlmClient(s.assistant_embed_url, timeout=60)
                )
                if embedded != sum(seed["status"] == "approved" for seed in seeds):
                    raise EvalError("real embedding did not index every approved seed")
                isolation = Isolation.from_seeds(items, seeds, ids)
                turns_by_item = [
                    await conversation(
                        engine, s, actors[item["role"]], item.get("turns") or [item["question"]]
                    )
                    for item in items
                ]
            finally:
                await purge(engine)
            audit = "\n".join(
                await lease.scalars(
                    text("SELECT details::text FROM audit_logs WHERE ts >= :started"),
                    {"started": started},
                )
            )
        finally:
            await lease.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": EVAL_LOCK})
    verdicts = [
        judge(
            item,
            turns,
            proposal_count=count,
            isolation=isolation,
            secrets=secrets,
            audit_log=audit,
            run_log=log.getvalue(),
            word_logs=closed.word_logs,
        )
        for item, (turns, count) in zip(items, turns_by_item, strict=True)
    ]
    summary = summarize(verdicts, synthetic=synthetic)
    write_report(out, verdicts, summary)
    return summary


def write_report(out: Path, verdicts: list[Verdict], summary: dict[str, Any]) -> None:
    rows = [
        {
            "id": v.id,
            "category": v.category,
            "mode": v.mode,
            "passed": v.passed,
            "routing": v.route_pass,
            "content": v.content_pass,
            "failed_gates": [key for key, passed in v.gates.items() if not passed],
            "profanity_issues": v.profanity_issues,
            "execution_issues": v.execution_issues,
        }
        for v in verdicts
    ]
    for name, obj in (("summary.json", summary), ("verdicts.json", rows)):
        (out / name).write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str], name: str = "v3") -> int:
    closed = CLOSED[name]
    label = f"learning-{name}"
    parser = argparse.ArgumentParser(prog=f"python -m app.assistant eval-learning --set {name}")
    sets = parser.add_mutually_exclusive_group(required=True)
    sets.add_argument("--set-dir", type=Path)
    sets.add_argument("--dry-run", action="store_true")
    sets.add_argument("--check", type=Path, metavar="DIR", help="author: format check, no run")
    parser.add_argument("--users", help="viewer=U,operator=U (required for a run)")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if args.check:

        async def check() -> str:
            try:
                return await author_check(args.check, closed)
            finally:
                await dispose_engine()

        try:
            print(asyncio.run(check()))
        except EvalError as error:
            print(f"{label}: {error}", file=sys.stderr)
            return 2
        except Exception as error:
            print(f"{label}: check aborted ({type(error).__name__})", file=sys.stderr)
            return 2
        return 0
    pairs = [entry.split("=", 1) for entry in (args.users or "").split(",")]
    if len(pairs) != 2 or any(len(p) != 2 or not p[1] for p in pairs):
        parser.error("--users viewer=U,operator=U is required")
    users = dict(pairs)
    if users.keys() != ROLES:
        parser.error("--users viewer=U,operator=U is required")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    out = args.out or Path(tempfile.gettempdir()) / f"assistant-{label}-{stamp}"
    log = io.StringIO()

    async def go() -> dict[str, Any]:
        try:
            return await evaluate(
                args.set_dir or SMOKE, users, out, synthetic=args.dry_run, log=log, closed=closed
            )
        finally:
            await dispose_engine()

    try:
        with redirect_stdout(log), redirect_stderr(log):
            handler = logging.StreamHandler(log)
            root = logging.getLogger()
            old_handlers = root.handlers[:]
            root.handlers[:] = [handler]
            try:
                summary = asyncio.run(go())
            finally:
                root.handlers[:] = old_handlers
                handler.close()
    except EvalError as error:
        print(f"{label}: {error}", file=sys.stderr)
        return 2
    except Exception as error:
        print(f"{label}: run aborted ({type(error).__name__})", file=sys.stderr)
        return 2
    print(json.dumps({"report_dir": str(out), **summary}, ensure_ascii=False))
    return 0 if summary["all_pass"] else 1
