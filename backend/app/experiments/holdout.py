# ruff: noqa: E501
"""Stage 9 phase 2b: report of the ONE live holdout run (ADR 0009 sections 8 and 14).

Everything is computed from the database; the frozen configuration is never changed.

* Arms are obtained by FILTERING THE SAME RUN's alerts by `detector` (identical injections, same
  ground truth): A = static, B = static + adaptive, C = B + ml (anomaly). The forecast
  (`detector='forecast'`) belongs to no arm: it is evaluated separately (lead time before 90 / 95 %,
  ETA error, false forecasts). Matching is the unchanged Stage 7 `match()`; rule 1b (collateral
  FPs) is reported as a secondary column.
* Caveat of filtering instead of three runs: a detector's alerts exist because the other detectors'
  alerts existed in the same live run (incident grouping, quiet windows are disabled: quiet=0), and
  responder was in `detection` mode, so no action changed the system under test.
* `ml_posthoc` is a DESCRIPTIVE check (not tuning): it replays the frozen model on the recorded
  samples to show how close the ML score came to its threshold in every window, to tell "the model
  saw nothing" apart from "the live ML path silently failed".
"""

import csv
import hashlib
import json
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.ml.config import AnomalyConfig, ForecastConfig, MlConfig
from app.analyzer.ml.detect import anomaly_scores
from app.analyzer.ml.features import SIGNAL_METRICS, build_frame
from app.analyzer.ml.model import LoadedModel
from app.analyzer.ml.replay import replay_anomaly
from app.core.config import Settings
from app.experiments import matching as m
from app.experiments.compare import fmt_pair, match_arm, median_ci, pair, rate_ci
from app.experiments.ml_replay import LEAD_IN, evaluate_forecast
from app.experiments.report import RunData, load_run
from app.experiments.stats import bootstrap_median_ci, mcnemar_exact, wilson_interval
from app.experiments.tuning import load_series

PLAN = "holdout"
AFTERMATH = timedelta(seconds=120)  # the ML feature window (rule 1b: tolerance + window = 180 s)
ARMS: dict[str, frozenset[str]] = {
    "A": frozenset({"static"}),
    "B": frozenset({"static", "adaptive"}),
    "C": frozenset({"static", "adaptive", "ml"}),
}
# single-detector views (descriptive; NOT arms)
SOLO: dict[str, frozenset[str]] = {
    "adaptive": frozenset({"adaptive"}),
    "ml": frozenset({"ml"}),
    "forecast": frozenset({"forecast"}),
}
LEVELS = (90.0, 95.0)  # lead time is measured to these disk levels (first sample >= level - 0.5)
SEED = 9


# Which alert rules are "on topic" for a fault kind (the expected detector). Declared AFTER the
# holdout run had been looked at (the first report showed `mem_drift` matching disk scenarios), from
# the metric family each fault perturbs by design; `ml_anomaly` is multivariate and counts everywhere.
ON_TOPIC: dict[str, tuple[str, ...]] = {
    "cpu-mem": ("cpu_", "mem_"),
    "disk-io": ("disk_",),
    "net-burst": ("net_",),
    "mem-sawtooth": ("mem_",),
    "disk-trend": ("disk_",),
}


def on_topic(kind: str, rule_key: str) -> bool:
    return rule_key == "ml_anomaly" or any(rule_key.startswith(p) for p in ON_TOPIC.get(kind, ()))


def arm_alerts(d: RunData, detectors: frozenset[str]) -> list[m.AlertRec]:
    return [a for a in d.alerts if a.detector in detectors]


def _wilson(k: int, n: int) -> tuple[float, float]:
    return wilson_interval(k, n) if n else (float("nan"), float("nan"))


def scenario_order(d: RunData) -> list[str]:
    seen: dict[str, None] = {}
    for i in sorted(d.injections, key=lambda x: x.injected_at):
        seen.setdefault(i.scenario_key, None)
    return list(seen)


def _on_topic_first(r: m.InjectionResult) -> float | None:
    """Seconds from injection to the first matched alert whose rule is on topic (None: none)."""
    hits = [a.started_at for a in r.matched if on_topic(r.injection.kind, a.rule_key)]
    return (min(hits) - r.injection.injected_at).total_seconds() if hits else None


def first_alerts(d: RunData) -> list[dict[str, Any]]:
    """Per fault injection: the earliest alert of ANY detector (incl. forecast) that rule 1 matches,
    and the earliest ON-TOPIC one. Shows which detector fired first (e.g. disk_forecast vs the
    mem_drift that a tmpfs /data fill causes)."""
    rows = []
    for inj in sorted(d.injections, key=lambda i: i.injected_at):
        if inj.negative:
            continue
        hits = sorted(
            (a for a in d.alerts if m.alert_matches(a, inj, d.tolerance)),
            key=lambda a: a.started_at,
        )
        topic = [a for a in hits if on_topic(inj.kind, a.rule_key)]

        def desc(a: m.AlertRec | None, inj: m.Injection = inj) -> tuple[str | None, float | None]:
            if a is None:
                return None, None
            return f"{a.detector}/{a.rule_key}", (a.started_at - inj.injected_at).total_seconds()

        f_any, f_on = desc(hits[0] if hits else None), desc(topic[0] if topic else None)
        rows.append({
            "scenario": inj.scenario_key, "kind": inj.kind, "rep": inj.repetition,
            "node": inj.node, "first_any": f_any[0], "first_any_s": f_any[1],
            "first_on_topic": f_on[0], "first_on_topic_s": f_on[1],
            "all_rules": ",".join(sorted({f"{a.detector}/{a.rule_key}" for a in hits})),
        })  # fmt: skip
    return rows


def recall_rows(d: RunData, outs: dict[str, m.MatchOutcome]) -> list[dict[str, Any]]:
    """Per fault scenario and per view: detected/n, Wilson CI, MTTD median + bootstrap CI."""
    rows: list[dict[str, Any]] = []
    keys = [k for k in scenario_order(d) if not any(
        i.negative for i in d.injections if i.scenario_key == k)]  # fmt: skip
    for key in [*keys, "ALL"]:
        row: dict[str, Any] = {"scenario": key}
        for name, out in outs.items():
            res = [
                r for r in out.results
                if not r.injection.negative and (key == "ALL" or r.injection.scenario_key == key)
            ]  # fmt: skip
            k, n = sum(r.detected for r in res), len(res)
            mttds = [r.mttd for r in res if r.mttd is not None]
            ci = median_ci(mttds, seed=SEED)
            on = [_on_topic_first(r) for r in res]
            k_on = sum(x is not None for x in on)
            mttd_on = [x for x in on if x is not None]
            ci_on = median_ci(mttd_on, seed=SEED)
            row[name] = {
                "k": k, "n": n, "wilson": _wilson(k, n),
                "mttd_median": ci[0] if ci else None,
                "mttd_ci": (ci[1], ci[2]) if ci else None, "mttd_n": len(mttds),
                "k_on": k_on, "wilson_on": _wilson(k_on, n),
                "mttd_on_median": ci_on[0] if ci_on else None,
                "mttd_on_ci": (ci_on[1], ci_on[2]) if ci_on else None,
            }  # fmt: skip
        rows.append(row)
    return rows


def paired_tests(outs: dict[str, m.MatchOutcome], keys: list[str]) -> dict[str, dict[str, Any]]:
    """McNemar exact for A vs B and B vs C: pooled over all fault injections and per scenario."""
    res: dict[str, dict[str, Any]] = {}
    for left, right in (("A", "B"), ("B", "C")):
        p, rows = pair(outs[left], outs[right])
        per = {}
        for k in keys:
            sel = [(a, b) for s, _, a, b in rows if s == k]
            per[k] = {"only_left": sum(a and not b for a, b in sel),
                      "only_right": sum(b and not a for a, b in sel), "n": len(sel)}  # fmt: skip
        res[f"{left}-{right}"] = {
            "both": p.both, "only_left": p.only_a, "only_right": p.only_b, "neither": p.neither,
            "n": p.n, "p": p.p, "text": fmt_pair(p, left, right), "per_scenario": per,
        }  # fmt: skip
    return res


def paired_on_topic(outs: dict[str, m.MatchOutcome]) -> dict[str, dict[str, Any]]:
    """McNemar exact A vs B and B vs C when a detection must come from an ON-TOPIC rule."""
    res: dict[str, dict[str, Any]] = {}
    for left, right in (("A", "B"), ("B", "C")):
        lo = {
            (r.injection.scenario_key, r.injection.repetition): _on_topic_first(r) is not None
            for r in outs[left].results if not r.injection.negative
        }  # fmt: skip
        ro = {
            (r.injection.scenario_key, r.injection.repetition): _on_topic_first(r) is not None
            for r in outs[right].results if not r.injection.negative
        }  # fmt: skip
        keys = sorted(set(lo) & set(ro))
        only_l = sum(lo[k] and not ro[k] for k in keys)
        only_r = sum(ro[k] and not lo[k] for k in keys)
        res[f"{left}-{right}"] = {
            "both": sum(lo[k] and ro[k] for k in keys), "only_left": only_l, "only_right": only_r,
            "neither": sum(not lo[k] and not ro[k] for k in keys), "n": len(keys),
            "p": mcnemar_exact(only_l, only_r),
        }  # fmt: skip
    return res


def context_of(a: m.AlertRec, injections: list[m.Injection]) -> str:
    """Where an unmatched alert sits relative to ALL scenarios (incl. negatives)."""
    for i in sorted(injections, key=lambda x: x.injected_at):
        if i.injected_at <= a.started_at <= i.cleared_at:
            return f"{i.scenario_key}#{i.repetition}@{i.node} ichida"
        lag = (a.started_at - i.cleared_at).total_seconds()
        if 0 < lag <= 600:
            return f"{i.scenario_key}#{i.repetition}@{i.node} dan {lag:.0f}s keyin"
    return "stsenariylar orasida"


def fp_rows(
    d: RunData, outs: dict[str, m.MatchOutcome]
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """FP per hour from the negatives (headline) and over the whole run (secondary), raw and 1b."""
    negs = [i for i in d.injections if i.negative]
    neg_keys = sorted({i.scenario_key for i in negs})
    run_hours = m.hours_between(d.started_at, d.finished_at, [(lo, hi) for lo, hi, _ in d.aborted])
    summary: dict[str, dict[str, Any]] = {}
    detail: dict[Any, dict[str, Any]] = {}
    for arm, out in outs.items():
        diag = m.diagnose_false_positives(
            out, d.injections, tolerance=d.tolerance, aftermath=AFTERMATH
        )
        collateral = {x.alert.id for x in diag if x.cross_node or x.aftermath}
        per: dict[str, dict[str, Any]] = {}
        for scope, wins in [(k, [i for i in negs if i.scenario_key == k]) for k in neg_keys] + [
            ("pooled", negs)
        ]:
            hours = sum((i.cleared_at - i.injected_at).total_seconds() for i in wins) / 3600
            inside = [
                a for a in out.false_positives
                if any(i.injected_at <= a.started_at <= i.cleared_at for i in wins)
            ]  # fmt: skip
            raw = len(inside)
            b1 = sum(1 for a in inside if a.id not in collateral)
            per[scope] = {
                "hours": hours, "fp_raw": raw, "fp_1b": b1,
                "rate_raw": rate_ci(raw, hours) if hours else None,
                "rate_1b": rate_ci(b1, hours) if hours else None,
            }  # fmt: skip
        summary[arm] = {
            "negatives": per,
            "run_hours": run_hours, "run_fp_raw": len(out.false_positives),
            "run_fp_1b": len(out.false_positives) - len(collateral & {a.id for a in out.false_positives}),
            "run_rate_raw": rate_ci(len(out.false_positives), run_hours),
        }  # fmt: skip
        for a in out.false_positives:
            row = detail.setdefault(a.id, {
                "at": a.started_at.isoformat(), "node": a.node, "detector": a.detector,
                "rule": a.rule_key, "label": a.label, "context": context_of(a, d.injections),
                "collateral_1b": a.id in collateral, "arms": [],
            })  # fmt: skip
            row["arms"].append(arm)
    return summary, sorted(detail.values(), key=lambda r: r["at"])


def _first_at(window: list[tuple[datetime, float]], level: float) -> datetime | None:
    return next((t for t, v in window if v >= level - 0.5), None)


async def forecast_eval(engine: AsyncEngine, d: RunData, ml: MlConfig) -> dict[str, Any]:
    assert ml.forecast is not None
    data = await load_series(engine, {ml.forecast.metric}, d.started_at - LEAD_IN, d.finished_at)
    return forecast_core(d, data, ml.forecast)


def forecast_core(
    d: RunData, data: dict[tuple[str, str, str], list[tuple[datetime, float]]], cfg: ForecastConfig
) -> dict[str, Any]:
    """Lead time (to 90 / 95 %), ETA error and false forecasts for the disk-fill scenarios.
    Lead time and ETA error come ONLY from `disk_forecast` alerts (detector 'forecast'); the
    static `disk_warn` lead is reported next to it for comparison, never mixed in."""
    fc = [a for a in arm_alerts(d, SOLO["forecast"]) if a.rule_key == cfg.key]
    static = [a for a in d.alerts if a.detector == "static" and a.rule_key.startswith("disk")]
    evs = {(e.scenario_key, e.repetition): e for e in evaluate_forecast(d, data, fc, cfg)}
    rows: list[dict[str, Any]] = []
    fills = sorted((i for i in d.injections if i.kind == "disk-trend"), key=lambda i: i.injected_at)
    for inj in fills:
        series = data.get((inj.node, cfg.metric, "/data"), [])
        win = [(t, v) for t, v in series if inj.injected_at <= t <= inj.cleared_at]
        cross = {lv: _first_at(win, lv) for lv in LEVELS}
        ev = evs.get((inj.scenario_key, inj.repetition))
        first_fc = ev.alert_at if ev else None
        s_hits = sorted(
            (a for a in static if m.alert_matches(a, inj, d.tolerance)), key=lambda a: a.started_at
        )  # fmt: skip
        s_first = s_hits[0].started_at if s_hits else None

        def lead(t: datetime | None, c: datetime | None) -> float | None:
            return None if t is None or c is None else (c - t).total_seconds()

        rows.append({
            "scenario": inj.scenario_key, "rep": inj.repetition, "node": inj.node,
            "detected": first_fc is not None,
            "alert_at": first_fc.isoformat() if first_fc else None,
            "alert_after_start_s": (first_fc - inj.injected_at).total_seconds() if first_fc else None,
            "t90": cross[90.0].isoformat() if cross[90.0] else None,
            "t95": cross[95.0].isoformat() if cross[95.0] else None,
            "lead_to_90_s": lead(first_fc, cross[90.0]), "lead_to_95_s": lead(first_fc, cross[95.0]),
            # signed on purpose: a forecast that arrives after the disk is already there has a
            # NEGATIVE lead and is counted in `late_95`, never silently dropped or clipped
            "late_95": (lead(first_fc, cross[95.0]) or 0.0) < 0,
            "extrapolated": ev.extrapolated if ev else None,
            "eta_error_at_alert_s": ev.eta_error_at_alert if ev else None,
            "eta_error_25_s": ev.eta_error_at_fraction.get("0.25") if ev else None,
            "eta_error_50_s": ev.eta_error_at_fraction.get("0.5") if ev else None,
            "eta_error_75_s": ev.eta_error_at_fraction.get("0.75") if ev else None,
            "static_first_at": s_first.isoformat() if s_first else None,
            "static_lead_to_95_s": lead(s_first, cross[95.0]),
        })  # fmt: skip
    false_f = [
        a for a in fc
        if not any(a.node == i.node and m.alert_matches(a, i, d.tolerance) for i in fills)
    ]  # fmt: skip
    summary: dict[str, Any] = {}
    for key in sorted({r["scenario"] for r in rows}):
        sel = [r for r in rows if r["scenario"] == key]
        k = sum(r["detected"] for r in sel)

        def med(field: str, sel: list[dict[str, Any]] = sel) -> dict[str, Any] | None:
            vals = [r[field] for r in sel if r[field] is not None]
            if not vals:
                return None
            lo_, hi_ = bootstrap_median_ci(vals, seed=SEED)
            return {"median": statistics.median(vals), "ci": (lo_, hi_), "n": len(vals)}

        summary[key] = {
            "k": k, "n": len(sel), "wilson": _wilson(k, len(sel)),
            "lead_to_90": med("lead_to_90_s"), "lead_to_95": med("lead_to_95_s"),
            "eta_error_at_alert": med("eta_error_at_alert_s"), "eta_error_25": med("eta_error_25_s"),
            "eta_error_50": med("eta_error_50_s"), "eta_error_75": med("eta_error_75_s"),
            "static_lead_to_95": med("static_lead_to_95_s"),
            "alert_after_start": med("alert_after_start_s"),
            "late_95": sum(1 for r in sel if r["late_95"]),
        }  # fmt: skip
    return {
        "rows": rows,
        "summary": summary,
        "limit_percent": cfg.limit_percent,
        "horizon_seconds": cfg.horizon_seconds,
        "false_forecasts": [
            {
                "at": a.started_at.isoformat(),
                "node": a.node,
                "label": a.label,
                "context": context_of(a, d.injections),
            }
            for a in false_f
        ],  # fmt: skip
        "forecast_alerts": len(fc),
    }


async def ml_posthoc(
    engine: AsyncEngine, d: RunData, ml: MlConfig, model: LoadedModel, settings: Settings
) -> dict[str, Any]:
    assert ml.anomaly is not None
    data = await load_series(engine, set(SIGNAL_METRICS), d.started_at - LEAD_IN, d.finished_at)
    return posthoc_core(
        d, data, ml.anomaly, model, settings.sample_gap_seconds, settings.window_tolerance_seconds
    )


def posthoc_core(
    d: RunData,
    data: dict[tuple[str, str, str], list[tuple[datetime, float]]],
    cfg: AnomalyConfig,
    model: LoadedModel,
    gap: float,
    tolerance: float,
) -> dict[str, Any]:
    """Frozen model replayed on the recorded samples: per injection, how high the score got and how
    long it stayed above the threshold (an alert needs `for_seconds` of that)."""
    replayed = replay_anomaly(cfg, model, data, max_gap=gap, tolerance=tolerance)
    per_host: dict[str, dict[tuple[str, str], list[tuple[datetime, float]]]] = defaultdict(dict)
    for (host, metric, label), samples in data.items():
        per_host[host][(metric, label)] = list(samples)
    scores: dict[str, list[tuple[datetime, float]]] = {}
    thr: dict[str, float] = {}
    for host, hs in per_host.items():
        nm, frame = model.nodes.get(host), build_frame(hs)
        if nm is None or frame is None:
            continue
        thr[host] = model.threshold(host, cfg.threshold_override, cfg.threshold_quantile)
        scores[host] = anomaly_scores(frame, nm, cfg, gap, spec=model.manifest.feature_spec)[0]
    rows: list[dict[str, Any]] = []
    for inj in sorted(d.injections, key=lambda i: i.injected_at):
        ser = [(t, s) for t, s in scores.get(inj.node, [])
               if inj.injected_at <= t <= inj.cleared_at + d.tolerance]  # fmt: skip
        if not ser:
            continue
        t_node = thr[inj.node]
        longest, run_start = 0.0, None
        for t, s in ser:
            if s > t_node:
                run_start = run_start or t
                longest = max(longest, (t - run_start).total_seconds())
            else:
                run_start = None
        mx = max(s for _, s in ser)
        rows.append({
            "scenario": inj.scenario_key, "rep": inj.repetition, "node": inj.node,
            "negative": inj.negative, "max_score": mx, "threshold": t_node,
            "max_over_threshold": mx / t_node, "samples": len(ser),
            "samples_above": sum(s > t_node for _, s in ser), "longest_run_s": longest,
            "needed_s": cfg.for_seconds,
        })  # fmt: skip
    return {
        "model": model.manifest.version,
        "replayed_alerts": len(replayed),
        "thresholds": thr,
        "rows": rows,
    }


def plan_sha(d: RunData, repo_root: Path) -> dict[str, Any]:
    f = repo_root / "experiments" / "plans" / "holdout.yml"
    on_disk = hashlib.sha256(f.read_bytes()).hexdigest()
    return {"run": d.config.get("plan_sha256"), "file": on_disk,
            "equal": d.config.get("plan_sha256") == on_disk}  # fmt: skip


def check_run(d: RunData) -> None:
    """Only a finished, uninterrupted holdout/detection run may be reported."""
    if d.name != PLAN or d.status != "completed" or d.mode != "detection":
        raise ValueError(
            f"run {d.run_id} is {d.name}/{d.mode}/{d.status}; need completed holdout/detection"
        )
    if d.pending or d.aborted:
        raise ValueError("the run has pending/aborted injections or gaps: resume it first")


async def mem_effect(engine: AsyncEngine, d: RunData) -> list[dict[str, Any]]:
    """mem.percent at the first and last sample of every fault window: backs the tmpfs side-effect
    claim (a /data fill is memory too) and shows which faults do NOT move memory."""
    rows: list[dict[str, Any]] = []
    async with engine.connect() as conn:
        for inj in sorted(d.injections, key=lambda i: i.injected_at):
            if inj.negative:
                continue
            r = (
                await conn.execute(
                    text(
                        "SELECT (array_agg(x.value ORDER BY x.ts))[1] AS first, "
                        "(array_agg(x.value ORDER BY x.ts DESC))[1] AS last FROM metric_samples x "
                        "JOIN servers s ON s.id = x.server_id WHERE s.hostname = :h "
                        "AND x.metric = 'mem.percent' AND x.ts BETWEEN :a AND :b"
                    ),
                    {"h": inj.node, "a": inj.injected_at, "b": inj.cleared_at},
                )
            ).first()
            if r is None or r.first is None:
                continue
            rows.append({
                "scenario": inj.scenario_key, "kind": inj.kind, "rep": inj.repetition,
                "node": inj.node, "mem_first": r.first, "mem_last": r.last,
                "mem_delta": r.last - r.first,
            })  # fmt: skip
    return rows


async def holdout_report(
    engine: AsyncEngine,
    run_id: UUID,
    ml: MlConfig,
    model: LoadedModel,
    settings: Settings,
    out_dir: Path,
    repo_root: Path,
) -> dict[str, Any]:
    d = await load_run(engine, run_id)
    check_run(d)
    outs = {name: match_arm(d, arm_alerts(d, dets)) for name, dets in ARMS.items()}
    solo = {name: match_arm(d, arm_alerts(d, dets)) for name, dets in SOLO.items()}
    keys = [k for k in scenario_order(d) if not any(
        i.negative for i in d.injections if i.scenario_key == k)]  # fmt: skip
    fp_summary, fp_detail = fp_rows(d, outs)
    res: dict[str, Any] = {
        "run_id": str(run_id), "started_at": d.started_at.isoformat(),
        "finished_at": d.finished_at.isoformat(), "plan_sha": plan_sha(d, repo_root),
        "injections": len(d.injections),
        "alerts_by_detector": dict(Counter(a.detector for a in d.alerts)),
        "alerts_by_rule": {f"{a}/{b}": n for (a, b), n in Counter((x.detector, x.rule_key) for x in d.alerts).items()},
        "recall": recall_rows(d, {**outs, **{f"solo:{k}": v for k, v in solo.items()}}),
        "first_alerts": first_alerts(d),
        "mem_effect": await mem_effect(engine, d),
        "mcnemar_on_topic": paired_on_topic(outs),
        "mcnemar": paired_tests(outs, keys),
        "fp": fp_summary, "fp_detail": fp_detail,
        "forecast": await forecast_eval(engine, d, ml),
        "ml_posthoc": await ml_posthoc(engine, d, ml, model, settings),
    }  # fmt: skip
    res["injection_rows"] = injection_rows(d, outs, solo)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, default=str, indent=2) + "\n")
    _csv(out_dir / "injections.csv", res["injection_rows"])
    _csv(out_dir / "first-alerts.csv", res["first_alerts"])
    _csv(out_dir / "mem-effect.csv", res["mem_effect"])
    _csv(out_dir / "forecast.csv", res["forecast"]["rows"])
    _csv(out_dir / "false-positives.csv", [{**r, "arms": "".join(r["arms"])} for r in fp_detail])
    _csv(out_dir / "ml-posthoc.csv", res["ml_posthoc"]["rows"])
    (out_dir / "summary.md").write_text(render_markdown(res))
    return res


def injection_rows(
    d: RunData, outs: dict[str, m.MatchOutcome], solo: dict[str, m.MatchOutcome]
) -> list[dict[str, Any]]:
    by: dict[str, dict[tuple[str, int], m.InjectionResult]] = {
        n: {(r.injection.scenario_key, r.injection.repetition): r for r in o.results}
        for n, o in {**outs, **solo}.items()
    }  # fmt: skip
    rows = []
    for inj in sorted(d.injections, key=lambda i: i.injected_at):
        if inj.negative:
            continue
        key = (inj.scenario_key, inj.repetition)
        row: dict[str, Any] = {
            "scenario": inj.scenario_key, "rep": inj.repetition, "node": inj.node,
            "injected_at": inj.injected_at.isoformat(),
        }  # fmt: skip
        for n, rr in by.items():
            r = rr[key]
            row[f"{n}_detected"] = int(r.detected)
            row[f"{n}_mttd_s"] = "" if r.mttd is None else f"{r.mttd:.0f}"
            row[f"{n}_rules"] = ",".join(sorted({a.rule_key for a in r.matched}))
        rows.append(row)
    return rows


def _csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


# ------------------------------------------------------------------------------ markdown


def _f(x: float | None, nd: int = 0) -> str:
    return "—" if x is None else f"{x:.{nd}f}"


def _cell(c: dict[str, Any]) -> str:
    lo, hi = c["wilson"]
    return f"{c['k']}/{c['n']} [{lo * 100:.0f}–{hi * 100:.0f}%]"


def _mttd(c: dict[str, Any]) -> str:
    if c["mttd_median"] is None:
        return "—"
    lo, hi = c["mttd_ci"]
    return f"{c['mttd_median']:.0f} s [{lo:.0f}–{hi:.0f}] (n={c['mttd_n']})"


def _rate(t: tuple[float, float, float] | None) -> str:
    return "—" if t is None else f"{t[0]:.2f} [{t[1]:.2f}–{t[2]:.2f}]"


def _med(c: dict[str, Any] | None, unit: str = "s") -> str:
    if c is None:
        return "—"
    med, lo, hi = (round(v) for v in (c["median"], c["ci"][0], c["ci"][1]))  # round(): no "-0"
    return f"{med} {unit} [{lo}…{hi}] (n={c['n']})"


def render_markdown(r: dict[str, Any]) -> str:
    o: list[str] = []
    w = o.append
    w(f"# Holdout (jonli, bitta run `{r['run_id'][:8]}`) — natijalar\n")
    w(
        f"Run: {r['started_at']} → {r['finished_at']}; injeksiyalar: {r['injections']}; "
        f"plan sha256 mos: **{r['plan_sha']['equal']}**."
    )
    w(
        f"Alertlar detektor bo'yicha: {r['alerts_by_detector']}; qoida bo'yicha: {r['alerts_by_rule']}.\n"
    )
    w(
        "Qo'llar bitta run alertlarini `detector` bo'yicha filtrlash bilan olingan (A=static, B=+adaptive, "
        "C=+ml anomaliya); prognoz alohida. Moslashtirish: o'zgarmagan Stage 7 `match()`.\n"
    )
    w("## 1. Recall (Wilson 95 %) va MTTD (mediana, bootstrap 95 % CI)\n")
    w(
        "| stsenariy | A static | B +adaptive | C +ML | MTTD A | MTTD B | MTTD C | ML yolg'iz | prognoz yolg'iz |"
    )
    w("|---|---|---|---|---|---|---|---|---|")
    for row in r["recall"]:
        w(f"| {row['scenario']} | {_cell(row['A'])} | {_cell(row['B'])} | {_cell(row['C'])} | "
          f"{_mttd(row['A'])} | {_mttd(row['B'])} | {_mttd(row['C'])} | {_cell(row['solo:ml'])} | {_cell(row['solo:forecast'])} |")  # fmt: skip
    w(
        "\nn=5 (har stsenariy) — Wilson intervallari keng; MTTD CI faqat aniqlangan takrorlar bo'yicha.\n"
    )
    w(
        "### 1a. Atribusiya: qoida 1 (shu node'dagi ISTALGAN alert) va kutilgan detektor (on-topic qoida)\n"
    )
    w(
        "On-topic = nosozlik buzadigan metrika oilasining qoidasi (`cpu-mem`: cpu_*/mem_*; `disk-io`, `disk-trend`: disk_*; "
        "`net-burst`: net_*; `mem-sawtooth`: mem_*; `ml_anomaly` ko'p o'zgaruvchan, hamma joyda). "
        "**Bu xaritalash holdout natijalari ko'rilgandan KEYIN yozilgan** (birinchi hisobotda disk stsenariylarda `mem_drift` ko'rindi); "
        "u faqat atribusiyani ochiq ko'rsatish uchun, asosiy raqamlar (1-jadval) o'zgarmagan qoida 1 bo'yicha.\n"
    )
    w(
        "| stsenariy | A: qoida 1 → on-topic | B: qoida 1 → on-topic | C: qoida 1 → on-topic | on-topic MTTD B | prognoz (disk_forecast) |"
    )
    w("|---|---|---|---|---|---|")
    for row in r["recall"]:

        def pr(c: dict[str, Any]) -> str:
            return f"{c['k']}/{c['n']} → **{c['k_on']}/{c['n']}**"

        mo = row["B"]
        mo_s = (
            "—"
            if mo["mttd_on_median"] is None
            else f"{mo['mttd_on_median']:.0f} s [{mo['mttd_on_ci'][0]:.0f}–{mo['mttd_on_ci'][1]:.0f}]"
        )
        w(f"| {row['scenario']} | {pr(row['A'])} | {pr(row['B'])} | {pr(row['C'])} | {mo_s} | {row['solo:forecast']['k_on']}/{row['solo:forecast']['n']} |")  # fmt: skip
    w(
        "\nDisk to'ldirish stsenariylarida **birinchi** alert (har qanday detektor) va birinchi on-topic alert:\n"
    )
    w(
        "| stsenariy | rep | birinchi alert (detektor/qoida, s) | birinchi on-topic (detektor/qoida, s) | barcha mos qoidalar |"
    )
    w("|---|---|---|---|---|")
    for x in r["first_alerts"]:
        if x["kind"] != "disk-trend":
            continue
        fa = "—" if x["first_any"] is None else f"{x['first_any']} ({x['first_any_s']:.0f})"
        fo = (
            "—"
            if x["first_on_topic"] is None
            else f"{x['first_on_topic']} ({x['first_on_topic_s']:.0f})"
        )
        w(f"| {x['scenario']} | {x['rep']} | {fa} | {fo} | {x['all_rules']} |")  # fmt: skip
    cnt: dict[str, Counter[str]] = defaultdict(Counter)
    for x in r["first_alerts"]:
        if x["kind"] == "disk-trend":
            cnt[x["scenario"]][x["first_any"] or "—"] += 1
    me: dict[str, list[float]] = defaultdict(list)
    for x in r["mem_effect"]:
        me[x["scenario"]].append(x["mem_delta"])
    w(
        "\n`mem.percent` o'zgarishi nosozlik oynasida (oxirgi − birinchi namuna, punkt; tmpfs yon ta'siri dalili):\n"
    )
    w("| stsenariy | takrorlar bo'yicha o'zgarish |")
    w("|---|---|")
    for k, v in me.items():
        w(f"| {k} | {', '.join(f'{x:+.1f}' for x in v)} |")
    w(
        "\nBirinchi alert qoidasi bo'yicha: "
        + "; ".join(f"{k}: {dict(v)}" for k, v in cnt.items())
        + ".\n"
    )
    w("## 2. McNemar exact (juftlangan injeksiyalar)\n")
    for k, t in r["mcnemar"].items():
        w(f"* **{k}** (jami {t['n']} injeksiya): {t['text']}")
        per = ", ".join(
            f"{s}: {v['only_left']}/{v['only_right']}" for s, v in t["per_scenario"].items()
        )
        w(f"  Stsenariy bo'yicha (faqat chap/faqat o'ng): {per}.")
    for k, t in r["mcnemar_on_topic"].items():
        w(f"* **{k}, faqat on-topic aniqlash** (n={t['n']}): ikkalasi {t['both']}, faqat chap {t['only_left']}, faqat o'ng {t['only_right']}, hech biri {t['neither']}; McNemar exact p={t['p']:.2g}.")  # fmt: skip
    w("\n## 3. Soxta musbatlar (FP) — negativlar: normal va benign level-shift\n")
    w(
        "FP/soat = oynalar ichidagi mos kelmagan alertlar / negativ soatlar; aniq Poisson 95 % CI. "
        "`raw` = `match()`, `1b` = collateral (cross-node / 180 s aftermath) chiqarilgan.\n"
    )
    negs = sorted(k for k in next(iter(r["fp"].values()))["negatives"] if k != "pooled")
    w("| qo' | " + " | ".join(f"{k} raw (1b)" for k in negs) + " | jami neg raw FP/soat [CI] | jami neg 1b FP/soat [CI] | butun run raw FP (1b) | butun run raw FP/soat |")  # fmt: skip
    w("|---|" + "---|" * (len(negs) + 4))
    for arm, s_ in r["fp"].items():
        n, p = s_["negatives"], s_["negatives"]["pooled"]
        cols = " | ".join(f"{n[k]['fp_raw']} ({n[k]['fp_1b']})" for k in negs)
        w(f"| {arm} | {cols} | "
          f"{p['fp_raw']} / {p['hours']:.2f} h = {_rate(p['rate_raw'])} | {_rate(p['rate_1b'])} | "
          f"{s_['run_fp_raw']} ({s_['run_fp_1b']}) | {_rate(s_['run_rate_raw'])} |")  # fmt: skip
    w("\n### FP ro'yxati (barcha qo'llar birlashmasi)\n")
    w("| vaqt (UTC) | node | detektor/qoida | joyi | 1b collateral | qo'llar |")
    w("|---|---|---|---|---|---|")
    for x in r["fp_detail"]:
        w(f"| {x['at'][:19]} | {x['node']} | {x['detector']}/{x['rule']} | {x['context']} | {x['collateral_1b']} | {''.join(x['arms'])} |")  # fmt: skip
    f = r["forecast"]
    w(
        f"\n## 4. Disk prognozi (limit {f['limit_percent']:.0f} %, ufq {f['horizon_seconds']} s) — alohida baholanadi\n"
    )
    w(
        "| stsenariy | aniqlandi | lead → 90 % | lead → 95 % | static lead → 95 % | ETA xatosi alertda | 25 % | 50 % | 75 % |"
    )
    w("|---|---|---|---|---|---|---|---|---|")
    for key, s in f["summary"].items():
        w(f"| {key} | {s['k']}/{s['n']} [{s['wilson'][0]*100:.0f}–{s['wilson'][1]*100:.0f}%] | {_med(s['lead_to_90'])} | "
          f"{_med(s['lead_to_95'])} | {_med(s['static_lead_to_95'])} | {_med(s['eta_error_at_alert'])} | "
          f"{_med(s['eta_error_25'])} | {_med(s['eta_error_50'])} | {_med(s['eta_error_75'])} |")  # fmt: skip
    w(
        f"\nPrognoz alertlari jami: {f['forecast_alerts']}; **soxta prognozlar** (hech bir disk-trend oynasiga tushmagan): {len(f['false_forecasts'])}; "
        f"95 % ga yetgandan KEYIN kelgan (manfiy lead): {sum(v['late_95'] for v in f['summary'].values())}."
    )
    for x in f["false_forecasts"]:
        w(f"  * {x['at'][:19]} {x['node']} {x['label']} — {x['context']}")
    w(
        "\nLead = (90/95 % ga yetgan vaqt) − (alert vaqti); ETA xatosi = (prognoz qilingan to'lish vaqti) − (haqiqiy), ishorali (+ = kech).\n"
    )
    h = r["ml_posthoc"]
    w("## 5. ML anomaliya: post-hoc tavsif (sozlash EMAS)\n")
    w(
        f"Model `{h['model']}`; xuddi shu yozilgan namunalar muzlatilgan model bilan qayta o'ynatildi: "
        f"**{h['replayed_alerts']}** alert (jonli: {r['alerts_by_detector'].get('ml', 0)}). Chegaralar: { ({k: round(v, 3) for k, v in h['thresholds'].items()}) }.\n"
    )
    w(
        "| stsenariy | rep | max skor / chegara | chegaradan yuqori namuna | eng uzun ketma-ket (s) / kerak (s) |"
    )
    w("|---|---|---|---|---|")
    agg: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in h["rows"]:
        agg[x["scenario"]].append(x)
    for key, xs in agg.items():
        best = max(xs, key=lambda x: x["max_over_threshold"])
        w(f"| {key} | eng yaxshisi #{best['rep']} | {best['max_over_threshold']:.2f} | "
          f"{sum(x['samples_above'] for x in xs)}/{sum(x['samples'] for x in xs)} | "
          f"{max(x['longest_run_s'] for x in xs):.0f} / {best['needed_s']} |")  # fmt: skip
    return "\n".join(o) + "\n"
