# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow SemVer
(`0.<stage>.0` while the thesis system is under construction).

## [Unreleased]

## [0.5.0] - 2026-11-29

### Added
- Agent command channel (ADR 0005): `commands` table (migration 0004), agent endpoints
  `POST /api/v1/agent/commands/poll` (atomic lease, `FOR UPDATE SKIP LOCKED`) and
  `POST /api/v1/agent/commands/{id}/result` (idempotent, late results recorded), command type
  registry with strict Pydantic params, maintenance job that expires / times out commands,
  full audit trail, CLI `commands send|list|show`.
- Delivery is at-most-once: a leased command is never dispatched again.
- Agent: separate command-poll task (default 5 s), local default-deny action policy in
  `agent.yml` (`actions:`), typed actions `diagnostics.collect`, `service.restart` (exec and
  systemd methods), `disk.cleanup`, `process.kill_top`; dry-run for all; per-command timeout that
  kills the process group; result buffer (last 50) with retry while the backend is down.
- Testbed agents got per-node action policies (web-01: all four, db-01/file-01: diagnostics +
  service.restart).
- `docs/actions.md`, `docs/thesis/05-command-channel.md`.

### Changed
- CI: `push` only on `main` (plus `pull_request`), all actions pinned to commit SHAs.
- Telegram "resolved" text states when the last alert was closed for lack of data (`no_data`).
- Agent process check ignores zombie processes.
- `run_maintenance` accepts an injectable clock/sleep; the startup-grace test now drives a virtual
  clock instead of sleeping.

## [0.4.0] - 2026-11-29

### Added
- Stage 4 quality foundation: GitHub Actions CI (lint, typecheck, test with coverage,
  security: pip-audit + gitleaks, non-blocking Trivy), strict mypy for backend and agent,
  pre-commit hooks (`make hooks`), Dependabot, PR template, `docs/workflow.md`.
- Analyzer: firing alerts whose series has had no samples for `STALE_ALERT_SECONDS`
  (default 600) while the server is online are resolved with `details.reason = "no_data"`.
- `make fault NODE=... KIND=... SECONDS=...` wrapping `scripts/fault.sh`.
- Claude Code project setup: `.claude/settings.json` (format/lint hook), `/verify` command,
  `reviewer` subagent. Thesis notes in `docs/thesis/`.

### Changed
- Offline detection waits a startup grace period (`OFFLINE_AFTER_SECONDS` + one check interval
  after process start), so a backend restart does not mark every server offline.
- Roadmap rewritten for stages 4-12.

## [0.3.0] - 2026-11-29

### Added
- Analyzer process (`python -m app.analyzer`, single instance via advisory lock): static YAML
  threshold rules, sustained-breach windows with hysteresis, alerts with fingerprint dedup,
  incidents (one open per server), heartbeat rule `server_offline`.
- Notification outbox and Telegram notifier (retry with backoff, `disabled` when unconfigured).
- Operator CLI: `alerts list`, `incidents list|show`.
- `scripts/fault.sh` fault injection (cpu, mem, disk, stop-service), agent `extra_disk_mounts`,
  `analyzer` compose service, ADR 0004.

### Changed
- Ingest accepts valid samples of a batch and rejects only out-of-range ones (partial accept);
  1 MiB body limit (413).

### Fixed
- 2 s tolerance for sample-timestamp jitter in the `for_seconds` window.
- `fault.sh stop-service` selects the process by `ps` comm.

## [0.2.0] - 2026-11-29

### Added
- Agent (psutil + cgroup v2 collectors, 15 s interval, buffered HTTPS sender with token).
- Metric ingestion API, metric catalog, maintenance loop (partitions, retention, offline
  detection), server enrollment CLI.
- Three-container testbed (nginx, postgres, httpd, each with an agent); ADR 0003; agent README.

## [0.1.0] - 2026-11-29

### Added
- Data model: servers, metric_samples (daily partitions), alerts, incidents, playbooks, actions,
  audit_logs; hand-written Alembic migration; partition management service and CLI; ADR 0002;
  database reference (Uzbek). Separate test database.

## [0.0.0] - 2026-11-29

### Added
- Monorepo foundation: FastAPI skeleton with `/api/v1/health`, async Alembic, Docker Compose
  (PostgreSQL 18, one-shot migrate service), Makefile, pytest against the real database,
  README, architecture and ADR 0001 (Uzbek).
