from pathlib import Path

import pytest

from app.analyzer.rules import RulesError, load_rules, parse_rules

REPO_RULES = Path(__file__).resolve().parents[2] / "deploy" / "rules" / "static.yml"

VALID = """
rules:
  - key: r1
    metric: cpu.percent
    op: ">"
    threshold: 90
    for_seconds: 60
    clear_for_seconds: 30
    severity: warning
    message_uz: "{server}: CPU {value:.0f}% ({for_seconds} s)"
"""


def test_shipped_default_rules_are_valid() -> None:
    rules = {r.key: r for r in load_rules(REPO_RULES)}
    assert set(rules) == {"cpu_high", "mem_high", "disk_warn", "disk_crit", "service_down"}
    assert rules["cpu_high"].threshold == 90 and rules["cpu_high"].for_seconds == 60
    assert rules["disk_warn"].for_seconds == 30 and rules["disk_crit"].severity == "critical"
    assert rules["service_down"].op == "==" and rules["service_down"].threshold == 0
    assert all(r.label_glob == "*" for r in rules.values())  # default


def test_valid_rule_parses_and_renders() -> None:
    (r,) = parse_rules(VALID)
    assert r.breaches(90.1) and not r.breaches(90)
    assert r.render("web-01", "", 95.4) == "web-01: CPU 95% (60 s)"


@pytest.mark.parametrize(
    ("mutation", "needle"),
    [
        (("metric: cpu.percent", "metric: gpu.temp"), "unknown metric"),
        (('op: ">"', 'op: "!="'), "op"),
        (("for_seconds: 60", "for_seconds: 0"), "for_seconds"),
        (("severity: warning", "severity: fatal"), "severity"),
        (("    clear_for_seconds: 30\n", ""), "clear_for_seconds"),
        (("key: r1", "key: server_offline"), "built-in"),
        (("key: r1", "key: Bad-Key"), "key"),
        (("{server}", "{nonexistent}"), "unknown placeholder"),
        (("{value:.0f}", "{value"), "template"),
        (("threshold: 90", "threshold: 90\n    surprise: 1"), "surprise"),
    ],
)
def test_invalid_rules_are_rejected(mutation: tuple[str, str], needle: str) -> None:
    old, new = mutation
    assert old in VALID
    with pytest.raises(RulesError) as e:
        parse_rules(VALID.replace(old, new))
    assert needle in str(e.value)


def test_duplicate_keys_empty_and_garbage_are_rejected() -> None:
    body = VALID.split("rules:\n")[1]
    with pytest.raises(RulesError, match="duplicate"):
        parse_rules("rules:\n" + body + body)
    with pytest.raises(RulesError):
        parse_rules("rules: []")
    with pytest.raises(RulesError):
        parse_rules("- just\n- a list")
    with pytest.raises(RulesError, match="invalid YAML"):
        parse_rules("rules: [unclosed")


def test_missing_file_is_a_rules_error(tmp_path: Path) -> None:
    with pytest.raises(RulesError, match="cannot read"):
        load_rules(tmp_path / "nope.yml")
