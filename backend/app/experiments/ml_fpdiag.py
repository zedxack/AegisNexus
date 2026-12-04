"""Diagnosis of the ML anomaly false positives of ONE tuning-ml run (Stage 9, phase 2b).

For a list of anomaly configurations: replays the run, takes the alerts that the unchanged Stage 7
`match()` calls false positives and, per alert, reports node, the scenario it falls in or follows,
the signed time to the nearest injection edge and to the nearest benign profile change, and the
top counterfactual feature contributions (`model.explain`). Every FP gets one cause label:

  profile-shift   the alert starts inside a benign profile-change window (profile start -> end +
                  tolerance + feature window): the load level moved, nothing is broken.
  post-fault      the alert starts after a fault ended on the SAME node, within tolerance +
                  feature window (the window still contains the fault / the recovery).
  load-restart    the alert starts in a gap between scenarios of its own node (no injection active
                  there). The runner leaves the node idle while it waits for isolation / closed
                  incidents, then the load generator ramps up again: a second kind of benign load
                  change (checked on raw data for one case: cpu 1 % -> 51 %, tx 0.4 -> 1200 kB/s).
  cross-node      the alert starts inside a negative scenario of its node while a fault runs on
                  ANOTHER node.
  other           none of the above.

Read-only; same safety checks as ml-tune (only a completed tuning-ml run, window must be free).
"""

import json
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.ml.config import load_config
from app.analyzer.ml.features import (
    SIGNAL_METRICS,
    build_frame,
    feature_names,
    window_features,
)
from app.analyzer.ml.model import explain, load_model
from app.analyzer.ml.replay import replay_anomaly
from app.core.config import Settings
from app.experiments import matching as m
from app.experiments.ml_replay import LEAD_IN, assert_window_free, to_recs
from app.experiments.ml_tuning import TUNING_PLAN, AParams, other_alerts, with_anomaly
from app.experiments.report import RunData, load_run
from app.experiments.tuning import load_series

RAMP_BACK = timedelta(seconds=120)  # the load generator needs time to ramp back after a shift
PLAN_FILE = Path(__file__).resolve().parents[3] / "experiments" / "plans" / "tuning-ml.yml"


@dataclass
class FpRow:
    cfg: tuple[float, int, int]
    node: str
    at: datetime
    scenario: str  # scenario the alert falls in / follows
    rel_inj_s: float  # signed seconds to the nearest injection edge on this node (+ = after)
    rel_inj_what: str
    rel_shift_s: float | None  # signed seconds to the nearest benign profile change on this node
    cause: str
    top: list[str]


def shift_scenarios(plan_file: Path = PLAN_FILE) -> set[str]:
    """Scenario keys that change the load profile away from the plan's default."""
    plan = yaml.safe_load(plan_file.read_text())
    base = plan.get("profile")
    return {s["key"] for s in plan["scenarios"] if s.get("profile") not in (None, base)}


def classify(
    at: datetime, node: str, d: RunData, shifts: set[str], aftermath: timedelta
) -> tuple[str, str, float, str, float | None]:
    """(cause, scenario, rel_inj_s, rel_inj_what, rel_shift_s) for an alert starting at `at`."""
    tol = d.tolerance
    mine = [i for i in d.injections if i.node == node and i.injected_at and i.cleared_at]
    edges = [(i.injected_at, f"start {i.scenario_key}") for i in mine]
    edges += [(i.cleared_at, f"end {i.scenario_key}") for i in mine]
    rel, what = min(
        (((t - at).total_seconds() * -1, w) for t, w in edges), key=lambda x: abs(x[0]),
        default=(float("nan"), "-"),
    )  # fmt: skip
    sh = [i for i in mine if i.scenario_key in shifts]
    sh_edges = [t for i in sh for t in (i.injected_at, i.cleared_at)]
    rel_shift = min(((at - t).total_seconds() for t in sh_edges), key=abs) if sh_edges else None
    inside = next((i for i in mine if i.injected_at <= at <= i.cleared_at + tol), None)
    scenario = inside.scenario_key if inside else "-"
    for i in sh:  # profile shift window: from the change until the load has settled back
        if i.injected_at <= at <= i.cleared_at + tol + aftermath + RAMP_BACK:
            return "profile-shift", i.scenario_key, rel, what, rel_shift
    faults = [i for i in mine if not i.negative]
    for i in faults:
        if i.cleared_at < at <= i.cleared_at + tol + aftermath:
            return "post-fault", i.scenario_key, rel, what, rel_shift
    if inside is None:  # between scenarios: attribute to the scenario that ended last on the node
        prev = [i for i in mine if i.cleared_at < at]
        scenario = "after " + max(prev, key=lambda i: i.cleared_at).scenario_key if prev else "-"
        return "load-restart", scenario, rel, what, rel_shift
    for i in d.injections:
        if (
            i.node != node
            and not i.negative
            and i.injected_at <= at <= i.cleared_at + tol + aftermath
        ):
            return "cross-node", i.scenario_key + "@" + i.node, rel, what, rel_shift
    return "other", scenario, rel, what, rel_shift


async def diagnose(
    engine: AsyncEngine, run_id: uuid.UUID, cfg_path: Path, model_dir: Path,
    version: str | None, settings: Settings, configs: list[AParams], out: Path | None,
) -> list[FpRow]:  # fmt: skip
    cfg = load_config(cfg_path)
    if cfg.anomaly is None:
        raise ValueError("the ML config needs an `anomaly` section")
    model = load_model(model_dir, version)
    d = await load_run(engine, run_id)
    if d.name != TUNING_PLAN or d.status != "completed":
        raise ValueError(f"run {run_id} is {d.name}/{d.status}; need a completed {TUNING_PLAN} run")
    lo, hi = d.started_at - LEAD_IN, d.finished_at
    await assert_window_free(engine, run_id, lo, hi)
    data = await load_series(engine, set(SIGNAL_METRICS), lo, hi)
    others = other_alerts(d)
    shifts = shift_scenarios()
    aftermath = timedelta(seconds=cfg.anomaly.window_seconds)
    spec = model.manifest.feature_spec
    per_host: dict[str, dict[Any, Any]] = {}
    for (host, metric, label), samples in data.items():
        per_host.setdefault(host, {})[(metric, label)] = list(samples)
    frames = {h: build_frame(s) for h, s in per_host.items()}
    rows: list[FpRow] = []
    for p in configs:
        c = with_anomaly(cfg.anomaly, p)
        alerts = replay_anomaly(
            c, model, data, max_gap=settings.sample_gap_seconds,
            tolerance=settings.window_tolerance_seconds, others=others,
        )  # fmt: skip
        outc = m.match(
            d.injections, to_recs(alerts), [], tolerance=d.tolerance, run_start=d.started_at,
            run_end=d.finished_at, aborted_windows=d.aborted,
        )  # fmt: skip
        for a in sorted(outc.false_positives, key=lambda x: (x.node, x.started_at)):
            cause, scen, rel, what, rel_shift = classify(a.started_at, a.node, d, shifts, aftermath)
            top: list[str] = []
            fr, nm = frames.get(a.node), model.nodes.get(a.node)
            if fr is not None and nm is not None and a.started_at in fr.ts:
                e = fr.ts.index(a.started_at)
                idx, x = window_features(
                    fr, c.window_seconds, c.min_rows, settings.sample_gap_seconds, [e], spec
                )
                if idx:
                    top = [
                        f"{k.feature} z={k.z:+.1f}"
                        for k in explain(nm, x[0], c.explain_top, feature_names(spec))
                    ]
            rows.append(
                FpRow(p.tup(), a.node, a.started_at, scen, rel, what, rel_shift, cause, top)
            )
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / "fp-diagnosis.json").write_text(
            json.dumps([r.__dict__ for r in rows], default=str, indent=1)
        )
        (out / "fp-diagnosis.md").write_text(render_md(rows, configs))
    return rows


def render_md(rows: list[FpRow], configs: list[AParams]) -> str:
    lines = ["# ML anomaly FP diagnosis (tuning-ml run)", ""]
    for p in configs:
        mine = [r for r in rows if r.cfg == p.tup()]
        cnt = Counter(r.cause for r in mine)
        lines += [
            f"## q={p.q} for={p.for_seconds}s quiet={p.quiet}: {len(mine)} FP "
            + ", ".join(f"{k}={v}" for k, v in sorted(cnt.items())),
            "",
            "| node | UTC time | scenario | nearest injection edge (s) | to profile change (s) "
            "| cause | top features |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in mine:
            sh = "-" if r.rel_shift_s is None else f"{r.rel_shift_s:+.0f}"
            lines.append(
                f"| {r.node} | {r.at:%H:%M:%S} | {r.scenario} "
                f"| {r.rel_inj_s:+.0f} ({r.rel_inj_what}) "
                f"| {sh} | {r.cause} | {'; '.join(r.top)} |"
            )
        lines.append("")
    return "\n".join(lines)
