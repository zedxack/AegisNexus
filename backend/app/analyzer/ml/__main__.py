"""ML operator CLI (host: `cd backend && uv run python -m app.analyzer.ml ...`).

  train   --run ID [--run ID ...]  fit one Isolation Forest per node on the CLEAN windows of the
                                   given soak/tuning runs, write a new versioned model directory
  status                           the active model: version, age, per-node threshold, sources
  activate VERSION                 point CURRENT at an existing version (rollback = activate old)
  versions                         list the versions in the model directory

The analyzer loads the model at start-up: restart it after `train`/`activate`.
"""

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from app.analyzer.ml import model as mdl
from app.analyzer.ml.config import MlConfigError, load_config
from app.core.config import Settings, get_settings
from app.db.session import dispose_engine, get_engine


def parse_interval(text: str) -> tuple[datetime, datetime]:
    lo, sep, hi = text.partition("/")
    if not sep:
        raise SystemExit(f"--exclude expects START/END (ISO 8601 UTC), got {text!r}")
    a, b = (datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (lo, hi))
    if a.tzinfo is None or b.tzinfo is None or b <= a:
        raise SystemExit(f"--exclude {text!r}: need timezone-aware START < END")
    return a, b


async def cmd_train(a: argparse.Namespace, s: Settings) -> int:
    from app.analyzer.ml.train import train

    cfg = load_config(Path(a.config or s.ml_file))
    if cfg.anomaly is None:
        print("error: the ML config has no `anomaly:` section", file=sys.stderr)
        return 2
    params = mdl.TrainParams(
        threshold_quantile=a.quantile, val_fraction=a.val_fraction, seed=a.seed,
        n_estimators=a.trees,
    )  # fmt: skip
    try:
        manifest, models = await train(
            get_engine(), [UUID(r) for r in a.run], cfg.anomaly, params, s.sample_gap_seconds,
            hosts=a.host or None, exclude=[parse_interval(x) for x in a.exclude],
            spec=a.feature_spec,
        )  # fmt: skip
        root = Path(a.model_dir or s.ml_model_dir)
        path = mdl.save_model(root, manifest, models, activate=not a.no_activate)
    except (mdl.ModelError, LookupError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"model {manifest.version} written to {path}{'' if a.no_activate else ' (active)'}")
    for host, n in manifest.nodes.items():
        print(
            f"  {host:8s} train={n.n_train:5d} val={n.n_val:4d} threshold={n.threshold:.4f} "
            f"val>thr={n.val_exceed_rate:.3%} q99={n.score_quantiles['0.99']:.4f}"
        )
    return 0


def cmd_status(a: argparse.Namespace, s: Settings) -> int:
    root = Path(a.model_dir or s.ml_model_dir)
    try:
        m = mdl.read_manifest(root, a.version or mdl.current_version(root) or "")
    except mdl.ModelError as e:
        print(f"no active model: {e}")
        return 1
    age = (datetime.now(UTC) - m.created_at).total_seconds() / 86400
    print(f"version {m.version}  age {age:.1f} d  scikit-learn {m.sklearn_version}")
    print(f"window {m.window_seconds:.0f} s, {len(m.feature_names)} features ({m.feature_spec})")
    print(f"params {m.params.model_dump()}")
    for host, n in m.nodes.items():
        print(
            f"  {host:8s} n_train={n.n_train} n_val={n.n_val} threshold={n.threshold:.4f} "
            f"trained {n.train_from:%F %T}..{n.train_to:%F %T}"
        )
    runs = sorted({(x["plan"], x["run_id"][:8]) for x in m.sources})
    print("sources:", ", ".join(f"{p} {r}" for p, r in runs), f"({len(m.sources)} windows)")
    return 0


def cmd_versions(a: argparse.Namespace, s: Settings) -> int:
    root = Path(a.model_dir or s.ml_model_dir)
    cur = mdl.current_version(root) if root.exists() else None
    for d in sorted(p.name for p in root.glob("*") if p.is_dir()):
        print(("* " if d == cur else "  ") + d)
    return 0


def cmd_activate(a: argparse.Namespace, s: Settings) -> int:
    root = Path(a.model_dir or s.ml_model_dir)
    try:
        mdl.read_manifest(root, a.version)
    except mdl.ModelError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    (root / mdl.CURRENT_FILE).write_text(a.version + "\n")
    print(f"active model: {a.version} (restart the analyzer)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.analyzer.ml")
    p.add_argument("--model-dir")
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("train")
    t.add_argument("--run", action="append", required=True, help="soak/tuning experiment run id")
    t.add_argument("--config", help="ML config (default: ML_FILE)")
    t.add_argument("--host", action="append")
    t.add_argument(
        "--exclude", action="append", default=[], metavar="START/END",
        help="ISO-8601 UTC interval cut out of the training data (repeatable)",
    )  # fmt: skip
    t.add_argument(
        "--feature-spec", default="v1", choices=["v1", "v2"],
        help="v1 raw levels (default); v2 baseline-relative means (ADR 0009 section 14)",
    )  # fmt: skip
    t.add_argument("--quantile", type=float, default=0.995)
    t.add_argument("--val-fraction", type=float, default=0.2)
    t.add_argument("--trees", type=int, default=200)
    t.add_argument("--seed", type=int, default=20260101)
    t.add_argument("--no-activate", action="store_true")
    st = sub.add_parser("status")
    st.add_argument("--version")
    sub.add_parser("versions")
    ac = sub.add_parser("activate")
    ac.add_argument("version")
    return p


async def amain(argv: list[str]) -> int:
    a = build_parser().parse_args(argv)
    s = get_settings()
    try:
        match a.cmd:
            case "train":
                return await cmd_train(a, s)
            case "status":
                return cmd_status(a, s)
            case "versions":
                return cmd_versions(a, s)
            case _:
                return cmd_activate(a, s)
    except MlConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    finally:
        await dispose_engine()


if __name__ == "__main__":
    sys.exit(asyncio.run(amain(sys.argv[1:])))
