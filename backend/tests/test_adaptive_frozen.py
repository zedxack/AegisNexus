"""deploy/rules/adaptive.yml holds exactly the parameters the tuning run selected."""

import json
from pathlib import Path

from app.analyzer.adaptive.config import load_config
from app.experiments import tuning as t

ROOT = Path(__file__).resolve().parents[2]
RES = ROOT / "experiments" / "results" / "tuning-01a23039"


def test_shipped_config_equals_selection_applied_to_initial() -> None:
    sel = json.loads((RES / "selection.json").read_text())
    chosen = t.Params(**sel["chosen"])
    initial = load_config(RES / "adaptive.initial.yml")
    t.assert_base_is_initial(initial)
    assert load_config(ROOT / "deploy" / "rules" / "adaptive.yml") == t.apply_params(
        initial, chosen
    )
    assert sel["fp_budget_per_hour"] == t.FP_BUDGET_PER_HOUR
    assert sel["configurations"] == len(t.grid())
