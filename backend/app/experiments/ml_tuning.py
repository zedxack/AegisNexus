"""Offline grid search for the ML detectors (Stage 9, phase 2a; protocol: ADR 0009 section 13,
committed BEFORE any tuning data existed).

Replays the samples of ONE finished `tuning-ml` run (detection mode: static + adaptive only) through
the production ML decision code for every configuration of a fixed grid, matches the alerts to the
run's ground truth with the unchanged Stage 7 rules and applies the pre-registered selection rule.
The model must have been trained WITHOUT this run (only soak runs): every replay is out-of-sample.
Safety: only a `tuning-ml` run is accepted; the replay window may not overlap any other experiment
run except soak/tuning/tuning-ml (so baseline and holdout can never be read).
"""

import csv
import itertools
import json
import statistics
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.ml.config import AnomalyConfig, ForecastConfig, MlConfig, load_config
from app.analyzer.ml.features import SIGNAL_METRICS
from app.analyzer.ml.model import LoadedModel, load_model
from app.analyzer.ml.replay import replay_anomaly, replay_forecast
from app.core.config import Settings
from app.experiments import matching as m
from app.experiments.ml_replay import (
    LEAD_IN,
    assert_window_free,
    evaluate_forecast,
    to_recs,
)
from app.experiments.report import RunData, load_run
from app.experiments.tuning import load_series, merged_hours

TUNING_PLAN = "tuning-ml"
FP_BUDGET_PER_HOUR = 0.5
Q = (0.99, 0.995, 0.999)
FOR_SECONDS = (30, 60, 120)
QUIET = (0, 120, 180)
DEFAULT_A = (0.995, 60, 0)
WINDOW = (600, 900, 1200)
GATE = (0.7, 0.8, 0.9)
DEFAULT_F = (600, 0.9)


@dataclass(frozen=True, order=True)
class AParams:
    q: float
    for_seconds: int
    quiet: int

    def changed(self) -> int:
        return sum(a != b for a, b in zip(self.tup(), DEFAULT_A, strict=True))

    def tup(self) -> tuple[float, int, int]:
        return (self.q, self.for_seconds, self.quiet)


@dataclass(frozen=True, order=True)
class FParams:
    window: int
    gate: float

    def changed(self) -> int:
        return int(self.window != DEFAULT_F[0]) + int(self.gate != DEFAULT_F[1])


def a_grid() -> list[AParams]:
    return [AParams(*p) for p in itertools.product(Q, FOR_SECONDS, QUIET)]


def f_grid() -> list[FParams]:
    return [FParams(*p) for p in itertools.product(WINDOW, GATE)]


@dataclass
class ARow:
    p: AParams
    detected: int
    total: int
    by_kind: dict[str, tuple[int, int]]
    fp: int
    fp_rule_1b: int
    clean_hours: float
    alerts: int

    @property
    def fp_per_hour(self) -> float:
        return self.fp / self.clean_hours if self.clean_hours else float("inf")


@dataclass
class FRow:
    p: FParams
    detected: int
    total: int
    false_forecasts: int
    lead_median: float | None
    leads: list[float] = field(default_factory=list)


def a_sort_key(r: ARow) -> tuple[Any, ...]:
    """Pre-registered order: max recall, fewer FP, fewer changed params, smallest tuple."""
    return (-r.detected, r.fp, r.p.changed(), r.p.tup())


def select_anomaly(rows: list[ARow]) -> tuple[ARow, int, bool]:
    feasible = [r for r in rows if r.fp_per_hour <= FP_BUDGET_PER_HOUR]
    fallback = not feasible
    pool = feasible
    if fallback:
        best = min(r.fp_per_hour for r in rows)
        pool = [r for r in rows if r.fp_per_hour == best]
    return sorted(pool, key=a_sort_key)[0], len(feasible), fallback


def f_sort_key(r: FRow) -> tuple[Any, ...]:
    return (-r.detected, -(r.lead_median if r.lead_median is not None else -1e9),
            r.p.changed(), (r.p.window, r.p.gate))  # fmt: skip


def select_forecast(rows: list[FRow]) -> tuple[FRow, int, bool]:
    feasible = [r for r in rows if r.false_forecasts == 0]
    fallback = not feasible
    pool = feasible or [
        r for r in rows if r.false_forecasts == min(x.false_forecasts for x in rows)
    ]
    return sorted(pool, key=f_sort_key)[0], len(feasible), fallback


def other_alerts(d: RunData) -> dict[str, list[tuple[datetime, datetime | None]]]:
    """Recorded NON-ML alerts of the run per host (static + adaptive in detection mode)."""
    out: dict[str, list[tuple[datetime, datetime | None]]] = defaultdict(list)
    for a in d.alerts:
        if a.detector != "ml":
            out[a.node].append((a.started_at, a.resolved_at))
    return dict(out)


def with_anomaly(base: AnomalyConfig, p: AParams) -> AnomalyConfig:
    return base.model_copy(
        update={
            "threshold_quantile": p.q,
            "for_seconds": p.for_seconds,
            "quiet_after_seconds": p.quiet,
        }
    )


def with_forecast(base: ForecastConfig, p: FParams) -> ForecastConfig:
    return base.model_copy(update={"window_seconds": p.window, "min_positive_fraction": p.gate})


def eval_anomaly(
    p: AParams, cfg: AnomalyConfig, model: LoadedModel, data: Any, others: Any,
    d: RunData, settings: Settings,
) -> ARow:  # fmt: skip
    alerts = replay_anomaly(
        with_anomaly(cfg, p), model, data, max_gap=settings.sample_gap_seconds,
        tolerance=settings.window_tolerance_seconds, others=others,
    )  # fmt: skip
    out = m.match(
        d.injections, to_recs(alerts), [], tolerance=d.tolerance, run_start=d.started_at,
        run_end=d.finished_at, aborted_windows=d.aborted,
    )  # fmt: skip
    subtle = [r for r in out.results if r.injection.subtle and not r.injection.negative]
    by_kind: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in subtle:
        by_kind[r.injection.kind][0] += int(r.detected)
        by_kind[r.injection.kind][1] += 1
    diag = m.diagnose_false_positives(
        out, d.injections, tolerance=d.tolerance, aftermath=timedelta(seconds=cfg.window_seconds)
    )
    windows = [(i.injected_at, i.cleared_at + d.tolerance) for i in d.injections if not i.negative]
    windows += [(lo, hi) for lo, hi, _ in d.aborted]
    return ARow(
        p, sum(r.detected for r in subtle), len(subtle),
        {k: (v[0], v[1]) for k, v in sorted(by_kind.items())}, len(out.false_positives),
        len(diag) - m.collateral_count(diag), merged_hours(d.started_at, d.finished_at, windows),
        len(alerts),
    )  # fmt: skip


def eval_forecast(
    p: FParams, cfg: ForecastConfig, data: Any, d: RunData, settings: Settings
) -> FRow:
    c = with_forecast(cfg, p)
    alerts = replay_forecast(
        c, data, max_gap=settings.sample_gap_seconds, tolerance=settings.window_tolerance_seconds
    )
    recs = to_recs(alerts)
    fills = [i for i in d.injections if i.kind == "disk-trend"]
    false_f = sum(
        1 for a in recs
        if not any(a.node == i.node and i.injected_at <= a.started_at <= i.cleared_at + d.tolerance
                   for i in fills)
    )  # fmt: skip
    ev = evaluate_forecast(d, data, recs, c)
    leads = [e.lead_seconds for e in ev if e.lead_seconds is not None]
    return FRow(p, sum(e.detected for e in ev), len(fills), false_f,
                statistics.median(leads) if leads else None, leads)  # fmt: skip


async def tune(
    engine: AsyncEngine, run_id: uuid.UUID, cfg_path: Path, model_dir: Path,
    version: str | None, settings: Settings, out_dir: Path,
) -> dict[str, Any]:  # fmt: skip
    cfg: MlConfig = load_config(cfg_path)
    if cfg.anomaly is None or cfg.forecast is None:
        raise ValueError("the ML config needs both `anomaly` and `forecast`")
    model = load_model(model_dir, version)
    d = await load_run(engine, run_id)
    if d.name != TUNING_PLAN or d.status != "completed":
        raise ValueError(f"run {run_id} is {d.name}/{d.status}; need a completed {TUNING_PLAN} run")
    if d.mode != "detection":
        raise ValueError("the tuning run must be a `detection` run (ML is evaluated by replay)")
    lo, hi = d.started_at - LEAD_IN, d.finished_at
    await assert_window_free(engine, run_id, lo, hi)
    for n in model.manifest.nodes.values():  # the model must not have seen this run
        if n.train_to >= d.started_at:
            raise ValueError("the model was trained on data that overlaps the tuning run")
    data = await load_series(engine, set(SIGNAL_METRICS) | {cfg.forecast.metric}, lo, hi)
    others = other_alerts(d)
    arows = [eval_anomaly(p, cfg.anomaly, model, data, others, d, settings) for p in a_grid()]
    frows = [eval_forecast(p, cfg.forecast, data, d, settings) for p in f_grid()]
    a_sel, a_feasible, a_fb = select_anomaly(arows)
    f_sel, f_feasible, f_fb = select_forecast(frows)
    res = {
        "run_id": str(run_id), "model": model.manifest.version,
        "plan_sha256": d.config.get("plan_sha256"),
        "anomaly": {"chosen": asdict(a_sel), "feasible": a_feasible, "fallback": a_fb,
                    "grid": [asdict(r) for r in arows]},
        "forecast": {"chosen": asdict(f_sel), "feasible": f_feasible, "fallback": f_fb,
                     "grid": [asdict(r) for r in frows]},
    }  # fmt: skip
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "selection.json").write_text(json.dumps(res, default=str, indent=2) + "\n")
    _write_csv(out_dir, arows, frows, a_sel, f_sel)
    return res


def _write_csv(
    out_dir: Path, arows: list[ARow], frows: list[FRow], a_sel: ARow, f_sel: FRow
) -> None:
    with (out_dir / "grid-anomaly.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            ["q", "for_seconds", "quiet", "detected", "total", "fp_raw", "fp_rule_1b",
             "clean_hours", "fp_per_hour", "alerts", "chosen"]
        )  # fmt: skip
        for a in sorted(arows, key=lambda x: (x.fp_per_hour > FP_BUDGET_PER_HOUR, *a_sort_key(x))):
            w.writerow(
                [*a.p.tup(), a.detected, a.total, a.fp, a.fp_rule_1b, f"{a.clean_hours:.3f}",
                 f"{a.fp_per_hour:.3f}", a.alerts, int(a is a_sel)]
            )  # fmt: skip
    with (out_dir / "grid-forecast.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            ["window", "gate", "detected", "total", "false_forecasts", "lead_median_s", "chosen"]
        )
        for g in sorted(frows, key=f_sort_key):
            lead = "" if g.lead_median is None else f"{g.lead_median:.0f}"
            w.writerow(
                [g.p.window, g.p.gate, g.detected, g.total, g.false_forecasts, lead,
                 int(g is f_sel)]
            )  # fmt: skip
