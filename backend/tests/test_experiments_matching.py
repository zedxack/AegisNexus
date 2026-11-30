"""Matching rules and metric math (ADR 0007 sections 4-5) with hand-computed fixtures."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.experiments import matching as m

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
TOL = timedelta(seconds=60)


def s(sec: float) -> datetime:
    return T0 + timedelta(seconds=sec)


def inj(
    key: str, node: str, start: float, dur: int, kind: str = "cpu", **kw: object
) -> m.Injection:
    return m.Injection(
        uuid4(), key, 1, node, kind, bool(kw.get("subtle", False)), s(start), s(start + dur), dur,
        tuple(kw.get("expected_rules", ())),  # type: ignore[arg-type]
    )  # fmt: skip


def alert(
    node: str, start: float, resolved: float | None = None, rule: str = "cpu_high"
) -> m.AlertRec:
    return m.AlertRec(
        uuid4(), node, rule, "", "static", s(start), None if resolved is None else s(resolved)
    )


def run(injs, alerts, actions=(), aborted=(), end=3600):  # type: ignore[no-untyped-def]
    return m.match(injs, alerts, actions, tolerance=TOL, run_start=s(-100), run_end=s(end),
                   aborted_windows=aborted)  # fmt: skip


def test_detection_and_mttd() -> None:
    i = inj("a", "web-01", 100, 150)
    out = run([i], [alert("web-01", 175), alert("web-01", 190)])
    r = out.results[0]
    assert r.detected and r.mttd == 75.0  # first alert 175 - 100
    assert len(r.matched) == 2 and not out.false_positives
    assert m.precision(out) == 1.0


def test_alert_just_before_injection_is_not_a_detection() -> None:
    i = inj("a", "web-01", 100, 150)
    out = run([i], [alert("web-01", 99.999)])
    assert not out.results[0].detected
    assert len(out.false_positives) == 1
    assert m.precision(out) == 0.0


def test_alert_exactly_at_boundaries() -> None:
    i = inj("a", "web-01", 100, 150)  # window [100, 250 + 60]
    assert run([i], [alert("web-01", 100)]).results[0].detected
    assert run([i], [alert("web-01", 310)]).results[0].detected
    late = run([i], [alert("web-01", 310.001)])
    assert not late.results[0].detected and len(late.false_positives) == 1  # late alert = FP


def test_other_node_does_not_match() -> None:
    out = run([inj("a", "web-01", 100, 150)], [alert("db-01", 150)])
    assert not out.results[0].detected and len(out.false_positives) == 1


def test_negative_scenario_alert_is_false_positive() -> None:
    neg = inj("n", "web-01", 100, 150, kind="none")
    out = run([neg], [alert("web-01", 150)])
    assert out.false_positives and not out.results[0].detected
    assert m.recall(out.results) == (0, 0)  # negatives do not count as faults


def test_overlapping_faults_one_alert_serves_both_for_recall_once_for_precision() -> None:
    a, b = inj("a", "web-01", 100, 150), inj("b", "web-01", 200, 150)
    out = run([a, b], [alert("web-01", 220)])
    assert all(r.detected for r in out.results)
    assert len(out.true_positive_alerts) == 1 and not out.false_positives
    assert m.recall(out.results) == (2, 2)


def test_alerts_outside_run_and_inside_aborted_windows_are_excluded() -> None:
    i = inj("a", "web-01", 100, 150)
    before = alert("web-01", -500)  # before the run
    in_aborted = alert("db-01", 700)
    out = run([i], [before, in_aborted, alert("web-01", 170)], aborted=[(s(600), s(800), "db-01")])
    assert len(out.true_positive_alerts) == 1
    assert not out.false_positives
    assert [a.id for a in out.excluded_alerts] == [in_aborted.id]


def test_precision_with_false_positives() -> None:
    out = run(
        [inj("a", "web-01", 100, 150)],
        [alert("web-01", 170), alert("db-01", 900), alert("file-01", 950)],
    )
    assert m.precision(out) == pytest.approx(1 / 3)
    assert m.precision(run([], [])) is None


def test_expected_rule_hit() -> None:
    i = inj("a", "web-01", 100, 150, expected_rules=("cpu_high",))
    assert run([i], [alert("web-01", 170)]).results[0].expected_rule_hit is True
    assert run([i], [alert("web-01", 170, rule="mem_high")]).results[0].expected_rule_hit is False
    assert run([i], []).results[0].expected_rule_hit is None


def test_mttr_only_for_auto_resolved() -> None:
    i = inj("a", "web-01", 100, 240)  # scheduled end = 340
    ok = run([i], [alert("web-01", 175, resolved=300), alert("web-01", 180, resolved=320)])
    assert ok.results[0].auto_resolved and ok.results[0].mttr == 220.0  # max(300,320) - 100
    late = run([i], [alert("web-01", 175, resolved=341)])  # resolved after the injector cleaned up
    assert not late.results[0].auto_resolved and late.results[0].mttr is None
    still = run([i], [alert("web-01", 175)])
    assert still.results[0].mttr is None


def test_actions_are_linked_and_skips_counted() -> None:
    i = inj("a", "web-01", 100, 240)
    al = alert("web-01", 175, resolved=300)
    acts = [
        m.ActionRec(uuid4(), al.id, "succeeded", None, s(190), True),
        m.ActionRec(uuid4(), al.id, "skipped", "cooldown", None, None),
        m.ActionRec(uuid4(), uuid4(), "succeeded", None, s(190), True),  # other alert: ignored
    ]
    r = run([i], [al], acts).results[0]
    assert len(r.executed_actions) == 1
    assert r.skipped_reasons == {"cooldown": 1}
    assert r.first_action_seconds == 90.0


def test_hours_between() -> None:
    assert m.hours_between(s(0), s(7200)) == 2.0
    assert m.hours_between(s(0), s(7200), [(s(0), s(1800)), (s(7000), s(9000))]) == pytest.approx(
        (7200 - 1800 - 200) / 3600
    )


def test_aborted_window_is_node_specific_and_extended_by_tolerance() -> None:
    i = inj("a", "web-01", 100, 150)
    late_same_node = alert("db-01", 830)  # aborted db-01 window [600, 800 + 60 tolerance]
    other_node = alert("web-01", 700)  # same time, different node: still evaluated (FP)
    out = run([i], [late_same_node, other_node], aborted=[(s(600), s(860), "db-01")])
    assert [a.id for a in out.excluded_alerts] == [late_same_node.id]
    assert [a.id for a in out.false_positives] == [other_node.id]
    gap = run([i], [other_node], aborted=[(s(600), s(800), None)])  # runner-down gap: all nodes
    assert not gap.false_positives and len(gap.excluded_alerts) == 1
