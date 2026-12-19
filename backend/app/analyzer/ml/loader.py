"""Start-up wiring for the independently enabled statistical detectors."""

import logging
from typing import TYPE_CHECKING

from app.analyzer.ml.config import ForecastConfig, load_config
from app.core.config import Settings

if TYPE_CHECKING:
    from app.analyzer.ml.runner import MlRuntime

log = logging.getLogger("aegisnexus.analyzer.ml")


def load_detectors(
    settings: Settings, reserved: frozenset[str]
) -> tuple["MlRuntime | None", ForecastConfig | None]:
    """Load only enabled sections. Invalid active config is a startup error."""
    cfg = (
        load_config(
            settings.ml_file,
            reserved,
            anomaly=settings.ml_enabled,
            forecast=settings.forecast_enabled,
        )
        if settings.ml_enabled or settings.forecast_enabled
        else None
    )
    ml = None
    if cfg and cfg.anomaly is not None:
        from app.analyzer.ml.runner import MlRuntime

        model = None
        if cfg.anomaly.enabled:
            from app.analyzer.ml.model import ModelError, load_model

            try:
                model = load_model(settings.ml_model_dir, settings.ml_model_version)
            except ModelError as e:
                log.error("ml_anomaly is OFF: %s", e)
            else:
                m = model.manifest
                log.info(
                    "ml_anomaly ON: model %s (nodes: %s)", m.version, ", ".join(sorted(m.nodes))
                )
        else:
            log.info("ml_anomaly is OFF (rule disabled)")
        ml = MlRuntime(cfg, model)
    else:
        log.info("Isolation Forest OFF (ML_ENABLED=false or no anomaly rule)")

    forecast = cfg.forecast if cfg and cfg.forecast and cfg.forecast.enabled else None
    if forecast is not None:
        log.info(
            "disk_forecast ON: limit %.0f %%, horizon %.0f s, window %.0f s",
            forecast.limit_percent, forecast.horizon_seconds, forecast.window_seconds,
        )  # fmt: skip
    else:
        log.info("disk_forecast OFF (FORECAST_ENABLED=false or no enabled forecast rule)")
    return ml, forecast
