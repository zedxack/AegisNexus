"""Training on CLEAN data only (ADR 0009 section 4).

Clean = the windows of negative scenarios (kind `none`, load only) of a `soak` run and, optionally,
of a `tuning` run. The tool REFUSES anything else: a run of any other plan, a window that
overlaps a fault injection (+ margin) of any run, and any overlap with a `baseline` or `holdout`
run (the test sets must never be seen by a model). The audit trail (runs, windows, row counts) is
written into the model manifest.
"""

import hashlib
import json
import platform
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import numpy as np
import numpy.typing as npt
import sklearn
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.ml.config import AnomalyConfig
from app.analyzer.ml.features import (
    FEATURE_SPEC_VERSION,
    SPEC_V2,
    build_frame,
    feature_names,
    window_features,
)
from app.analyzer.ml.model import (
    Manifest,
    ModelError,
    NodeInfo,
    NodeModel,
    TrainParams,
    fit_node,
    make_version,
)
from app.experiments.report import load_run
from app.experiments.tuning import load_series

ALLOWED_PLANS = {"soak", "tuning"}
FORBIDDEN_PLANS = ("baseline", "holdout")
FAULT_MARGIN = timedelta(seconds=300)  # keep this far from any injection of any run
MIN_WINDOW_SECONDS = 300  # shorter clean windows are not worth a feature window


@dataclass(frozen=True)
class CleanWindow:
    run_id: UUID
    plan: str
    scenario_key: str
    lo: datetime
    hi: datetime


def subtract_intervals(
    windows: list[CleanWindow], excluded: list[tuple[datetime, datetime]]
) -> list[CleanWindow]:
    """Cut the excluded intervals (e.g. a docker build disturbing the nodes) out of the windows;
    pieces shorter than MIN_WINDOW_SECONDS are dropped."""
    out = windows
    for ex_lo, ex_hi in excluded:
        nxt: list[CleanWindow] = []
        for w in out:
            if ex_hi <= w.lo or ex_lo >= w.hi:
                nxt.append(w)
                continue
            for lo, hi in ((w.lo, min(w.hi, ex_lo)), (max(w.lo, ex_hi), w.hi)):
                if (hi - lo).total_seconds() >= MIN_WINDOW_SECONDS:
                    nxt.append(replace(w, lo=lo, hi=hi))
        out = nxt
    return out


async def clean_windows(
    engine: AsyncEngine,
    run_ids: list[UUID],
    *,
    margin: timedelta = timedelta(seconds=30),
    exclude: list[tuple[datetime, datetime]] | None = None,
) -> list[CleanWindow]:
    out: list[CleanWindow] = []
    for rid in run_ids:
        d = await load_run(engine, rid)
        if d.name not in ALLOWED_PLANS:
            raise ModelError(
                f"run {rid} is plan {d.name!r}; only {sorted(ALLOWED_PLANS)} may train"
            )
        if d.name == "soak" and d.status not in ("completed", "interrupted"):
            raise ModelError(f"soak run {rid} is {d.status}")
        if d.name == "tuning" and d.status != "completed":
            raise ModelError(f"tuning run {rid} is {d.status}")
        for i in d.injections:
            if not i.negative:
                continue
            lo, hi = i.injected_at + margin, i.cleared_at - margin
            if any(  # aborted/failed injections or resume gaps inside the window
                a_lo <= hi and a_hi >= lo for a_lo, a_hi, _ in d.aborted
            ):
                continue
            if (hi - lo).total_seconds() >= MIN_WINDOW_SECONDS:
                out.append(CleanWindow(rid, d.name, i.scenario_key, lo, hi))
    if not out:
        raise ModelError("no clean windows (negative scenarios) in the given runs")
    out = await _clip_to_clean(engine, out)
    out = subtract_intervals(out, exclude or [])
    if not out:
        raise ModelError("no clean window is left after excluding the surroundings of faults")
    return sorted(out, key=lambda w: w.lo)


async def _clip_to_clean(engine: AsyncEngine, windows: list[CleanWindow]) -> list[CleanWindow]:
    lo, hi = min(w.lo for w in windows), max(w.hi for w in windows)
    async with engine.connect() as conn:
        forbidden = (
            await conn.execute(
                text(
                    "SELECT id, name, started_at FROM experiment_runs WHERE name = ANY(:n) "
                    "AND started_at <= :hi AND coalesce(finished_at, now()) >= :lo"
                ),
                {"n": list(FORBIDDEN_PLANS), "lo": lo, "hi": hi},
            )
        ).all()
        if forbidden:
            raise ModelError(
                "training span overlaps a test-set run: "
                + ", ".join(f"{r.name} {str(r.id)[:8]}" for r in forbidden)
            )
        faults = (
            await conn.execute(
                text(
                    "SELECT scenario_key, kind, injected_at, cleared_at FROM fault_injections "
                    "WHERE kind <> 'none' AND injected_at IS NOT NULL "
                    "AND injected_at <= :hi AND coalesce(cleared_at, injected_at) >= :lo"
                ),
                {"lo": lo - FAULT_MARGIN, "hi": hi + FAULT_MARGIN},
            )
        ).all()
    out: list[CleanWindow] = []
    for w in windows:
        lo, hi = w.lo, w.hi
        for f in faults:
            f_lo = f.injected_at - FAULT_MARGIN
            f_hi = (f.cleared_at or f.injected_at) + FAULT_MARGIN
            if f_lo > hi or f_hi < lo:
                continue
            if f_lo <= lo:  # the fault (+ its after-effects) ends inside the window's start
                lo = max(lo, f_hi)
            elif f_hi >= hi:
                hi = min(hi, f_lo)
            else:
                raise ModelError(
                    f"fault {f.scenario_key} ({f.kind}) at {f.injected_at:%F %T} lies INSIDE the "
                    f"clean window {w.scenario_key} {w.lo:%F %T}: not a clean window"
                )
        if (hi - lo).total_seconds() >= MIN_WINDOW_SECONDS:
            out.append(CleanWindow(w.run_id, w.plan, w.scenario_key, lo, hi))
    return out


def split_and_stack(
    per_window: list[tuple[CleanWindow, npt.NDArray[np.float64], list[datetime]]],
    val_fraction: float,
    purge_seconds: float,
) -> tuple[npt.NDArray[np.float64], int, datetime, datetime, datetime]:
    """Chronological train/validation split over all windows of one node; rows within
    `purge_seconds` before the validation start are dropped (their feature windows overlap it)."""
    rows = sorted(
        ((ts, x) for _, mat, tss in per_window for ts, x in zip(tss, mat, strict=True)),
        key=lambda r: r[0],
    )
    if not rows:
        raise ModelError("no feature windows")
    n_val = max(1, int(len(rows) * val_fraction))
    cut = rows[len(rows) - n_val][0]
    train = [x for ts, x in rows if ts < cut - timedelta(seconds=purge_seconds)]
    val = [x for ts, x in rows if ts >= cut]
    mat = np.vstack([*train, *val])
    return mat, len(train), rows[0][0], cut, rows[-1][0]


async def train(
    engine: AsyncEngine,
    run_ids: list[UUID],
    cfg: AnomalyConfig,
    params: TrainParams,
    max_gap: float,
    hosts: list[str] | None = None,
    exclude: list[tuple[datetime, datetime]] | None = None,
    spec: str = FEATURE_SPEC_VERSION,
) -> tuple[Manifest, dict[str, NodeModel]]:
    feature_names(spec)  # validates
    windows = await clean_windows(engine, run_ids, exclude=exclude)
    lo, hi = min(w.lo for w in windows), max(w.hi for w in windows)
    data = await load_series(engine, _metrics(), lo, hi)
    by_host: dict[str, dict[tuple[str, str], list[tuple[datetime, float]]]] = {}
    for (host, metric, label), samples in data.items():
        by_host.setdefault(host, {})[(metric, label)] = samples
    models: dict[str, NodeModel] = {}
    infos: dict[str, NodeInfo] = {}
    digest = hashlib.sha256()
    for host in sorted(by_host):
        if hosts and host not in hosts:
            continue
        per_window = (
            _windows_v2(by_host[host], windows, cfg, max_gap)
            if spec == SPEC_V2
            else _windows_v1(by_host[host], windows, cfg, max_gap)
        )
        if not per_window:
            continue
        mat, val_start, t0, t_val, t1 = split_and_stack(
            per_window, params.val_fraction, cfg.window_seconds
        )
        nm, thr, qs, exceed = fit_node(mat, params, val_start)
        models[host] = nm
        digest.update(mat.tobytes())
        infos[host] = NodeInfo(
            file=f"{host}.joblib", sha256="", n_train=val_start, n_val=len(mat) - val_start,
            threshold=thr, score_quantiles=qs, val_exceed_rate=exceed,
            train_from=t0, val_from=t_val, train_to=t1,
        )  # fmt: skip
    if not models:
        raise ModelError("no node had enough clean feature windows")
    digest.update(json.dumps(params.model_dump(), sort_keys=True).encode())
    now = datetime.now(UTC)
    manifest = Manifest(
        version=make_version(digest.hexdigest(), now),
        created_at=now,
        feature_spec=spec,
        feature_names=list(feature_names(spec)),
        window_seconds=cfg.window_seconds,
        min_rows=cfg.min_rows,
        max_gap=max_gap,
        params=params,
        sklearn_version=sklearn.__version__,
        numpy_version=np.__version__,
        sources=_sources(windows),
        nodes=infos,
    )
    return manifest, models


PerWindow = list[tuple[CleanWindow, npt.NDArray[np.float64], list[datetime]]]
HostSamples = dict[tuple[str, str], list[tuple[datetime, float]]]


def _windows_v1(
    samples: HostSamples, windows: list[CleanWindow], cfg: AnomalyConfig, max_gap: float
) -> PerWindow:
    """Raw-level features: every clean window is its own frame (nothing outside it is read)."""
    out: PerWindow = []
    for w in windows:
        sub = {k: [(t, v) for t, v in s if w.lo <= t <= w.hi] for k, s in samples.items()}
        frame = build_frame(sub)
        if frame is None:
            continue
        idx, x = window_features(frame, cfg.window_seconds, cfg.min_rows, max_gap)
        if idx:
            out.append((w, x, [frame.ts[i] for i in idx]))
    return out


def _windows_v2(
    samples: HostSamples, windows: list[CleanWindow], cfg: AnomalyConfig, max_gap: float
) -> PerWindow:
    """Baseline-relative features (ADR 0009 section 14): the EWMA baseline needs history, so each
    RUN's span (first clean window start .. last clean window end of that run) is one frame, exactly
    like the live analyzer reads history. Soak runs contain no faults; baseline/holdout runs are
    refused by clean_windows, and the span never leaves the run's own clean windows' hull. Windows
    wholly inside a clean window only (the feature window may not reach outside it)."""
    out: PerWindow = []
    for run_id in dict.fromkeys(w.run_id for w in windows):
        mine = [w for w in windows if w.run_id == run_id]
        lo, hi = min(w.lo for w in mine), max(w.hi for w in mine)
        sub = {k: [(t, v) for t, v in s if lo <= t <= hi] for k, s in samples.items()}
        frame = build_frame(sub)
        if frame is None:
            continue
        for w in mine:
            ends = [
                i
                for i, t in enumerate(frame.ts)
                if w.lo + timedelta(seconds=cfg.window_seconds) <= t <= w.hi
            ]
            idx, x = window_features(
                frame, cfg.window_seconds, cfg.min_rows, max_gap, ends, SPEC_V2
            )
            if idx:
                out.append((w, x, [frame.ts[i] for i in idx]))
    return out


def _metrics() -> set[str]:
    from app.analyzer.ml.features import SIGNAL_METRICS

    return set(SIGNAL_METRICS)


def _sources(windows: list[CleanWindow]) -> list[dict[str, Any]]:
    return [
        {
            "run_id": str(w.run_id), "plan": w.plan, "scenario": w.scenario_key,
            "from": w.lo.isoformat(), "to": w.hi.isoformat(),
            "python": platform.python_version(),
        }
        for w in windows
    ]  # fmt: skip
