"""Adaptive detection (Stage 8, ADR 0008): per-series statistical baselines.

Pure core (no I/O): ``ewma``, ``cusum``, ``flapping``, ``run``, ``detectors``, ``config``.
I/O: ``store`` (detector_state persistence) and ``runner`` (one evaluation cycle).
"""
