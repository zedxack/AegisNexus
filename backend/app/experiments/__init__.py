"""Evaluation framework (Stage 7, ADR 0007): fault injection runner, ground truth, metrics, reports.

Runs on the HOST (`cd backend && uv run python -m app.experiments ...`) because it drives the
testbed containers through `docker exec`.
"""
