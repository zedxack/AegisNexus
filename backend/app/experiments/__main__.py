"""CLI: python -m app.experiments run|resume|report|list (HOST side; docs/experiments.md)."""

import argparse
import asyncio
import logging
import signal
import sys
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

from app.db.session import dispose_engine, get_engine
from app.experiments import charts, infra, report, runner
from app.experiments.plan import PlanError, load_plan

RESULTS_DIR = infra.REPO_ROOT / "experiments" / "results"


async def cmd_run(a: argparse.Namespace) -> int:
    try:
        plan_path = Path(a.plan)
        if not plan_path.exists():
            plan_path = infra.REPO_ROOT / "experiments" / "plans" / f"{a.plan}.yml"
        load_plan(plan_path)
    except PlanError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    _, code = await runner.run_plan(
        get_engine(), runner.DockerEnvironment(), plan_path, a.mode, a.repeat, a.notes
    )
    return code


async def cmd_resume(a: argparse.Namespace) -> int:
    return await runner.resume_run(get_engine(), runner.DockerEnvironment(), UUID(a.run_id))


async def cmd_report(a: argparse.Namespace) -> int:
    engine = get_engine()
    run_id = UUID(a.run_id)
    data = await report.load_run(engine, run_id, a.detector)
    rep = report.build_report(data)
    out = Path(a.out) if a.out else RESULTS_DIR / f"{data.name}-{data.mode}-{str(run_id)[:8]}"
    out.mkdir(parents=True, exist_ok=True)
    report.write_csv(rep, out / "results.csv")
    made = await charts.render_all(engine, rep, out)
    report.write_markdown(rep, out / "summary.md", made)
    print(f"report written to {out}")
    return 0


async def cmd_tune(a: argparse.Namespace) -> int:
    from datetime import datetime

    from app.core.config import get_settings
    from app.experiments import tuning

    soak = datetime.fromisoformat(a.soak_start)
    if soak.tzinfo is None:
        print(
            "error: --soak-start needs a UTC offset (e.g. 2026-12-01T05:00:00+00:00)",
            file=sys.stderr,
        )
        return 2
    out = Path(a.out) if a.out else RESULTS_DIR / f"tuning-{a.run_id[:8]}"
    try:
        sel = await tuning.tune(
            get_engine(), UUID(a.run_id), soak, Path(a.base), out, get_settings()
        )
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    c = sel.chosen
    print(f"{sel.feasible} of 243 within FP budget"
          f"{' (FALLBACK: none within budget)' if sel.fallback else ''}")  # fmt: skip
    print(f"chosen: {c.params}  R={c.subtle_detected}/{c.subtle_total} FP={c.fp} "
          f"({c.fp_per_hour:.2f}/h) alerts={c.alerts_total}")  # fmt: skip
    print(f"written to {out}")
    return 0


async def cmd_compare(a: argparse.Namespace) -> int:
    from datetime import timedelta

    from app.core.config import get_settings
    from app.experiments import compare

    out = Path(a.out) if a.out else RESULTS_DIR / "stage8-2b"
    await compare.compare(
        get_engine(), UUID(a.a), UUID(a.b), UUID(a.soak),
        Path(a.config), get_settings(), out, timedelta(hours=a.lead_hours),
    )  # fmt: skip
    print(f"written to {out}")
    return 0


async def cmd_ml_replay(a: argparse.Namespace) -> int:
    from app.analyzer.ml.config import load_config as load_ml_config
    from app.core.config import get_settings
    from app.experiments import ml_replay

    settings = get_settings()
    out = Path(a.out) if a.out else RESULTS_DIR / "ml-sanity"
    try:
        await ml_replay.ml_replay(
            get_engine(), load_ml_config(Path(a.config or settings.ml_file)),
            Path(a.model_dir or settings.ml_model_dir), a.version,
            UUID(a.tuning_run), UUID(a.soak_run), settings, out,
        )  # fmt: skip
    except (ValueError, LookupError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"written to {out}")
    return 0


async def cmd_ml_tune(a: argparse.Namespace) -> int:
    from app.core.config import get_settings
    from app.experiments import ml_tuning

    settings = get_settings()
    out = Path(a.out) if a.out else RESULTS_DIR / f"tuning-ml-{a.run_id[:8]}"
    try:
        res = await ml_tuning.tune(
            get_engine(), UUID(a.run_id), Path(a.config or settings.ml_file),
            Path(a.model_dir or settings.ml_model_dir), a.version, settings, out,
        )  # fmt: skip
    except (ValueError, LookupError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for name, c, n in (("anomaly", res["anomaly"], 27), ("forecast", res["forecast"], 9)):
        ch = c["chosen"]
        fb = " (FALLBACK)" if c["fallback"] else ""
        print(f"{name}: {c['feasible']}/{n} feasible{fb}; chosen {ch['p']} "
              f"detected={ch['detected']}/{ch['total']}")  # fmt: skip
    print(f"written to {out}")
    return 0


async def cmd_holdout_report(a: argparse.Namespace) -> int:
    from app.analyzer.ml.config import load_config as load_ml_config
    from app.analyzer.ml.model import load_model
    from app.core.config import get_settings
    from app.experiments import holdout

    settings = get_settings()
    out = Path(a.out) if a.out else RESULTS_DIR / f"holdout-detection-{a.run_id[:8]}"
    try:
        res = await holdout.holdout_report(
            get_engine(), UUID(a.run_id), load_ml_config(Path(a.config or settings.ml_file)),
            load_model(Path(a.model_dir or settings.ml_model_dir), a.version), settings, out,
            infra.REPO_ROOT,
        )  # fmt: skip
    except (ValueError, LookupError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"written to {out} (plan sha equal: {res['plan_sha']['equal']})")
    return 0


async def cmd_ml_fpdiag(a: argparse.Namespace) -> int:
    from app.core.config import get_settings
    from app.experiments import ml_fpdiag
    from app.experiments.ml_tuning import AParams

    settings = get_settings()
    cfgs = [AParams(float(q), int(f), int(z)) for q, f, z in (c.split(",") for c in a.config_set)]
    out = Path(a.out) if a.out else RESULTS_DIR / f"tuning-ml-{a.run_id[:8]}"
    try:
        rows = await ml_fpdiag.diagnose(
            get_engine(), UUID(a.run_id), Path(a.config or settings.ml_file),
            Path(a.model_dir or settings.ml_model_dir), a.version, settings, cfgs, out,
        )  # fmt: skip
    except (ValueError, LookupError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(ml_fpdiag.render_md(rows, cfgs))
    return 0


async def cmd_list(_: argparse.Namespace) -> int:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT r.id, r.name, r.mode, r.status, r.started_at, r.finished_at, "
                "count(*) FILTER (WHERE f.status = 'done') done, count(f.id) total "
                "FROM experiment_runs r LEFT JOIN fault_injections f ON f.run_id = r.id "
                "GROUP BY r.id ORDER BY r.started_at DESC LIMIT 20"
            )
        )
        for r in rows:
            print(f"{r.id}  {r.name:<12} {r.mode:<9} {r.status:<11} {r.done}/{r.total}  "
                  f"{r.started_at:%Y-%m-%d %H:%M}")  # fmt: skip
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.experiments")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="execute a plan")
    r.add_argument("--plan", required=True, help="path or name in experiments/plans/")
    r.add_argument("--repeat", type=int, default=1)
    r.add_argument("--mode", choices=("detection", "full"), default="detection")
    r.add_argument("--notes")
    r.set_defaults(fn=cmd_run)
    s = sub.add_parser("resume", help="continue an interrupted run")
    s.add_argument("run_id")
    s.set_defaults(fn=cmd_resume)
    g = sub.add_parser("report", help="write results.csv, summary.md, charts")
    g.add_argument("run_id")
    g.add_argument("--out")
    g.add_argument("--detector", help="only alerts of this detector (static|adaptive|ml|forecast)")
    g.set_defaults(fn=cmd_report)
    t = sub.add_parser("tune", help="offline grid search on a finished tuning run (Stage 8)")
    t.add_argument("run_id")
    t.add_argument("--soak-start", required=True, help="ISO time with UTC offset: replay start")
    t.add_argument(
        "--base",
        default=str(infra.REPO_ROOT / "deploy" / "rules" / "adaptive.yml"),
        help="config holding the INITIAL parameters (default: deploy/rules)",
    )
    t.add_argument("--out")
    t.set_defaults(fn=cmd_tune)
    c = sub.add_parser("compare", help="Stage 8 2b: arm A vs B, soak, replay + ablation")
    c.add_argument("--a", required=True)
    c.add_argument("--b", required=True)
    c.add_argument("--soak", required=True)
    c.add_argument("--config", default=str(infra.REPO_ROOT / "deploy" / "rules" / "adaptive.yml"))
    c.add_argument("--out")
    c.add_argument("--lead-hours", type=float, default=70 / 60, help="replay cold-start lead")
    c.set_defaults(fn=cmd_compare)
    r = sub.add_parser("ml-replay", help="ML sanity replay on tuning + soak data (Stage 9)")
    r.add_argument("--tuning-run", required=True)
    r.add_argument("--soak-run", required=True)
    r.add_argument("--config", help="ML config (default: ML_FILE)")
    r.add_argument("--model-dir")
    r.add_argument("--version")
    r.add_argument("--out")
    r.set_defaults(fn=cmd_ml_replay)
    mt = sub.add_parser("ml-tune", help="offline ML grid on a finished tuning-ml run (Stage 9)")
    mt.add_argument("run_id")
    mt.add_argument("--config", help="ML config holding the DEFAULT parameters (default: ML_FILE)")
    mt.add_argument("--model-dir")
    mt.add_argument("--version")
    mt.add_argument("--out")
    mt.set_defaults(fn=cmd_ml_tune)
    fd = sub.add_parser("ml-fpdiag", help="diagnose ML anomaly false positives (Stage 9)")
    fd.add_argument("run_id")
    fd.add_argument("--config-set", nargs="+", required=True, metavar="Q,FOR,QUIET")
    fd.add_argument("--config")
    fd.add_argument("--model-dir")
    fd.add_argument("--version")
    fd.add_argument("--out")
    fd.set_defaults(fn=cmd_ml_fpdiag)
    ho = sub.add_parser("holdout-report", help="arms A/B/C + forecast report (live holdout)")
    ho.add_argument("run_id")
    ho.add_argument("--config", help="ML config (default: ML_FILE)")
    ho.add_argument("--model-dir")
    ho.add_argument("--version")
    ho.add_argument("--out")
    ho.set_defaults(fn=cmd_holdout_report)
    sub.add_parser("list", help="recent runs").set_defaults(fn=cmd_list)
    return p


async def amain(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    task = asyncio.current_task()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, task.cancel)  # type: ignore[union-attr]
    try:
        return int(await args.fn(args))
    except asyncio.CancelledError:
        print("interrupted; the run can be continued with `resume`", file=sys.stderr)
        return 130
    finally:
        await dispose_engine()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    sys.exit(asyncio.run(amain(sys.argv[1:])))


if __name__ == "__main__":
    main()
