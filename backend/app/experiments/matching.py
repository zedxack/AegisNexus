"""Ground-truth matching and metric definitions (ADR 0007, sections 4-5). Pure, no I/O.

Time-zone aware datetimes only. All durations are seconds.
"""

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID


@dataclass(frozen=True)
class Injection:
    id: UUID
    scenario_key: str
    repetition: int
    node: str
    kind: str  # "none" = negative scenario (load only)
    subtle: bool
    injected_at: datetime
    cleared_at: datetime
    duration_seconds: int
    expected_rules: tuple[str, ...] = ()

    @property
    def negative(self) -> bool:
        return self.kind == "none"

    @property
    def scheduled_end(self) -> datetime:
        return self.injected_at + timedelta(seconds=self.duration_seconds)


@dataclass(frozen=True)
class AlertRec:
    id: UUID
    node: str
    rule_key: str
    label: str
    detector: str
    started_at: datetime
    resolved_at: datetime | None


@dataclass(frozen=True)
class ActionRec:
    id: UUID
    alert_id: UUID | None
    status: str
    reason: str | None
    finished_at: datetime | None
    post_check_passed: bool | None
    # False for diagnostics-only playbooks (collect_diagnostics): they cannot fix anything, so
    # they are not counted as remediation attempts (ADR 0007 section 5).
    remediating: bool = True


def alert_matches(alert: AlertRec, inj: Injection, tolerance: timedelta) -> bool:
    """Rule 1: same node, injection is a real fault, started_at in [injected_at, cleared_at+tol].
    An alert that started even a microsecond before the injection is NOT a detection."""
    return (
        not inj.negative
        and alert.node == inj.node
        and inj.injected_at <= alert.started_at <= inj.cleared_at + tolerance
    )


@dataclass
class InjectionResult:
    injection: Injection
    matched: list[AlertRec] = field(default_factory=list)  # sorted by started_at
    actions: list[ActionRec] = field(default_factory=list)

    @property
    def detected(self) -> bool:
        return bool(self.matched)

    @property
    def first_alert(self) -> AlertRec | None:
        return self.matched[0] if self.matched else None

    @property
    def mttd(self) -> float | None:
        """first matching alert started_at - injected_at (None when not detected)."""
        a = self.first_alert
        return None if a is None else (a.started_at - self.injection.injected_at).total_seconds()

    @property
    def expected_rule_hit(self) -> bool | None:
        exp = self.injection.expected_rules
        if not exp or not self.detected:
            return None
        return any(a.rule_key in exp for a in self.matched)

    @property
    def auto_resolved(self) -> bool:
        """All matched alerts resolved while the fault was still scheduled to be active."""
        return self.detected and all(
            a.resolved_at is not None and a.resolved_at <= self.injection.scheduled_end
            for a in self.matched
        )

    @property
    def mttr(self) -> float | None:
        """max(resolved_at of matched alerts) - injected_at, only for auto_resolved injections."""
        if not self.auto_resolved:
            return None
        last = max(a.resolved_at for a in self.matched if a.resolved_at is not None)
        return (last - self.injection.injected_at).total_seconds()

    @property
    def first_action_seconds(self) -> float | None:
        done = [
            x.finished_at
            for x in self.actions
            if x.remediating and x.finished_at and x.status == "succeeded"
        ]
        if not done:
            return None
        return (min(done) - self.injection.injected_at).total_seconds()

    @property
    def executed_actions(self) -> list[ActionRec]:
        return [x for x in self.actions if x.remediating and x.status != "skipped"]

    @property
    def skipped_reasons(self) -> Counter[str]:
        return Counter(
            x.reason or "unknown" for x in self.actions if x.remediating and x.status == "skipped"
        )


@dataclass
class MatchOutcome:
    results: list[InjectionResult]
    false_positives: list[AlertRec]
    true_positive_alerts: list[AlertRec]
    excluded_alerts: list[AlertRec]  # started inside an aborted window: neither TP nor FP


def match(
    injections: Sequence[Injection],
    alerts: Sequence[AlertRec],
    actions: Sequence[ActionRec],
    *,
    tolerance: timedelta,
    run_start: datetime,
    run_end: datetime,
    aborted_windows: Sequence[tuple[datetime, datetime, str | None]] = (),
) -> MatchOutcome:
    """Apply rules 1-5. `alerts` may contain anything; only those started in
    [run_start, run_end] and outside aborted windows (per node; node None = all nodes)
    are evaluated."""
    in_run = [a for a in alerts if run_start <= a.started_at <= run_end]
    excluded = [
        a
        for a in in_run
        if any(
            lo <= a.started_at <= hi and (node is None or node == a.node)
            for lo, hi, node in aborted_windows
        )
    ]
    excluded_ids = {a.id for a in excluded}
    evaluated = [a for a in in_run if a.id not in excluded_ids]

    by_alert: dict[UUID, list[ActionRec]] = defaultdict(list)
    for x in actions:
        if x.alert_id is not None:
            by_alert[x.alert_id].append(x)

    results: list[InjectionResult] = []
    matched_ids: set[UUID] = set()
    for inj in sorted(injections, key=lambda i: i.injected_at):
        hits = sorted(
            (a for a in evaluated if alert_matches(a, inj, tolerance)),
            key=lambda a: a.started_at,
        )
        matched_ids.update(a.id for a in hits)
        acts = [x for a in hits for x in by_alert.get(a.id, [])]
        results.append(InjectionResult(inj, hits, acts))

    tp = [a for a in evaluated if a.id in matched_ids]
    fp = [a for a in evaluated if a.id not in matched_ids]
    return MatchOutcome(results, fp, tp, excluded)


def precision(outcome: MatchOutcome) -> float | None:
    total = len(outcome.true_positive_alerts) + len(outcome.false_positives)
    return None if total == 0 else len(outcome.true_positive_alerts) / total


def recall(results: Sequence[InjectionResult]) -> tuple[int, int]:
    """(detected, faults) over fault (non-negative) injections."""
    faults = [r for r in results if not r.injection.negative]
    return sum(r.detected for r in faults), len(faults)


def hours_between(
    start: datetime, end: datetime, minus: Sequence[tuple[datetime, datetime]] = ()
) -> float:
    """Length of [start, end] in hours minus the (clipped, assumed non-overlapping) windows."""
    total = (end - start).total_seconds()
    for lo, hi in minus:
        lo, hi = max(lo, start), min(hi, end)
        if hi > lo:
            total -= (hi - lo).total_seconds()
    return max(total, 0.0) / 3600.0


@dataclass(frozen=True)
class FpDiagnosis:
    """Why an unmatched alert is where it is (diagnosis only; `match()` is NOT changed)."""

    alert: AlertRec
    context: str  # "during <scenario>@<node>" | "<n>s after <scenario>@<node>" | "no fault nearby"
    cross_node: bool  # started inside a fault window (+tolerance) of ANOTHER node
    aftermath: bool  # started within tolerance+aftermath after a fault window ended, any node


def diagnose_false_positives(
    outcome: MatchOutcome,
    injections: Sequence[Injection],
    *,
    tolerance: timedelta,
    aftermath: timedelta,
) -> list[FpDiagnosis]:
    """Per false positive: is it (a) a cross-node effect of a running fault or (b) the aftermath
    of one? `aftermath` = the detector's feature window: a windowed detector still sees the fault
    for that long after it ended. ADR 0009 section 8: pre-registered rule 1b (phase 2) reports
    BOTH counts; the raw `match()` count stays the primary one."""
    faults = sorted((i for i in injections if not i.negative), key=lambda i: i.injected_at)
    out: list[FpDiagnosis] = []
    for a in sorted(outcome.false_positives, key=lambda x: x.started_at):
        ctx, cross, after = "no fault nearby", False, False
        for f in faults:
            if f.injected_at <= a.started_at <= f.cleared_at + tolerance:
                ctx = f"during {f.scenario_key}@{f.node} (alert on {a.node})"
                cross = f.node != a.node
                break
            lag = (a.started_at - f.cleared_at).total_seconds()
            if 0 < lag <= (tolerance + aftermath).total_seconds():
                ctx, after = f"{lag:.0f}s after {f.scenario_key}@{f.node}", True
                break
        out.append(FpDiagnosis(a, ctx, cross, after))
    return out


def collateral_count(diagnoses: Sequence[FpDiagnosis]) -> int:
    """Rule 1b: FPs explained by a fault elsewhere/just before are 'collateral', not FP."""
    return sum(1 for d in diagnoses if d.cross_node or d.aftermath)
