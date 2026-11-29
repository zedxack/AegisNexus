"""disk.cleanup {path, older_than_minutes, glob}

Deletes regular files only - never directories, never symlinks (a link is skipped, its target
is never touched). The path is resolved with realpath and must lie inside an
allowed_cleanup_paths entry of agent.yml: `..` and symlinks pointing outside are rejected.
Deletion goes through a directory fd (unlink(name, dir_fd=...)), so a name swapped for a
symlink after the check can only ever remove the link itself."""

import asyncio
import fnmatch
import os
import stat
import threading
import time
from typing import Any

from aegis_agent.actions.common import (
    EXIT_BAD_PARAMS,
    ActionContext,
    ActionFailed,
    Rejected,
)

LISTED_FILES = 50


def _inside(real: str, allowed_real: str) -> bool:
    return real == allowed_real or real.startswith(allowed_real.rstrip(os.sep) + os.sep)


def resolve_allowed(path: str, allowed: tuple[str, ...]) -> str:
    """realpath(path), or Rejected if it is not inside an allowed directory."""
    if "\x00" in path or not os.path.isabs(path):
        raise Rejected("path must be absolute", EXIT_BAD_PARAMS)
    real = os.path.realpath(path)
    if not any(_inside(real, os.path.realpath(a)) for a in allowed):
        raise Rejected(
            f"path {path!r} resolves to {real!r}, which is outside allowed_cleanup_paths "
            f"{list(allowed)}"
        )
    return real


def _work(
    real: str,
    minutes: int,
    pattern: str,
    max_files: int,
    dry_run: bool,
    cancel: threading.Event,
    allowed: tuple[str, ...],
) -> dict[str, Any]:
    try:
        fd = os.open(real, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        raise ActionFailed(f"cannot open directory {real!r}: {e.strerror}") from e
    # O_NOFOLLOW only guards the last component: re-check where the fd REALLY points, so a
    # parent directory swapped for a symlink after resolve_allowed() cannot escape the allowlist.
    try:
        opened = os.path.realpath(f"/proc/self/fd/{fd}")
        if not any(_inside(opened, os.path.realpath(a)) for a in allowed):
            raise Rejected(f"directory {real!r} now resolves to {opened!r}, outside the allowlist")
    except BaseException:
        os.close(fd)
        raise
    skipped = {"symlink": 0, "directory": 0, "other": 0, "too_recent": 0}
    candidates: list[tuple[float, str, int]] = []  # (mtime, name, size)
    now = time.time()
    try:
        with os.scandir(fd) as it:
            names = [e.name for e in it]
        for name in names:
            if not fnmatch.fnmatchcase(name, pattern):
                continue
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                skipped["symlink"] += 1
            elif stat.S_ISDIR(st.st_mode):
                skipped["directory"] += 1
            elif not stat.S_ISREG(st.st_mode):
                skipped["other"] += 1
            elif now - st.st_mtime < minutes * 60:
                skipped["too_recent"] += 1
            else:
                candidates.append((st.st_mtime, name, st.st_size))
        candidates.sort()
        truncated = len(candidates) > max_files
        chosen = candidates[:max_files]

        deleted = freed = 0
        errors: list[str] = []
        if not dry_run:
            for _, name, size in chosen:
                if cancel.is_set():
                    errors.append("cancelled (timeout) before all files were processed")
                    break
                try:
                    os.unlink(name, dir_fd=fd)
                except OSError as e:
                    errors.append(f"{name}: {e.strerror}")
                else:
                    deleted += 1
                    freed += size
    finally:
        os.close(fd)

    total = sum(size for _, _, size in chosen)
    return {
        "dry_run": dry_run,
        "path": real,
        "matched_files": len(chosen),
        "matched_bytes": total,
        "truncated_by_max_files": truncated,
        "skipped": skipped,
        "files": [
            {"name": n, "bytes": s, "age_minutes": int((now - m) // 60)}
            for m, n, s in chosen[:LISTED_FILES]
        ],
        "deleted_files": deleted,
        "freed_bytes": freed,
        "errors": errors[:10],
    }


async def run(ctx: ActionContext, params: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    path, minutes = params.get("path"), params.get("older_than_minutes")
    pattern = params.get("glob", "*")
    if (
        set(params) - {"path", "older_than_minutes", "glob"}
        or not isinstance(path, str)
        or not isinstance(minutes, int)
        or isinstance(minutes, bool)
        or minutes < 0
        or not isinstance(pattern, str)
        or not pattern
    ):
        raise Rejected("invalid disk.cleanup params", EXIT_BAD_PARAMS)
    if "/" in pattern or "\x00" in pattern:
        raise Rejected("glob must match names in one directory (no '/')", EXIT_BAD_PARAMS)
    if not ctx.policy.cleanup_paths:
        raise Rejected("no allowed_cleanup_paths configured")

    real = resolve_allowed(path, ctx.policy.cleanup_paths)
    cancel = threading.Event()
    try:
        result: dict[str, Any] = await asyncio.to_thread(
            _work,
            real,
            minutes,
            pattern,
            ctx.policy.cleanup_max_files,
            dry_run,
            cancel,
            ctx.policy.cleanup_paths,
        )
    except asyncio.CancelledError:
        cancel.set()  # the worker thread stops before its next unlink
        raise
    if result["errors"]:
        raise ActionFailed(f"{len(result['errors'])} file(s) could not be deleted", data=result)
    return result
