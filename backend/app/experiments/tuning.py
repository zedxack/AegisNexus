"""Offline parameter search for the adaptive detectors (Stage 8, ADR 0008 section 7).

Replays the samples recorded during ONE live `tuning` run through the production detector code
(app.analyzer.adaptive.replay -> detectors.advance) for every configuration of a fixed grid,
matches the resulting alerts to the run's ground truth with the Stage 7 matching rules, and
applies the selection rule that was committed BEFORE any tuning data existed
(docs/adaptive.md "Tuning: oldindan e'lon qilingan tanlash qoidasi").

Safety: the tool only accepts a run of the plan `tuning` and refuses a replay window that overlaps
any other experiment run (in particular `baseline`, the test set).
"""

import itertools
import json
import math
import uuid
from collections import defaultdict
from dataclasses import asdict, astuple, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.adaptive.config import AdaptiveConfig, CusumDetector, EwmaDetector, load_config
from app.analyzer.adaptive.replay import ReplayAlert, SeriesData, replay_config
from app.core.config import Settings
from app.experiments import matching as m
from app.experiments.report import RunData, load_run
from app.experiments.stats import wilson_interval

FP_BUDGET_PER_HOUR = 0.5  # X in the pre-registered rule
TUNING_PLAN = "tuning"


@dataclass(frozen=True, order=True)
class Params:
    k: float
    alpha: float
    for_seconds: int
    sigma_scale: float
    h: float

    def changed_vs(self, other: "Params") -> int:
        return sum(a != b for a, b in zip(astuple(self), astuple(other), strict=True))


INITIAL = Params(k=4.0, alpha=0.01, for_seconds=60, sigma_scale=1.0, h=12.0)
K = (3.0, 4.0, 5.0)
ALPHA = (0.005, 0.01, 0.03)
FOR_SECONDS = (30, 60, 120)
SIGMA_SCALE = (0.5, 1.0, 2.0)
H = (6.0, 8.0, 12.0)


def grid() -> list[Params]:
    return [Params(*p) for p in itertools.product(K, ALPHA, FOR_SECONDS, SIGMA_SCALE, H)]


def apply_params(base: AdaptiveConfig, p: Params) -> AdaptiveConfig:
    """`base` must hold the INITIAL parameters: sigma_scale multiplies the base `min_sigma`."""
    dets: list[dict[str, Any]] = []
    for d in base.detectors:
        raw = d.model_dump()
        if isinstance(d, EwmaDetector):
            raw |= {"k": p.k, "alpha": p.alpha, "for_seconds": p.for_seconds,
                    "min_sigma": d.min_sigma * p.sigma_scale}  # fmt: skip
        elif isinstance(d, CusumDetector):
            raw |= {"h": p.h, "min_sigma": d.min_sigma * p.sigma_scale}
        dets.append(raw)
    return AdaptiveConfig.model_validate(base.model_dump() | {"detectors": dets})


INITIAL_MIN_SIGMA = {"cpu_anomaly": 3.0, "mem_anomaly": 1.0, "disk_anomaly": 0.5, "mem_drift": 1.0}


def assert_base_is_initial(base: AdaptiveConfig) -> None:
    for d in base.detectors:
        want = INITIAL_MIN_SIGMA.get(d.key)
        if isinstance(d, EwmaDetector | CusumDetector) and want is not None and d.min_sigma != want:
            raise ValueError(f"{d.key}: min_sigma {d.min_sigma} is not the initial {want}")
    for d in base.detectors:
        if isinstance(d, EwmaDetector) and (d.k, d.alpha, d.for_seconds) != (
            INITIAL.k, INITIAL.alpha, INITIAL.for_seconds
        ):  # fmt: skip
            raise ValueError(f"{d.key}: base config is not the initial one (k/alpha/for_seconds)")
        if isinstance(d, CusumDetector) and d.h != INITIAL.h:
            raise ValueError(f"{d.key}: base config is not the initial one (h)")


# ---------------------------------------------------------------------------- data + guards


async def assert_window_is_tuning_only(
    engine: AsyncEngine, run_id: uuid.UUID, d: RunData, soak_start: datetime
) -> None:
    if d.name != TUNING_PLAN:
        raise ValueError(f"run {run_id} is plan {d.name!r}; only {TUNING_PLAN!r} may be replayed")
    if d.status != "completed":
        raise ValueError(f"run {run_id} is {d.status}, not completed")
    if soak_start >= d.started_at:
        raise ValueError("soak start must be before the tuning run start")
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id, name, started_at FROM experiment_runs WHERE id <> :r "
                    "AND started_at <= :hi AND coalesce(finished_at, now()) >= :lo"
                ),
                {"r": run_id, "lo": soak_start, "hi": d.finished_at},
            )
        ).all()
    if rows:
        listing = ", ".join(f"{r.name} {str(r.id)[:8]}" for r in rows)
        raise ValueError(f"replay window overlaps other experiment run(s): {listing}")


async def load_series(
    engine: AsyncEngine, metrics: set[str], lo: datetime, hi: datetime
) -> dict[tuple[str, str, str], list[tuple[datetime, float]]]:
    out: dict[tuple[str, str, str], list[tuple[datetime, float]]] = defaultdict(list)
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT s.hostname, x.metric, x.label, x.ts, x.value FROM metric_samples x "
                "JOIN servers s ON s.id = x.server_id WHERE x.metric = ANY(:ms) "
                "AND x.ts >= :lo AND x.ts <= :hi ORDER BY s.hostname, x.metric, x.label, x.ts"
            ),
            {"ms": sorted(metrics), "lo": lo, "hi": hi},
        )
        for r in rows:
            if math.isfinite(r.value):
                out[(r.hostname, r.metric, r.label)].append((r.ts, r.value))
    return dict(out)


# ---------------------------------------------------------------------------- evaluation


@dataclass(frozen=True)
class Row:
    params: Params
    subtle_detected: int
    subtle_total: int
    by_kind: dict[str, tuple[int, int]]
    fp: int
    clean_hours: float
    alerts_total: int

    @property
    def fp_per_hour(self) -> float:
        return self.fp / self.clean_hours if self.clean_hours else math.inf

    @property
    def recall(self) -> float:
        return self.subtle_detected / self.subtle_total if self.subtle_total else 0.0


def merged_hours(lo: datetime, hi: datetime, windows: list[tuple[datetime, datetime]]) -> float:
    """Hours of [lo, hi] outside the UNION of `windows` (they may overlap)."""
    spans = sorted((max(a, lo), min(b, hi)) for a, b in windows if b > lo and a < hi)
    covered, cur_lo, cur_hi = 0.0, None, None
    for a, b in spans:
        if cur_hi is None or a > cur_hi:
            if cur_lo is not None and cur_hi is not None:
                covered += (cur_hi - cur_lo).total_seconds()
            cur_lo, cur_hi = a, b
        else:
            cur_hi = max(cur_hi, b)
    if cur_lo is not None and cur_hi is not None:
        covered += (cur_hi - cur_lo).total_seconds()
    return max((hi - lo).total_seconds() - covered, 0.0) / 3600.0


def to_recs(alerts: list[ReplayAlert]) -> list[m.AlertRec]:
    ns = uuid.UUID(int=0)
    return [
        m.AlertRec(
            uuid.uuid5(ns, f"{i}:{a.rule_key}:{a.hostname}:{a.label}:{a.started_at.isoformat()}"),
            a.hostname, a.rule_key, a.label, "adaptive", a.started_at, a.resolved_at,
        )
        for i, a in enumerate(alerts)
    ]  # fmt: skip


def evaluate(p: Params, alerts: list[ReplayAlert], d: RunData) -> Row:
    out = m.match(
        d.injections, to_recs(alerts), [], tolerance=d.tolerance, run_start=d.started_at,
        run_end=d.finished_at, aborted_windows=d.aborted,
    )  # fmt: skip
    subtle = [r for r in out.results if r.injection.subtle and not r.injection.negative]
    by_kind: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in subtle:
        by_kind[r.injection.kind][0] += int(r.detected)
        by_kind[r.injection.kind][1] += 1
    windows = [
        (i.injected_at, i.cleared_at + d.tolerance) for i in d.injections if not i.negative
    ] + [(lo, hi) for lo, hi, _ in d.aborted]
    return Row(
        p,
        sum(r.detected for r in subtle),
        len(subtle),
        {k: (v[0], v[1]) for k, v in sorted(by_kind.items())},
        len(out.false_positives),
        merged_hours(d.started_at, d.finished_at, windows),
        len(out.true_positive_alerts) + len(out.false_positives),
    )


def display_key(r: Row) -> tuple[Any, ...]:
    """Table order: configurations within the FP budget first, each group in rule order."""
    return (r.fp_per_hour > FP_BUDGET_PER_HOUR, *sort_key(r))


def sort_key(r: Row) -> tuple[Any, ...]:
    """Pre-registered order: max recall, fewer alerts, fewer changed params, smallest tuple."""
    return (-r.subtle_detected, r.alerts_total, r.params.changed_vs(INITIAL), astuple(r.params))


@dataclass
class Selection:
    chosen: Row
    feasible: int
    fallback: bool  # no configuration met the FP budget
    ranked: list[Row] = field(default_factory=list)


def select(rows: list[Row], budget: float = FP_BUDGET_PER_HOUR) -> Selection:
    feasible = [r for r in rows if r.fp_per_hour <= budget]
    fallback = not feasible
    pool = feasible
    if fallback:
        best = min(r.fp_per_hour for r in rows)
        pool = [r for r in rows if r.fp_per_hour == best]
    ranked = sorted(pool, key=sort_key)
    return Selection(ranked[0], len(feasible), fallback, ranked)


def run_grid(
    base: AdaptiveConfig, data: SeriesData, d: RunData, settings: Settings,
    params: list[Params] | None = None,
) -> list[Row]:  # fmt: skip
    rows = []
    for p in params or grid():
        alerts = replay_config(
            apply_params(base, p), data, max_gap=settings.sample_gap_seconds,
            tolerance=settings.window_tolerance_seconds,
        )  # fmt: skip
        rows.append(evaluate(p, alerts, d))
    return rows


# ---------------------------------------------------------------------------- output


def write_csv(rows: list[Row], path: Path, chosen: Params) -> None:
    import csv

    kinds = sorted({k for r in rows for k in r.by_kind})
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["rank", "k", "alpha", "for_seconds", "sigma_scale", "h", "subtle_detected",
                    "subtle_total", *[f"det_{k}" for k in kinds], "fp", "clean_hours",
                    "fp_per_hour", "alerts_total", "feasible", "chosen"])  # fmt: skip
        for i, r in enumerate(sorted(rows, key=display_key), 1):
            p = r.params
            w.writerow([i, p.k, p.alpha, p.for_seconds, p.sigma_scale, p.h, r.subtle_detected,
                        r.subtle_total, *[
                            f"{r.by_kind.get(k, (0, 0))[0]}/{r.by_kind.get(k, (0, 0))[1]}"
                            for k in kinds
                        ], r.fp, f"{r.clean_hours:.3f}", f"{r.fp_per_hour:.3f}", r.alerts_total,
                        int(r.fp_per_hour <= FP_BUDGET_PER_HOUR), int(p == chosen)])  # fmt: skip


def markdown_table(rows: list[Row], chosen: Params) -> str:
    """All configurations (bad ones included), ordered by the selection rule within feasibility."""
    kinds = sorted({k for r in rows for k in r.by_kind})
    cols = [
        "#",
        "k",
        "alpha",
        "for_s",
        "sigma×",
        "h",
        "R",
        *kinds,
        "FP",
        "FP/soat",
        "alertlar",
        "FP≤X",
    ]
    head = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
    ordered = sorted(rows, key=display_key)
    lines = []
    for i, r in enumerate(ordered, 1):
        p = r.params
        mark = " **← tanlangan**" if p == chosen else ""
        kind_cells = " | ".join(
            f"{r.by_kind.get(k, (0, 0))[0]}/{r.by_kind.get(k, (0, 0))[1]}" for k in kinds
        )
        lines.append(
            f"| {i} | {p.k:g} | {p.alpha:g} | {p.for_seconds} | {p.sigma_scale:g} | {p.h:g} | "
            f"{r.subtle_detected}/{r.subtle_total} | {kind_cells} | {r.fp} | "
            f"{r.fp_per_hour:.2f} | {r.alerts_total} | "
            f"{'ha' if r.fp_per_hour <= FP_BUDGET_PER_HOUR else "yo'q"} |{mark}"
        )
    return head + "\n".join(lines) + "\n"


def summary_json(sel: Selection, rows: list[Row], d: RunData, soak_start: datetime) -> str:
    lo, hi = wilson_interval(sel.chosen.subtle_detected, sel.chosen.subtle_total)
    return json.dumps(
        {
            "tuning_run": str(d.run_id),
            "plan_sha256": d.config.get("plan_sha256"),
            "soak_start": soak_start.isoformat(),
            "run_start": d.started_at.isoformat(),
            "run_end": d.finished_at.isoformat(),
            "fp_budget_per_hour": FP_BUDGET_PER_HOUR,
            "configurations": len(rows),
            "feasible": sel.feasible,
            "fallback_used": sel.fallback,
            "chosen": asdict(sel.chosen.params),
            "chosen_result": {
                "subtle_detected": sel.chosen.subtle_detected,
                "subtle_total": sel.chosen.subtle_total,
                "recall_wilson95": [round(lo, 3), round(hi, 3)],
                "by_kind": {k: list(v) for k, v in sel.chosen.by_kind.items()},
                "fp": sel.chosen.fp,
                "clean_hours": round(sel.chosen.clean_hours, 3),
                "fp_per_hour": round(sel.chosen.fp_per_hour, 3),
                "alerts_total": sel.chosen.alerts_total,
            },
            "tied_with_chosen_on_recall_and_alerts": sum(
                1
                for r in sel.ranked
                if (r.subtle_detected, r.alerts_total)
                == (sel.chosen.subtle_detected, sel.chosen.alerts_total)
            ),  # fmt: skip
        },
        indent=2,
    )


async def tune(
    engine: AsyncEngine, run_id: uuid.UUID, soak_start: datetime, base_path: Path, out: Path,
    settings: Settings,
) -> Selection:  # fmt: skip
    d = await load_run(engine, run_id)
    await assert_window_is_tuning_only(engine, run_id, d, soak_start)
    base = load_config(base_path)
    assert_base_is_initial(base)
    data = await load_series(engine, {x.metric for x in base.enabled()}, soak_start, d.finished_at)
    rows = run_grid(base, data, d, settings)
    sel = select(rows)
    out.mkdir(parents=True, exist_ok=True)
    (out / "adaptive.initial.yml").write_text(base_path.read_text())
    write_csv(rows, out / "grid.csv", sel.chosen.params)
    (out / "grid.md").write_text(markdown_table(rows, sel.chosen.params))
    (out / "selection.json").write_text(summary_json(sel, rows, d, soak_start) + "\n")
    return sel
