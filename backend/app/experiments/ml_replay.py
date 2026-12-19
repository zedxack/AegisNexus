"""Offline sanity check of the ML detectors on TUNING + SOAK data (Stage 9, ADR 0009 section 8).

Replays recorded samples through the production decision code (app.analyzer.ml.replay), matches
the alerts to the ground truth with the Stage 7 rules and measures, additionally, the forecast
(warning lead time and ETA error). Safety: only runs of the plans `tuning` and `soak` are accepted
and the replay window may not overlap ANY other experiment run - so `baseline` and `holdout`
cannot be touched, not even by accident.
"""

import json
import statistics
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.adaptive.replay import ReplayAlert
from app.analyzer.ml.config import ForecastConfig, MlConfig
from app.analyzer.ml.features import SIGNAL_METRICS
from app.analyzer.ml.forecast import forecast_series
from app.analyzer.ml.model import LoadedModel, load_model
from app.analyzer.ml.replay import replay_ml
from app.core.config import Settings
from app.experiments import matching as m
from app.experiments.report import RunData, load_run
from app.experiments.tuning import load_series, merged_hours

LEAD_IN = timedelta(minutes=15)  # history before the first injection (feature/forecast windows)
DETECTOR_OF = {"ml_anomaly": "ml", "disk_forecast": "forecast"}


CLEAN_PLANS = ("soak", "tuning", "tuning-ml")  # overlapping these is harmless (never a test set)


async def assert_window_free(
    engine: AsyncEngine, run_id: uuid.UUID, lo: datetime, hi: datetime
) -> None:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id, name FROM experiment_runs WHERE id <> :r "
                    "AND started_at <= :hi AND coalesce(finished_at, now()) >= :lo "
                    "AND name <> ALL(:ok)"
                ),
                {"r": run_id, "lo": lo, "hi": hi, "ok": list(CLEAN_PLANS)},
            )
        ).all()
    if rows:
        raise ValueError(
            "replay window overlaps other experiment run(s): "
            + ", ".join(f"{r.name} {str(r.id)[:8]}" for r in rows)
        )


def to_recs(alerts: list[ReplayAlert]) -> list[m.AlertRec]:
    ns = uuid.UUID(int=0)
    return [
        m.AlertRec(
            uuid.uuid5(ns, f"{i}:{a.rule_key}:{a.hostname}:{a.label}:{a.started_at.isoformat()}"),
            a.hostname, a.rule_key, a.label, DETECTOR_OF.get(a.rule_key, "ml"), a.started_at,
            a.resolved_at,
        )
        for i, a in enumerate(alerts)
    ]  # fmt: skip


@dataclass
class ForecastEval:
    scenario_key: str
    repetition: int
    node: str
    detected: bool
    truth_cross: datetime | None  # when the disk reaches the limit
    extrapolated: bool  # the injected line stopped before the limit: truth = the ideal line
    alert_at: datetime | None
    lead_seconds: float | None  # truth_cross - alert_at (warning lead time)
    eta_error_at_alert: float | None  # predicted full time - truth (signed seconds)
    eta_error_at_fraction: dict[str, float | None]  # same, sampled at 25/50/75 % of the ramp


def _nearest(times: list[datetime], t: datetime) -> datetime | None:
    return min(times, key=lambda x: abs((x - t).total_seconds()), default=None)


def _eta_error(eta_at: dict[datetime, float], truth: datetime, t: datetime | None) -> float | None:
    """Signed error (s) of the prediction made at `t`: predicted full time - true full time."""
    eta = eta_at.get(t) if t is not None else None
    if t is None or eta is None or eta == float("inf"):
        return None
    return (t + timedelta(seconds=eta) - truth).total_seconds()


def evaluate_forecast(
    d: RunData, data: dict[tuple[str, str, str], list[tuple[datetime, float]]],
    alerts: list[m.AlertRec], cfg: ForecastConfig,
) -> list[ForecastEval]:  # fmt: skip
    """Warning lead time and ETA error for every disk-trend injection (ADR 0009 section 7).

    Truth = the moment the disk reaches cfg.limit_percent (first sample >= limit - 0.5). If the
    injected line stops before the limit, the truth is the same line extrapolated (flagged)."""
    out: list[ForecastEval] = []
    for inj in d.injections:
        key = (inj.node, cfg.metric, "/data")
        if inj.kind != "disk-trend" or key not in data:
            continue
        window = [(t, v) for t, v in data[key] if inj.injected_at <= t <= inj.cleared_at]
        if len(window) < 5:
            continue
        reached = next((t for t, v in window if v >= cfg.limit_percent - 0.5), None)
        if reached is not None:
            truth, extrap = reached, False
        else:
            target = _target_of(d, inj)
            frac = (cfg.limit_percent - window[0][1]) / max(target - window[0][1], 1e-9)
            truth, extrap = inj.injected_at + timedelta(seconds=inj.duration_seconds * frac), True
        evidence = forecast_series([(t, v) for t, v in data[key] if t <= inj.cleared_at], cfg)
        eta_at = {t: eta for t, eta, _ in evidence}
        times = sorted(eta_at)

        ramp = (truth - inj.injected_at).total_seconds()
        frac_err = {
            str(f): _eta_error(
                eta_at, truth, _nearest(times, inj.injected_at + timedelta(seconds=ramp * f))
            )
            for f in (0.25, 0.5, 0.75)
        }
        hits = sorted(
            (a for a in alerts if a.rule_key == cfg.key and m.alert_matches(a, inj, d.tolerance)),
            key=lambda a: a.started_at,
        )
        first = hits[0] if hits else None
        out.append(
            ForecastEval(
                inj.scenario_key, inj.repetition, inj.node, first is not None, truth, extrap,
                first.started_at if first else None,
                (truth - first.started_at).total_seconds() if first else None,
                _eta_error(eta_at, truth, _nearest(times, first.started_at)) if first else None,
                frac_err,
            )
        )  # fmt: skip
    return out


def _target_of(d: RunData, inj: m.Injection) -> float:
    """The `target_percent` the plan gave this scenario (stored in the run's plan)."""
    plan = yaml.safe_load(d.config.get("plan_text") or "{}") or {}
    for sc in plan.get("scenarios", []):
        if sc.get("key") == inj.scenario_key:
            return float(sc.get("params", {}).get("target_percent", 80))
    return 80.0


@dataclass
class TuningResult:
    run_id: str
    subtle_detected: int
    subtle_total: int
    by_kind: dict[str, tuple[int, int]]
    by_rule: dict[str, int]  # matched alerts per rule key
    mttd_median: dict[str, float | None]
    false_positives: int  # RAW count by the unchanged Stage 7 rule (primary)
    fp_by_rule: dict[str, int]
    fp_details: list[dict[str, str]]  # one per FP: time, node, rule, diagnosis
    fp_rule_1b: int  # same alerts counted under pre-registered rule 1b (secondary)
    clean_hours: float
    forecast: list[ForecastEval]


def _evaluate_tuning(
    d: RunData, alerts: list[ReplayAlert], data: Any, cfg: MlConfig
) -> TuningResult:  # fmt: skip
    recs = to_recs(alerts)
    out = m.match(
        d.injections, recs, [], tolerance=d.tolerance, run_start=d.started_at,
        run_end=d.finished_at, aborted_windows=d.aborted,
    )  # fmt: skip
    subtle = [r for r in out.results if r.injection.subtle and not r.injection.negative]
    by_kind: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    mttd: dict[str, list[float]] = defaultdict(list)
    by_rule: dict[str, int] = defaultdict(int)
    for r in subtle:
        by_kind[r.injection.kind][0] += int(r.detected)
        by_kind[r.injection.kind][1] += 1
        if r.mttd is not None:
            mttd[r.injection.kind].append(r.mttd)
        for a in r.matched:
            by_rule[a.rule_key] += 1
    fp_rule: dict[str, int] = defaultdict(int)
    for a in out.false_positives:
        fp_rule[a.rule_key] += 1
    windows = [(i.injected_at, i.cleared_at + d.tolerance) for i in d.injections if not i.negative]
    windows += [(lo, hi) for lo, hi, _ in d.aborted]
    fc = (
        evaluate_forecast(d, data, recs, cfg.forecast)
        if cfg.forecast and cfg.forecast.enabled
        else []
    )  # fmt: skip
    diag = m.diagnose_false_positives(
        out, d.injections, tolerance=d.tolerance,
        aftermath=timedelta(seconds=cfg.anomaly.window_seconds if cfg.anomaly else 0),
    )  # fmt: skip
    details = [
        {"time": x.alert.started_at.isoformat(), "node": x.alert.node, "rule": x.alert.rule_key,
         "diagnosis": x.context}
        for x in diag
    ]  # fmt: skip
    return TuningResult(
        str(d.run_id), sum(r.detected for r in subtle), len(subtle),
        {k: (v[0], v[1]) for k, v in sorted(by_kind.items())}, dict(by_rule),
        {k: statistics.median(v) for k, v in mttd.items()}, len(out.false_positives),
        dict(fp_rule), details, len(diag) - m.collateral_count(diag),
        merged_hours(d.started_at, d.finished_at, windows), fc,
    )  # fmt: skip


@dataclass
class SoakResult:
    run_id: str
    hours_total: float
    hours_oos: float  # after each node's validation start (threshold-calibration data)
    alerts_total: int
    alerts_oos: int
    by_rule: dict[str, int]
    note: str


def _evaluate_soak(d: RunData, alerts: list[ReplayAlert], model: LoadedModel | None) -> SoakResult:
    wins = [(i.injected_at, i.cleared_at) for i in d.injections if i.negative]
    inside = [a for a in alerts if any(lo <= a.started_at <= hi for lo, hi in wins)]
    hours = sum((hi - lo).total_seconds() for lo, hi in wins) / 3600 * 1.0
    # per node: the validation part of the model manifest is out-of-sample
    oos_alerts = 0
    oos_hours = 0.0
    hosts = sorted({a.hostname for a in alerts} | (set(model.manifest.nodes) if model else set()))
    for h in hosts:
        vf = model.manifest.nodes[h].val_from if model and h in model.manifest.nodes else None
        if vf is None:
            continue
        oos_alerts += sum(
            1 for a in inside if a.hostname == h and a.started_at >= vf
        )  # fmt: skip
        oos_hours += sum(max(0.0, (hi - max(lo, vf)).total_seconds()) for lo, hi in wins) / 3600
    by_rule: dict[str, int] = defaultdict(int)
    for a in inside:
        by_rule[a.rule_key] += 1
    n_nodes = max(1, len(model.manifest.nodes) if model else 3)
    return SoakResult(
        str(d.run_id), hours, oos_hours / n_nodes, len(inside), oos_alerts, dict(by_rule),
        f"hours are wall-clock hours of the soak windows (all {n_nodes} nodes in parallel); "
        "alerts are summed over nodes",
    )  # fmt: skip


async def ml_replay(
    engine: AsyncEngine, cfg: MlConfig, model_dir: Path, version: str | None,
    tuning_run: uuid.UUID, soak_run: uuid.UUID, settings: Settings, out_dir: Path,
) -> dict[str, Any]:  # fmt: skip
    model: LoadedModel | None = None
    if cfg.anomaly and cfg.anomaly.enabled:
        model = load_model(model_dir, version)
    metrics = set(SIGNAL_METRICS) | ({cfg.forecast.metric} if cfg.forecast else set())
    gap, tol = settings.sample_gap_seconds, settings.window_tolerance_seconds
    res: dict[str, Any] = {"model": model.manifest.version if model else None}

    dt = await load_run(engine, tuning_run)
    if dt.name != "tuning" or dt.status != "completed":
        raise ValueError(f"run {tuning_run} is {dt.name}/{dt.status}; need a completed tuning run")
    lo, hi = dt.started_at - LEAD_IN, dt.finished_at
    await assert_window_free(engine, tuning_run, lo, hi)
    data = await load_series(engine, metrics, lo, hi)
    alerts = replay_ml(cfg, model, data, max_gap=gap, tolerance=tol)
    res["tuning"] = _evaluate_tuning(dt, alerts, data, cfg)

    ds = await load_run(engine, soak_run)
    if ds.name != "soak":
        raise ValueError(f"run {soak_run} is plan {ds.name!r}; need a soak run")
    wins = [i for i in ds.injections if i.negative]
    s_lo, s_hi = min(i.injected_at for i in wins), max(i.cleared_at for i in wins)
    await assert_window_free(engine, soak_run, s_lo, s_hi)
    sdata = await load_series(engine, metrics, s_lo, s_hi)
    res["soak"] = _evaluate_soak(
        ds, replay_ml(cfg, model, sdata, max_gap=gap, tolerance=tol), model
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, default=_jsonable, indent=2) + "\n")
    (out_dir / "summary.md").write_text(render_markdown(res))
    return res


def _jsonable(o: Any) -> Any:
    if isinstance(o, datetime):
        return o.isoformat()
    if hasattr(o, "__dataclass_fields__"):
        return asdict(o)
    raise TypeError(type(o))


def render_markdown(res: dict[str, Any]) -> str:
    t: TuningResult = res["tuning"]
    s: SoakResult = res["soak"]
    mttd = {k: (round(v) if v is not None else None) for k, v in t.mttd_median.items()}
    kinds = ", ".join(f"{k} {a}/{b}" for k, (a, b) in t.by_kind.items())
    lines = [
        f"# ML sanity (Stage 9, 1-faza) — model `{res['model']}`",
        "",
        "Faqat tuning run va soak ma'lumotlari (baseline/holdout ishlatilmagan). Bu — sozlash "
        "emas, tekshiruv: parametrlar default.",
        "",
        f"## Tuning run {t.run_id[:8]} (model uni ko'rmagan)",
        f"* nozik nosozliklar: {t.subtle_detected}/{t.subtle_total} ({kinds})",
        f"* mos kelgan alertlar (qoida bo'yicha): {t.by_rule}",
        f"* MTTD mediana (s): {mttd}",
        f"* **FP (asosiy, o'zgarmagan Stage 7 qoidasi): {t.false_positives}** ({t.fp_by_rule}), "
        f"toza soat {t.clean_hours:.2f} → "
        f"{t.false_positives / t.clean_hours if t.clean_hours else float('nan'):.2f}/soat",
        f"* FP, pre-registered 1b qoidasi bo'yicha (ikkilamchi): {t.fp_rule_1b}",
        "",
        "| vaqt (UTC) | node | qoida | tashxis |",
        "|---|---|---|---|",
        *[
            f"| {x['time'][11:19]} | {x['node']} | {x['rule']} | {x['diagnosis']} |"
            for x in t.fp_details
        ],
        "",
        "### Prognoz (disk-trend)",
        "| stsenariy | rep | node | topildi | lead (s) | ETA xato alertda (s) "
        "| ETA xato 25/50/75 % (s) | haqiqat |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for f in t.forecast:
        fr = "/".join("—" if v is None else f"{v:.0f}" for v in f.eta_error_at_fraction.values())
        lead = "—" if f.lead_seconds is None else f"{f.lead_seconds:.0f}"
        err = "—" if f.eta_error_at_alert is None else f"{f.eta_error_at_alert:.0f}"
        lines.append(
            f"| {f.scenario_key} | {f.repetition} | {f.node} | {'ha' if f.detected else 'yo`q'} | "
            f"{lead} | {err} | {fr} | {'ekstrapolyatsiya' if f.extrapolated else 'kuzatilgan'} |"
        )
    lines += [
        "",
        f"## Soak {s.run_id[:8]} ({s.hours_total:.2f} soat, har node'da)",
        f"* alertlar jami: {s.alerts_total} ({s.by_rule}); validatsiya qismida (out-of-sample): "
        f"{s.alerts_oos} / {s.hours_oos:.2f} soat/node",
        f"* {s.note}",
        "",
    ]
    return "\n".join(lines)
