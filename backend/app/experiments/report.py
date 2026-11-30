"""Report generation (ADR 0007): results.csv, summary.md (Uzbek) and PNG charts from the DB.

Everything is computed from `fault_injections` (ground truth), `alerts` and `actions`; nothing is
cached, so the report can be regenerated at any time (and for a run that is still in progress).
"""

import csv
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.experiments import matching as m
from app.experiments.stats import Summary, summarize, wilson_interval


@dataclass
class RunData:
    run_id: UUID
    name: str
    mode: str
    status: str
    config: dict[str, Any]
    started_at: datetime
    finished_at: datetime
    injections: list[m.Injection]
    aborted: list[tuple[datetime, datetime, str | None]]  # (start, end, node|None=all nodes)
    alerts: list[m.AlertRec]
    actions: list[m.ActionRec]
    tolerance: timedelta
    pending: int = 0


async def load_run(engine: AsyncEngine, run_id: UUID, detector: str | None = None) -> RunData:
    async with engine.connect() as conn:
        run = (
            await conn.execute(
                text(
                    "SELECT name, mode, status, config, started_at, finished_at "
                    "FROM experiment_runs WHERE id = :r"
                ),
                {"r": run_id},
            )
        ).first()
        if run is None:
            raise LookupError(f"run {run_id} not found")
        inj_rows = (
            await conn.execute(
                text(
                    "SELECT id, scenario_key, repetition, node, kind, subtle, injected_at, "
                    "cleared_at, duration_seconds, expected_rules, status "
                    "FROM fault_injections WHERE run_id = :r ORDER BY seq"
                ),
                {"r": run_id},
            )
        ).all()
        end = run.finished_at or datetime.now(UTC)
        alert_rows = (
            await conn.execute(
                text(
                    "SELECT a.id, s.hostname, a.rule_key, a.label, a.detector, a.started_at, "
                    "a.resolved_at FROM alerts a JOIN servers s ON s.id = a.server_id "
                    "WHERE a.started_at >= :a AND a.started_at <= :b ORDER BY a.started_at"
                ),
                {"a": run.started_at, "b": end},
            )
        ).all()
        act_rows = (
            await conn.execute(
                text(
                    "SELECT x.id, x.alert_id, x.status, x.reason, x.finished_at, "
                    "x.post_check_passed, EXISTS (SELECT 1 FROM jsonb_array_elements(x.steps) st "
                    "WHERE st->>'type' <> 'diagnostics.collect') AS remediating "
                    "FROM actions x JOIN alerts a ON a.id = x.alert_id "
                    "WHERE a.started_at >= :a AND a.started_at <= :b"
                ),
                {"a": run.started_at, "b": end},
            )
        ).all()
    injections = [
        m.Injection(
            r.id,
            r.scenario_key,
            r.repetition,
            r.node,
            r.kind,
            r.subtle,
            r.injected_at,
            r.cleared_at,
            r.duration_seconds,
            tuple(r.expected_rules),
        )  # fmt: skip
        for r in inj_rows
        if r.status == "done" and r.injected_at and r.cleared_at
    ]
    tol = timedelta(seconds=int(run.config.get("tolerance_seconds", 60)))
    # Unfinished/aborted injections: their faults may still raise (late) alerts => window + tolerance,
    # restricted to their node. Resume gaps (runner down) exclude every node.
    aborted: list[tuple[datetime, datetime, str | None]] = [
        ((r.injected_at), (r.cleared_at or end) + tol, r.node)
        for r in inj_rows
        if r.status in ("aborted", "failed", "running") and r.injected_at
    ]
    for g in run.config.get("gaps", []):
        aborted.append((datetime.fromisoformat(g["start"]), datetime.fromisoformat(g["end"]), None))
    alerts = [
        m.AlertRec(r.id, r.hostname, r.rule_key, r.label, r.detector, r.started_at, r.resolved_at)
        for r in alert_rows
        if detector is None or r.detector == detector
    ]
    actions = [m.ActionRec(*r) for r in act_rows]
    cfg: dict[str, Any] = run.config
    return RunData(
        run_id, run.name, run.mode, run.status, cfg, run.started_at, end, injections, aborted,
        alerts, actions, timedelta(seconds=int(cfg.get("tolerance_seconds", 60))),
        pending=sum(1 for r in inj_rows if r.status in ("pending", "running")),
    )  # fmt: skip


@dataclass
class ScenarioStats:
    key: str
    node: str
    kind: str
    subtle: bool
    negative: bool
    n: int
    detected: int
    recall_ci: tuple[float, float] | None
    mttd: Summary | None
    mttr: Summary | None
    auto_resolved: int
    actions_executed: int
    actions_succeeded: int
    skipped: Counter[str] = field(default_factory=Counter)
    rule_hits: int = 0
    rule_expected: int = 0
    matched_alerts: int = 0
    fp_alerts: int = 0  # unmatched alerts inside this scenario's own windows (negatives)


@dataclass
class Report:
    data: RunData
    outcome: m.MatchOutcome
    scenarios: list[ScenarioStats]
    overall: dict[str, Any]


def _fp_in_windows(
    fps: list[m.AlertRec], wins: list[tuple[str, datetime, datetime]]
) -> Counter[str]:
    c: Counter[str] = Counter()
    for a in fps:
        for _, lo, hi in wins:
            if lo <= a.started_at <= hi:
                c["x"] += 1
                break
    return c


def build_report(d: RunData) -> Report:
    out = m.match(
        d.injections, d.alerts, d.actions, tolerance=d.tolerance,
        run_start=d.started_at, run_end=d.finished_at, aborted_windows=d.aborted,
    )  # fmt: skip
    seed = int(d.config.get("seed", 0))
    by_key: dict[str, list[m.InjectionResult]] = defaultdict(list)
    for r in out.results:
        by_key[r.injection.scenario_key].append(r)

    scenarios: list[ScenarioStats] = []
    for key, rs in sorted(by_key.items(), key=lambda kv: (kv[1][0].injection.negative, kv[0])):
        i0 = rs[0].injection
        det = [r for r in rs if r.detected]
        neg = i0.negative
        mttd = summarize([r.mttd for r in rs if r.mttd is not None], seed=seed)
        mttr = summarize([r.mttr for r in rs if r.mttr is not None], seed=seed)
        acts = [x for r in rs for x in r.executed_actions]
        skipped: Counter[str] = Counter()
        for r in rs:
            skipped.update(r.skipped_reasons)
        fp_here = 0
        if neg:
            fp_here = sum(
                1
                for a in out.false_positives
                if any(
                    r.injection.injected_at <= a.started_at <= r.injection.cleared_at for r in rs
                )
            )
        scenarios.append(
            ScenarioStats(
                key=key, node=i0.node, kind=i0.kind, subtle=i0.subtle, negative=neg, n=len(rs),
                detected=0 if neg else len(det),
                recall_ci=None if neg else wilson_interval(len(det), len(rs)),
                mttd=mttd, mttr=mttr,
                auto_resolved=sum(r.auto_resolved for r in rs),
                actions_executed=len(acts),
                actions_succeeded=sum(1 for x in acts if x.status == "succeeded"),
                skipped=skipped,
                rule_hits=sum(1 for r in rs if r.expected_rule_hit),
                rule_expected=sum(1 for r in rs if r.expected_rule_hit is not None),
                matched_alerts=sum(len(r.matched) for r in rs),
                fp_alerts=fp_here,
            )
        )  # fmt: skip

    det_n, fault_n = m.recall(out.results)
    neg_wins = [
        (r.injection.scenario_key, r.injection.injected_at, r.injection.cleared_at)
        for r in out.results
        if r.injection.negative
    ]
    total_h = m.hours_between(d.started_at, d.finished_at, [(lo, hi) for lo, hi, _ in d.aborted])
    neg_h = sum((hi - lo).total_seconds() for _, lo, hi in neg_wins) / 3600
    fp_neg = _fp_in_windows(out.false_positives, neg_wins)["x"]
    subtle = [r for r in out.results if not r.injection.negative and r.injection.subtle]
    obvious = [r for r in out.results if not r.injection.negative and not r.injection.subtle]
    all_mttd = [r.mttd for r in out.results if r.mttd is not None]
    all_mttr = [r.mttr for r in out.results if r.mttr is not None]
    faults_det = [r for r in out.results if r.detected]
    overall: dict[str, Any] = {
        "injections": len(out.results),
        "faults": fault_n,
        "detected": det_n,
        "recall": det_n / fault_n if fault_n else None,
        "recall_ci": wilson_interval(det_n, fault_n) if fault_n else None,
        "recall_obvious": (sum(r.detected for r in obvious), len(obvious)),
        "recall_subtle": (sum(r.detected for r in subtle), len(subtle)),
        "alerts_total": len(out.true_positive_alerts) + len(out.false_positives),
        "alerts_tp": len(out.true_positive_alerts),
        "alerts_fp": len(out.false_positives),
        "precision": m.precision(out),
        "run_hours": total_h,
        "fp_per_hour": len(out.false_positives) / total_h if total_h else None,
        "neg_hours": neg_h,
        "fp_neg": fp_neg,
        "fp_neg_per_hour": fp_neg / neg_h if neg_h else None,
        "excluded_alerts": len(out.excluded_alerts),
        "aborted": len(d.aborted),
        "mttd": summarize(all_mttd, seed=seed),
        "mttr": summarize(all_mttr, seed=seed),
        "auto_resolved": sum(r.auto_resolved for r in out.results),
        "detected_faults": len(faults_det),
        "actions_executed": sum(len(r.executed_actions) for r in out.results),
        "actions_succeeded": sum(
            1 for r in out.results for x in r.executed_actions if x.status == "succeeded"
        ),
        "skipped": sum((r.skipped_reasons for r in out.results), Counter()),
    }
    return Report(d, out, scenarios, overall)


# ------------------------------------------------------------------------------------ CSV

CSV_FIELDS = [
    "row_type", "run_id", "mode", "scenario_key", "repetition", "node", "kind", "subtle",
    "negative", "injected_at", "cleared_at", "detected", "first_alert_at", "mttd_s",
    "matched_alerts", "matched_rules", "expected_rules", "expected_rule_hit", "auto_resolved",
    "mttr_s", "first_action_s", "actions_executed", "actions_succeeded", "actions_skipped",
    "alert_id", "alert_rule", "alert_label", "alert_detector", "alert_started_at",
]  # fmt: skip


def _iso(t: datetime | None) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ") if t else ""


def _num(x: float | None) -> str:
    return "" if x is None else f"{x:.3f}"


def write_csv(rep: Report, path: Path) -> None:
    d = rep.data
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, CSV_FIELDS)
        w.writeheader()
        for r in rep.outcome.results:
            i = r.injection
            fa = r.first_alert
            w.writerow(
                {
                    "row_type": "injection", "run_id": d.run_id, "mode": d.mode,
                    "scenario_key": i.scenario_key, "repetition": i.repetition, "node": i.node,
                    "kind": i.kind, "subtle": int(i.subtle), "negative": int(i.negative),
                    "injected_at": _iso(i.injected_at), "cleared_at": _iso(i.cleared_at),
                    "detected": "" if i.negative else int(r.detected),
                    "first_alert_at": _iso(fa.started_at if fa else None),
                    "mttd_s": _num(r.mttd), "matched_alerts": len(r.matched),
                    "matched_rules": "|".join(sorted({a.rule_key for a in r.matched})),
                    "expected_rules": "|".join(i.expected_rules),
                    "expected_rule_hit": "" if r.expected_rule_hit is None else int(r.expected_rule_hit),
                    "auto_resolved": int(r.auto_resolved), "mttr_s": _num(r.mttr),
                    "first_action_s": _num(r.first_action_seconds),
                    "actions_executed": len(r.executed_actions),
                    "actions_succeeded": sum(1 for x in r.executed_actions if x.status == "succeeded"),
                    "actions_skipped": "|".join(f"{k}:{v}" for k, v in sorted(r.skipped_reasons.items())),
                }
            )  # fmt: skip
        for a in rep.outcome.false_positives:
            w.writerow(
                {
                    "row_type": "false_positive", "run_id": d.run_id, "mode": d.mode,
                    "node": a.node, "alert_id": a.id, "alert_rule": a.rule_key,
                    "alert_label": a.label, "alert_detector": a.detector,
                    "alert_started_at": _iso(a.started_at),
                }
            )  # fmt: skip


# ------------------------------------------------------------------------------------ Markdown


def _f(x: float | None, nd: int = 1) -> str:
    return "—" if x is None else f"{x:.{nd}f}"


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{100 * x:.0f}%"


def _ci(ci: tuple[float, float] | None) -> str:
    return "—" if ci is None else f"[{100 * ci[0]:.0f}–{100 * ci[1]:.0f}]%"


def _sum_cells(s: Summary | None) -> str:
    if s is None:
        return "— | — | — | — | —"
    std = "—" if s.std is None else f"{s.std:.1f}"
    ci = "—" if s.n < 2 else f"[{s.ci_low:.1f}; {s.ci_high:.1f}]"  # n=1: degenerate interval
    return f"{s.mean:.1f} | {s.median:.1f} | {s.p95:.1f} | {std} | {ci}"


def write_markdown(rep: Report, path: Path, charts: list[str]) -> None:
    d, o = rep.data, rep.overall
    L: list[str] = []
    L.append(f"# Eksperiment natijalari: `{d.name}` ({d.mode})\n")
    if d.config.get("synthetic"):
        L.append(
            "> **SINTETIK MA'LUMOT** — bu hisobot test uchun sun'iy yaratilgan run'dan; "
            "haqiqiy o'lchov emas.\n"
        )
    if d.pending or d.status != "completed":
        L.append(
            f"> **Diqqat:** run holati `{d.status}`, tugallanmagan injeksiyalar: {d.pending}. "
            "Raqamlar oraliq.\n"
        )
    L.append(f"- Run ID: `{d.run_id}`")
    L.append(
        f"- Reja: `{d.config.get('plan_name')}` (sha256 `{str(d.config.get('plan_sha256'))[:12]}`)"
    )
    L.append(f"- Rejim: **{d.mode}**, yuklama profili: **{d.config.get('load_profile')}**")
    L.append(f"- Boshlangan: {_iso(d.started_at)}; tugagan: {_iso(d.finished_at)} "
             f"({o['run_hours']:.2f} soat, aborted oynalar chiqarilgan)")  # fmt: skip
    L.append(f"- Qoidalar sha256: `{str(d.config.get('rules_sha256'))[:12]}`; git: "
             f"`{str(d.config.get('git_commit'))[:10]}`"
             f"{' (dirty)' if d.config.get('git_dirty') else ''}")  # fmt: skip
    L.append(f"- Tolerantlik: {int(d.tolerance.total_seconds())} s; settle: "
             f"{d.config.get('settle_seconds')} s; takrorlash: {d.config.get('repeat')}")  # fmt: skip
    if d.mode == "full":
        L.append(f"- Simulyatsiya qilingan operator (L3): "
                 f"{d.config.get('operator_approval_seconds')} s kechikish bilan")  # fmt: skip
    L.append("")

    L.append("## 1. Umumiy ko'rsatkichlar\n")
    ro, rs_ = o["recall_obvious"], o["recall_subtle"]
    L.append("| Ko'rsatkich | Qiymat |\n|---|---|")
    L.append(f"| Nosozlik injeksiyalari (n) | {o['faults']} |")
    L.append(f"| Aniqlangan | {o['detected']} |")
    L.append(f"| **Recall (umumiy)** | {_pct(o['recall'])} {_ci(o['recall_ci'])} (Wilson 95%) |")
    L.append(f"| Recall: aniq (obvious) | {ro[0]}/{ro[1]} |")
    L.append(f"| Recall: nozik (subtle) | {rs_[0]}/{rs_[1]} |")
    L.append(
        f"| Alertlar jami / TP / FP | {o['alerts_total']} / {o['alerts_tp']} / {o['alerts_fp']} |"
    )
    L.append(f"| **Precision** | {_pct(o['precision'])} |")
    L.append(f"| **FP / soat** (butun run) | {_f(o['fp_per_hour'], 2)} |")
    L.append(f"| FP / soat (faqat negativ stsenariylar: {o['neg_hours']:.2f} soat) | "
             f"{_f(o['fp_neg_per_hour'], 2)} (FP: {o['fp_neg']}) |")  # fmt: skip
    L.append(f"| Aborted injeksiyalar / ularning oynasidagi chiqarilgan alertlar | "
             f"{o['aborted']} / {o['excluded_alerts']} |")  # fmt: skip
    L.append("")

    L.append("## 2. Stsenariylar bo'yicha aniqlash (MTTD, soniya)\n")
    L.append("| Stsenariy | Tur | Node | n | Aniqlangan | Recall [Wilson 95%] | MTTD mean | median | p95 | std | mean 95% CI (bootstrap) |")  # fmt: skip
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for s in rep.scenarios:
        if s.negative:
            continue
        typ = "nozik" if s.subtle else "aniq"
        L.append(f"| `{s.key}` | {typ} | {s.node} | {s.n} | {s.detected} | {_pct(s.detected / s.n)} "
                 f"{_ci(s.recall_ci)} | {_sum_cells(s.mttd)} |")  # fmt: skip
    L.append("")
    L.append("MTTD faqat aniqlangan injeksiyalar bo'yicha (n = aniqlanganlar soni); "
             "aniqlanmagan injeksiyada kechikish yo'q. Bo'sh (—) = hech biri aniqlanmagan.\n")  # fmt: skip

    negs = [s for s in rep.scenarios if s.negative]
    if negs:
        L.append("## 3. Negativ stsenariylar (nosozlik yo'q)\n")
        L.append("| Stsenariy | Node | n | Oynadagi FP alertlar |\n|---|---|---|---|")
        for s in negs:
            L.append(f"| `{s.key}` | {s.node} | {s.n} | {s.fp_alerts} |")
        L.append("")

    L.append("## 4. Kutilgan qoida mosligi\n")
    L.append(
        "| Stsenariy | Kutilgan qoidalar bilan mos aniqlash | Mos kelgan alertlar |\n|---|---|---|"
    )
    for s in rep.scenarios:
        if s.negative:
            continue
        L.append(f"| `{s.key}` | {s.rule_hits}/{s.rule_expected} | {s.matched_alerts} |")
    L.append("")

    if d.mode == "full":
        L.append("## 5. Avto-tuzatish (full rejim)\n")
        L.append("| Stsenariy | Aniqlangan | Avto-tiklangan | Muvaffaqiyat | MTTR mean | median | p95 | std | mean 95% CI | Amallar (bajarilgan/muvaffaqiyatli) | O'tkazib yuborilgan (sabab) |")  # fmt: skip
        L.append("|---|---|---|---|---|---|---|---|---|---|---|")
        for s in rep.scenarios:
            if s.negative:
                continue
            sk = ", ".join(f"{k}:{v}" for k, v in sorted(s.skipped.items())) or "—"
            succ = _pct(s.auto_resolved / s.detected) if s.detected else "—"
            L.append(f"| `{s.key}` | {s.detected}/{s.n} | {s.auto_resolved} | {succ} | "
                     f"{_sum_cells(s.mttr)} | {s.actions_executed}/{s.actions_succeeded} | {sk} |")  # fmt: skip
        L.append("")
        succ_all = o["auto_resolved"] / o["detected_faults"] if o["detected_faults"] else None
        L.append(f"**Avto-tuzatish muvaffaqiyati** (avto-tiklangan / aniqlangan): "
                 f"{o['auto_resolved']}/{o['detected_faults']} = {_pct(succ_all)}. "
                 f"Amallar: bajarilgan {o['actions_executed']}, muvaffaqiyatli "
                 f"{o['actions_succeeded']}; xavfsizlik chegarasi/boshqa sabab bilan o'tkazib "
                 f"yuborilgan: {dict(o['skipped']) or 'yo`q'}.\n")  # fmt: skip
        L.append("MTTR = oxirgi mos alertning `resolved_at` − `injected_at`, faqat nosozlik hali "
                 "faol vaqtda tiklangan holatlar uchun; qoidaning `clear_for_seconds` kechikishini "
                 "o'z ichiga oladi (ADR 0007, 5-bo'lim).\n")  # fmt: skip

    if charts:
        L.append("## Grafiklar\n")
        for c in charts:
            L.append(f"![{c}]({c})\n")
    path.write_text("\n".join(L) + "\n")
