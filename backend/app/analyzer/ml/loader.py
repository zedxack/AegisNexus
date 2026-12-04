"""Start-up wiring of the ML detectors (only imported when ML_ENABLED=true)."""

import logging

from app.analyzer.ml.config import load_config
from app.analyzer.ml.model import LoadedModel, ModelError, load_model
from app.analyzer.ml.runner import MlRuntime
from app.core.config import Settings

log = logging.getLogger("aegisnexus.analyzer.ml")


def load_runtime(settings: Settings, reserved: frozenset[str]) -> MlRuntime:
    """Raises MlConfigError for an invalid/missing ml.yml (the analyzer refuses to start: the
    operator explicitly asked for ML). A missing/invalid MODEL only switches ml_anomaly off, so a
    bad model file can never take the static rules down with it."""
    cfg = load_config(settings.ml_file, reserved)
    model: LoadedModel | None = None
    if cfg.anomaly and cfg.anomaly.enabled:
        try:
            model = load_model(settings.ml_model_dir, settings.ml_model_version)
        except ModelError as e:
            log.error("ml_anomaly is OFF: %s", e)
        else:
            m = model.manifest
            log.info("ml_anomaly ON: model %s (nodes: %s)", m.version, ", ".join(sorted(m.nodes)))
    if cfg.forecast and cfg.forecast.enabled:
        log.info(
            "disk_forecast ON: limit %.0f %%, horizon %.0f s, window %.0f s",
            cfg.forecast.limit_percent, cfg.forecast.horizon_seconds, cfg.forecast.window_seconds,
        )  # fmt: skip
    return MlRuntime(cfg, model)
