import ast
import random
from datetime import timedelta
from pathlib import Path

import pytest

from app.analyzer.adaptive.config import AdaptiveConfigError, load_config, parse_config
from app.analyzer.adaptive.run import RunTracker
from app.analyzer.rules import load_rules
from app.analyzer.window import should_fire, should_resolve, trailing_run
from app.responder.playbooks import STATISTICAL_DETECTORS, load_playbooks

from .helpers import T0

ROOT = Path(__file__).resolve().parents[3]
ADAPTIVE = ROOT / "deploy" / "rules" / "adaptive.yml"
STATIC = ROOT / "deploy" / "rules" / "static.yml"
LOADGEN = ROOT / "testbed" / "loadgen" / "loadgen.py"

VALID = """
adaptive:
  detectors:
    - key: cpu_a
      kind: ewma
      metric: cpu.percent
      k: 4
      alpha: 0.05
      min_sigma: 2
      warmup_samples: 50
      for_seconds: 60
      clear_for_seconds: 60
      message_uz: "{server} {value:.0f} {baseline:.0f} {threshold:.0f} {for_seconds}"
"""


def test_shipped_config_is_valid_and_complete() -> None:
    static_keys = frozenset(r.key for r in load_rules(STATIC))
    cfg = load_config(ADAPTIVE, static_keys)
    keys = {d.key for d in cfg.detectors}
    assert keys == {"cpu_anomaly", "mem_anomaly", "disk_anomaly", "mem_drift", "service_flapping"}
    assert all(d.severity == "warning" for d in cfg.detectors)
    assert all(d.enabled for d in cfg.detectors)


def test_seasonality_period_matches_the_loadgen_cycle() -> None:
    tree = ast.parse(LOADGEN.read_text())
    profiles = next(
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.AnnAssign)
        and isinstance(n.target, ast.Name)
        and n.target.id == "PROFILES"
        and isinstance(n.value, ast.Dict)
    )
    periods = {}
    for k, v in zip(profiles.keys, profiles.values, strict=True):
        assert isinstance(k, ast.Constant) and isinstance(v, ast.Call)
        periods[k.value] = ast.literal_eval(v.args[3])  # Profile(web_rps, report_rps, amp, period_s
    cfg = load_config(ADAPTIVE)
    seasonal = [d for d in cfg.detectors if getattr(d, "seasonality", None)]
    assert seasonal
    for d in seasonal:
        assert d.seasonality.period_seconds == periods["normal"]  # type: ignore[union-attr]


def test_valid_minimal_config_parses_and_renders() -> None:
    cfg = parse_config(VALID)
    (d,) = cfg.detectors
    assert d.render("web-01", "", 91.0, 20.0, 40.0) == "web-01 91 20 40 60"


@pytest.mark.parametrize(
    ("old", "new", "needle"),
    [
        ("metric: cpu.percent", "metric: gpu.temp", "unknown metric"),
        ("k: 4", "k: 0", "greater than 0"),
        ("min_sigma: 2", "min_sigma: 0", "greater than 0"),
        ("for_seconds: 60", "for_seconds: 0", "for_seconds must be > 0"),
        ("{baseline:.0f}", "{nope}", "unknown placeholder"),
        ("kind: ewma", "kind: lstm", "does not match any of the expected tags"),
        ("key: cpu_a", "key: Bad-Key", "String should match pattern"),
        ("alpha: 0.05", "alpha: 0.05\n      surprise: 1", "Extra inputs"),
        ("metric: cpu.percent", "metric: service.up", "use kind: flapping"),
    ],
)
def test_invalid_configs_are_rejected(old: str, new: str, needle: str) -> None:
    with pytest.raises(AdaptiveConfigError, match=needle):
        parse_config(VALID.replace(old, new))


def test_duplicate_keys_and_static_collisions_are_rejected() -> None:
    block = VALID.split("detectors:\n")[1]
    with pytest.raises(AdaptiveConfigError, match="duplicate detector key"):
        parse_config("adaptive:\n  detectors:\n" + block + block)
    with pytest.raises(AdaptiveConfigError, match="collide with static"):
        parse_config(VALID, frozenset({"cpu_a"}))


def test_flapping_and_cusum_only_accept_their_metrics() -> None:
    flap = """
adaptive:
  detectors:
    - {key: f, kind: flapping, metric: cpu.percent, window_seconds: 300, min_transitions: 4,
       clear_for_seconds: 60, message_uz: "x"}
"""
    with pytest.raises(AdaptiveConfigError, match="service.up only"):
        parse_config(flap)


def test_bad_yaml_and_missing_section() -> None:
    with pytest.raises(AdaptiveConfigError, match="invalid YAML"):
        parse_config("adaptive: [")
    with pytest.raises(AdaptiveConfigError, match="top-level 'adaptive:'"):
        parse_config("detectors: []")


def test_disabled_detector_is_not_returned_by_enabled() -> None:
    cfg = parse_config(VALID.replace("kind: ewma", "kind: ewma\n      enabled: false"))
    assert cfg.enabled() == [] and len(cfg.detectors) == 1


# ---------------------------------------------------- RunTracker == window.trailing_run


def test_run_tracker_agrees_with_the_static_trailing_run_on_random_series() -> None:
    rng = random.Random(1234)
    gap, tol = 40.0, 2.0
    for _ in range(300):
        ts, pts = T0, []
        for _ in range(rng.randint(1, 40)):
            ts += timedelta(seconds=rng.choice([15, 15, 15, 15, 16, 50]))  # some holes
            pts.append((ts, rng.random() < 0.5))
        tr = RunTracker()
        for t, b in pts:
            tr.observe(t, b, gap)
        series = [(t, 1.0 if b else 0.0) for t, b in pts]
        now = pts[-1][0]
        run = trailing_run(series, lambda v: v > 0.5, now, gap)
        for window in (0, 30, 60):
            assert tr.fires(window, tol) == should_fire(run, window, tol)
            assert tr.clears(window, tol) == should_resolve(run, window, tol)
        assert tr.fresh(now, gap) and not tr.fresh(now + timedelta(seconds=gap + 1), gap)


def test_run_tracker_json_roundtrip() -> None:
    tr = RunTracker()
    tr.observe(T0, True, 40)
    tr.observe(T0 + timedelta(seconds=15), True, 40)
    assert RunTracker.from_json(tr.to_json()) == tr
    assert RunTracker.from_json(RunTracker().to_json()) == RunTracker()


# --------------------------------------------------------------------------- safety


def test_only_read_only_playbooks_may_react_to_statistical_alerts() -> None:
    by_key = {lp.playbook.key: lp.playbook for lp in load_playbooks(ROOT / "deploy" / "playbooks")}
    safe = {k for k, p in by_key.items() if p.statistically_safe}
    assert safe == {"collect_diagnostics"}
    for destructive in (
        "kill_cpu_hog",
        "kill_mem_hog",
        "cleanup_old_logs",
        "restart_failed_service",
    ):
        assert not by_key[destructive].statistically_safe
    assert "adaptive" in STATISTICAL_DETECTORS and "static" not in STATISTICAL_DETECTORS
