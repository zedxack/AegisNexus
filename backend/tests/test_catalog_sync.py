import importlib.util
from pathlib import Path

from app.core.metric_catalog import METRIC_CATALOG

AGENT_CATALOG = Path(__file__).resolve().parents[2] / "agent" / "aegis_agent" / "catalog.py"


def test_agent_metric_names_match_backend_catalog() -> None:
    spec = importlib.util.spec_from_file_location("agent_catalog", AGENT_CATALOG)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert set(module.METRIC_NAMES) == set(METRIC_CATALOG)
    assert len(module.METRIC_NAMES) == len(set(module.METRIC_NAMES))
