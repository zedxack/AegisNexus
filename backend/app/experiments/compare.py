# ruff: noqa: E501
"""Stage 8 phase 2b: arm A (static only, Stage 7 run) vs arm B (static + adaptive, live), the
negative soak, and the labelled-as-REPLAY secondary analyses (ADR 0008 section 7).

Everything is computed from the database; nothing is cached. Replay results are produced by the
same detector code as the live analyzer (app.analyzer.adaptive.replay) but are NOT live
measurements: alert times are sample times, series start from a cold state a fixed lead before
the run, and arm A ran with the old (monotonic-phase) loadgen.
"""

import csv
import json
import math
import statistics
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.adaptive.config import AdaptiveConfig, load_config
from app.analyzer.adaptive.replay import replay_config
from app.core.config import Settings
from app.experiments import matching as m
from app.experiments.report import RunData, load_run
from app.experiments.stats import (
    bootstrap_median_ci,
    mcnemar_exact,
    poisson_exact_ci,
    wilson_interval,
)
from app.experiments.tuning import load_series, to_recs

REPLAY_LEAD = timedelta(minutes=70)  # cold-start lead before the run (warm-up is 1 h)


def match_arm(d: RunData, alerts: list[m.AlertRec]) -> m.MatchOutcome:
    return m.match(
        d.injections, alerts, d.actions, tolerance=d.tolerance, run_start=d.started_at,
        run_end=d.finished_at, aborted_windows=d.aborted,
    )  # fmt: skip


def by_detector(alerts: list[m.AlertRec], detector: str) -> list[m.AlertRec]:
    return [a for a in alerts if a.detector == detector]


def rate_ci(events: int, hours: float) -> tuple[float, float, float]:
    """(rate, low, high) per hour with the exact Poisson 95 % interval."""
    lo, hi = poisson_exact_ci(events)
    return events / hours, lo / hours, hi / hours


@dataclass
class ArmSummary:
    label: str
    faults: tuple[int, int]
    subtle: tuple[int, int]
    obvious: tuple[int, int]
    subtle_by_kind: dict[str, tuple[int, int]]
    alerts: int
    fp: int
    fp_neg: int
    neg_hours: float
    run_hours: float

    @property
    def fp_per_hour(self) -> float:
        return self.fp / self.run_hours if self.run_hours else math.nan


def summarize_arm(label: str, d: RunData, out: m.MatchOutcome) -> ArmSummary:
    faults = [r for r in out.results if not r.injection.negative]
    sub = [r for r in faults if r.injection.subtle]
    obv = [r for r in faults if not r.injection.subtle]
    kinds: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in sub:
        kinds[r.injection.kind][0] += int(r.detected)
        kinds[r.injection.kind][1] += 1
    negs = [r.injection for r in out.results if r.injection.negative]
    fp_neg = sum(
        1
        for a in out.false_positives
        if any(n.injected_at <= a.started_at <= n.cleared_at for n in negs)
    )
    return ArmSummary(
        label,
        (sum(r.detected for r in faults), len(faults)),
        (sum(r.detected for r in sub), len(sub)),
        (sum(r.detected for r in obv), len(obv)),
        {k: (v[0], v[1]) for k, v in sorted(kinds.items())},
        len(out.true_positive_alerts) + len(out.false_positives),
        len(out.false_positives),
        fp_neg,
        sum((n.cleared_at - n.injected_at).total_seconds() for n in negs) / 3600,
        m.hours_between(d.started_at, d.finished_at, [(lo, hi) for lo, hi, _ in d.aborted]),
    )


@dataclass
class Paired:
    both: int
    only_a: int
    only_b: int
    neither: int

    @property
    def n(self) -> int:
        return self.both + self.only_a + self.only_b + self.neither

    @property
    def p(self) -> float:
        return mcnemar_exact(self.only_a, self.only_b)


def pair(
    out_a: m.MatchOutcome, out_b: m.MatchOutcome, subtle: bool | None = None
) -> tuple[Paired, list[tuple[str, int, bool, bool]]]:
    """Pair fault injections by (scenario, repetition); only pairs done in BOTH arms count."""
    ra = {(r.injection.scenario_key, r.injection.repetition): r for r in out_a.results
          if not r.injection.negative}  # fmt: skip
    rb = {(r.injection.scenario_key, r.injection.repetition): r for r in out_b.results
          if not r.injection.negative}  # fmt: skip
    rows = []
    for key in sorted(set(ra) & set(rb)):
        if subtle is not None and ra[key].injection.subtle != subtle:
            continue
        rows.append((key[0], key[1], ra[key].detected, rb[key].detected))
    p = Paired(
        sum(a and b for _, _, a, b in rows),
        sum(a and not b for _, _, a, b in rows),
        sum(b and not a for _, _, a, b in rows),
        sum(not a and not b for _, _, a, b in rows),
    )
    return p, rows


def mttd_values(out: m.MatchOutcome, key: str) -> list[float]:
    return [r.mttd for r in out.results if r.injection.scenario_key == key and r.mttd is not None]


def median_ci(values: list[float], seed: int = 8) -> tuple[float, float, float] | None:
    if not values:
        return None
    lo, hi = bootstrap_median_ci(values, seed=seed)
    return statistics.median(values), lo, hi


def replay_recs(
    cfg: AdaptiveConfig, data: Any, settings: Settings, disabled: frozenset[str] = frozenset(),
    only: frozenset[str] | None = None,
) -> list[m.AlertRec]:  # fmt: skip
    dets = [
        d.model_copy(update={"enabled": d.enabled and d.key not in disabled
                             and (only is None or d.key in only)})
        for d in cfg.detectors
    ]  # fmt: skip
    sub = cfg.model_copy(update={"detectors": dets})
    return to_recs(
        replay_config(
            sub, data, max_gap=settings.sample_gap_seconds,
            tolerance=settings.window_tolerance_seconds,
        )
    )  # fmt: skip


def fmt_pair(p: Paired, left: str = "A", right: str = "B") -> str:
    note = (
        " Diskordant juftlar < 6: test ma'lumotsiz (n kichik)." if p.only_a + p.only_b < 6 else ""
    )
    return (
        f"ikkalasi {p.both}, faqat {left} {p.only_a}, faqat {right} {p.only_b}, "
        f"hech biri {p.neither} (n={p.n}); McNemar exact p={p.p:.2g}.{note}"
    )


async def compare(
    engine: AsyncEngine, a_id: uuid.UUID, b_id: uuid.UUID, soak_id: uuid.UUID,
    adaptive_cfg: Path, settings: Settings, out_dir: Path, lead: timedelta = REPLAY_LEAD,
) -> dict[str, Any]:  # fmt: skip
    out_dir.mkdir(parents=True, exist_ok=True)
    da = await load_run(engine, a_id)
    db = await load_run(engine, b_id)
    ds = await load_run(engine, soak_id)
    cfg = load_config(adaptive_cfg)
    res: dict[str, Any] = {"runs": {"A": str(a_id), "B": str(b_id), "soak": str(soak_id)}}

    # ---- live arms ---------------------------------------------------------------------
    oa, ob = match_arm(da, da.alerts), match_arm(db, db.alerts)
    sa, sb = (
        summarize_arm("A: static (Stage 7, live)", da, oa),
        summarize_arm("B: static+adaptive (live)", db, ob),
    )
    b_adaptive = match_arm(db, by_detector(db.alerts, "adaptive"))
    b_static = match_arm(db, by_detector(db.alerts, "static"))
    res["live"] = {
        "A": sa,
        "B": sb,
        "B_adaptive_only": summarize_arm("B adaptive only", db, b_adaptive),
        "B_static_only": summarize_arm("B static only", db, b_static),
    }
    pairs: dict[str, Any] = {}
    allrows: list[Any] = []
    for name, flt in (("all", None), ("subtle", True), ("obvious", False)):
        p, rows = pair(oa, ob, flt)
        pairs[name] = p
        if flt is None:
            allrows = rows
    res["paired"] = pairs
    matched_by: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    ids: dict[Any, int] = defaultdict(int)
    for r in ob.results:
        for a in r.matched:
            matched_by[r.injection.kind][f"{a.detector}:{a.rule_key}"] += 1
            ids[a.id] += 1
    res["B_matched_by_kind"] = {k: dict(v) for k, v in sorted(matched_by.items())}
    res["B_alerts_matched_to_multiple_injections"] = sum(1 for v in ids.values() if v > 1)

    # ---- per scenario ------------------------------------------------------------------
    scen: list[dict[str, Any]] = []
    keys = sorted({r.injection.scenario_key for r in ob.results if not r.injection.negative})
    for k in keys:
        row: dict[str, Any] = {"key": k}
        for arm, out in (("A", oa), ("B", ob), ("Badapt", b_adaptive)):
            rs = [r for r in out.results if r.injection.scenario_key == k]
            row[arm] = (sum(r.detected for r in rs), len(rs))
            row[arm + "_wilson"] = wilson_interval(row[arm][0], row[arm][1]) if rs else None
            row[arm + "_mttd"] = median_ci(mttd_values(out, k))
        scen.append(row)
    res["scenarios"] = scen

    # ---- false positives: negatives and soak -------------------------------------------
    soak_out = match_arm(ds, ds.alerts)
    soak_h = m.hours_between(ds.started_at, ds.finished_at, [(lo, hi) for lo, hi, _ in ds.aborted])
    soak_fp = soak_out.false_positives
    by_rule: dict[str, int] = defaultdict(int)
    for a in soak_fp:
        by_rule[f"{a.detector}:{a.rule_key}@{a.node}"] += 1
    res["soak"] = {"hours": soak_h, "fp": len(soak_fp), "by_rule": dict(by_rule),
                   "rate_ci": rate_ci(len(soak_fp), soak_h),
                   "excluded": len(soak_out.excluded_alerts)}  # fmt: skip
    res["fp_rates"] = {}
    for lab, s in (("A", sa), ("B", sb)):
        res["fp_rates"][lab] = {
            "neg": (s.fp_neg, s.neg_hours, *rate_ci(s.fp_neg, s.neg_hours)),
            "run": (s.fp, s.run_hours, *rate_ci(s.fp, s.run_hours)),
        }
    both = len(soak_fp) + sb.fp_neg
    res["fp_rates"]["B_negatives_plus_soak"] = (
        both, soak_h + sb.neg_hours, *rate_ci(both, soak_h + sb.neg_hours)
    )  # fmt: skip

    # ---- replay (secondary, labelled) --------------------------------------------------
    metrics = {x.metric for x in cfg.enabled()}
    replay: dict[str, Any] = {}
    for lab, d in (("A", da), ("B", db)):
        data = await load_series(engine, metrics, d.started_at - lead, d.finished_at)
        static = by_detector(d.alerts, "static") if lab == "B" else list(d.alerts)
        rows_r: list[ArmSummary] = []

        def run(
            label: str,
            recs: list[m.AlertRec],
            d: RunData = d,
            static: list[m.AlertRec] = static,
            rows_r: list[ArmSummary] = rows_r,
        ) -> m.MatchOutcome:
            out = match_arm(d, static + recs)
            rows_r.append(summarize_arm(label, d, out))
            return out

        full = run("static + replay(all adaptive)", replay_recs(cfg, data, settings))
        run("static only", [])
        only_out = match_arm(d, replay_recs(cfg, data, settings))
        rows_r.append(summarize_arm("replay adaptive ONLY (without static)", d, only_out))
        for det in cfg.enabled():
            run(
                f"static + replay, WITHOUT {det.key}",
                replay_recs(cfg, data, settings, frozenset({det.key})),
            )
        replay[lab] = {"rows": rows_r, "full": full}
        if lab == "A":
            p, _ = pair(oa, full)
            ps, _ = pair(oa, full, True)
            replay["A_vs_replay_pair_all"], replay["A_vs_replay_pair_subtle"] = p, ps
            replay["A_mttd"] = {k: median_ci(mttd_values(full, k)) for k in keys}
        else:
            live_adapt = len(by_detector(d.alerts, "adaptive"))
            rep_adapt = len(replay_recs(cfg, data, settings))
            replay["B_live_vs_replay_adaptive_alert_count"] = (live_adapt, rep_adapt)
    res["replay"] = replay
    write_outputs(res, allrows, out_dir)
    return res


def _fr(t: tuple[int, int]) -> str:
    return f"{t[0]}/{t[1]}"


def _ci(t: tuple[float, float, float] | None, unit: str = "s") -> str:
    return "—" if t is None else f"{t[0]:.0f} [{t[1]:.0f}; {t[2]:.0f}] {unit}"


def write_outputs(res: dict[str, Any], rows: list[Any], out: Path) -> None:
    with (out / "paired.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["scenario", "repetition", "A_detected", "B_detected"])
        w.writerows([[k, r, int(a), int(b)] for k, r, a, b in rows])
    with (out / "replay_ablation.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            ["arm", "config", "faults", "subtle", "obvious", "cpu-sustained", "mem-leak",
             "disk-trend", "service-flap", "alerts", "fp", "fp_per_hour", "fp_neg"]
        )  # fmt: skip
        for lab in ("A", "B"):
            for s in res["replay"][lab]["rows"]:
                k = s.subtle_by_kind
                w.writerow([lab, s.label, _fr(s.faults), _fr(s.subtle), _fr(s.obvious),
                            *[_fr(k.get(x, (0, 0))) for x in
                              ("cpu-sustained", "mem-leak", "disk-trend", "service-flap")],
                            s.alerts, s.fp, f"{s.fp_per_hour:.3f}", s.fp_neg])  # fmt: skip

    def conv(o: Any) -> Any:
        if hasattr(o, "__dict__"):
            return {k: conv(v) for k, v in vars(o).items()}
        if isinstance(o, dict):
            return {str(k): conv(v) for k, v in o.items()}
        if isinstance(o, list | tuple):
            return [conv(v) for v in o]
        if isinstance(o, datetime):
            return o.isoformat()
        return o

    (out / "summary.md").write_text(render_markdown(res))
    (out / "results.json").write_text(json.dumps(conv(res), indent=1, default=str) + "\n")


def _w(t: tuple[float, float] | None) -> str:
    return "—" if t is None else f"[{t[0]:.2f}; {t[1]:.2f}]"


def _rate(t: tuple[float, ...]) -> str:
    return f"{t[0]:.0f} ta / {t[1]:.2f} soat = {t[2]:.2f}/soat, 95 % aniq Poisson [{t[3]:.2f}; {t[4]:.2f}]"


def render_markdown(res: dict[str, Any]) -> str:
    """Uzbek summary tables (numbers only; interpretation is written by hand in the thesis)."""
    L: list[str] = []
    live = res["live"]
    L += ["### Umumiy (jonli arm'lar)", "",
          "| Arm | Nosozliklar | Nozik | Aniq | Alertlar | FP | FP (salbiy) |", "|---|---|---|---|---|---|---|"]  # fmt: skip
    for k in ("A", "B", "B_static_only", "B_adaptive_only"):
        s = live[k]
        L.append(f"| {s.label} | {_fr(s.faults)} | {_fr(s.subtle)} | {_fr(s.obvious)} | "
                 f"{s.alerts} | {s.fp} | {s.fp_neg} |")  # fmt: skip
    L += ["", "### Stsenariy bo'yicha recall va MTTD (median [bootstrap 95 % CI], s)", "",
          "| Stsenariy | A recall | B recall | B Wilson 95 % | B faqat adaptiv | MTTD A | MTTD B |",
          "|---|---|---|---|---|---|---|"]  # fmt: skip
    for s in res["scenarios"]:
        L.append(f"| {s['key']} | {_fr(s['A'])} | {_fr(s['B'])} | {_w(s['B_wilson'])} | "
                 f"{_fr(s['Badapt'])} | {_ci(s['A_mttd'])} | {_ci(s['B_mttd'])} |")  # fmt: skip
    L += ["", "### Juftlashgan taqqoslash (scenario, repetition) — McNemar exact", ""]
    for name in ("all", "subtle", "obvious"):
        L.append(f"* **{name}**: {fmt_pair(res['paired'][name])}")
    soak = res["soak"]
    L += ["", "### B: har bir nosozlik turiga bog'langan alertlar (aniqlovchi bo'yicha)", ""]
    for k, v in res["B_matched_by_kind"].items():
        L.append(f"* {k}: " + ", ".join(f"{r} ×{n}" for r, n in v.items()))
    L.append(
        f"* Bir nechta injeksiyaga bog'langan alertlar: {res['B_alerts_matched_to_multiple_injections']}"
    )
    L += ["", "### Yolg'on ijobiy (FP)", "",
          f"* Soak (segment 1–4): {soak['fp']} ta FP / {soak['hours']:.2f} soat → "
          f"{soak['rate_ci'][0]:.2f}/soat, 95 % aniq Poisson [{soak['rate_ci'][1]:.2f}; {soak['rate_ci'][2]:.2f}]",  # fmt: skip
          f"* A salbiy stsenariylar: {_rate(tuple(res['fp_rates']['A']['neg']))}",
          f"* B salbiy stsenariylar: {_rate(tuple(res['fp_rates']['B']['neg']))}",
          f"* B butun run: {_rate(tuple(res['fp_rates']['B']['run']))}",
          f"* B salbiy + soak: {_rate(tuple(res['fp_rates']['B_negatives_plus_soak']))}"]  # fmt: skip
    L += ["", "### REPLAY (ikkilamchi tahlil; jonli o'lchov EMAS) va ablation", "",
          "| Arm | Konfiguratsiya | Nosozlik | Nozik | cpu-sust. | mem-leak | disk-trend | flap | alertlar | FP |",  # fmt: skip
          "|---|---|---|---|---|---|---|---|---|---|"]  # fmt: skip
    for lab in ("A", "B"):
        for s in res["replay"][lab]["rows"]:
            k = s.subtle_by_kind
            L.append(f"| {lab} | {s.label} | {_fr(s.faults)} | {_fr(s.subtle)} | "
                     + " | ".join(_fr(k.get(x, (0, 0))) for x in ("cpu-sustained", "mem-leak", "disk-trend", "service-flap"))
                     + f" | {s.alerts} | {s.fp} |")  # fmt: skip
    L += ["", f"* A jonli vs A+replay (juft): {fmt_pair(res['replay']['A_vs_replay_pair_all'], 'jonli A', 'A+replay')}",
          f"* B: jonli adaptiv alertlar / replay: {res['replay']['B_live_vs_replay_adaptive_alert_count']}"]  # fmt: skip
    return "\n".join(L) + "\n"
