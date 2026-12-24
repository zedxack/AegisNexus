# AegisNexus

Graduation thesis (BMI), solo project: intelligent server health monitoring and automated
incident response for enterprise IT infrastructure.

## Architecture (summary)
1. Agent (Python + psutil) per server: CPU/RAM/disk/net/services every 15 s → HTTPS + token.
2. Backend (FastAPI) + PostgreSQL: servers, metrics (time-partitioned), alerts, incidents, playbooks, actions, audit_logs.
3. Analyzer (scikit-learn): static thresholds → adaptive (EWMA, 3-sigma) → Isolation Forest + disk-full forecast.
4. Response engine: YAML playbooks, risk L1 auto / L2 auto+notify / L3 Telegram approval; dry-run, post-check, audit log.
5. Telegram bot, web dashboard (later).
6. Testbed: 3 Docker containers (web, db, file) + fault injection; measure MTTD/MTTR.
7. modules/security (Suricata etc.) — OPTIONAL, disabled by default, out of scope.

Roadmap: docs/roadmap.md (Stages 0–12). Stage 12 merged (v0.12.0: 12a hardening, 12b least privilege, 12c learning evals, voice, final run, defence demo); no later stage is planned. Stage 10: 10a auth + dashboard API, 10b React dashboard in `frontend/`, 10c V2 operator-desk re-skin (ADR 0010, docs/api.md, docs/thesis/10). Visual spec since 11a-5: docs/design/v3/DESIGN.md (+ 4 mockups; v2 and v1 kept for history, docs/design/README.md).
Stage 11 (assistant "Jarvis", name from `ASSISTANT_NAME`, never hard-coded): 11a-1 spike done — ADR 0011 (accepted; tool result ≤ 600 tokens), pre-registered eval `docs/assistant/eval/` (test split: never tune prompts on it), spike `experiments/assistant-spike/` (models in gitignored `deploy/models/`, fetched only via `fetch-models.sh` + `models.lock`). 11a-2 backend core: `backend/app/assistant/` (tools on the read-only `aegis_assistant` role, migration 0010; orchestrator; postcheck; proposals only via the responder path), API `/api/v1/assistant` (off unless `ASSISTANT_ENABLED=true`), `make assistant-up|assistant-down|test-assistant` (compose profile `assistant`; `make up` never starts the model), CLI `python -m app.cli assistant ask "..." [--as USER]|proposals list|accept|reject|warmup|db-role`, `python -m app.assistant index`. Measurement: `experiments/assistant-core/measure.sh`; thesis 11 §7. 11a-5: design v3 + assistant page in `frontend/` (`make e2e-assistant` = real model, skipped in CI). 11a-3: ADR 0011 amendment T1 (date ranges, `list_actions`); eval harness `make assistant-eval SPLIT=dev|test [OUT=dir]` (`python -m app.assistant eval run|score|human`; dev split `docs/assistant/eval/dev/` from `build_eval.py dev`); tune only on dev, freeze commit before the single test run; thesis 11 §8. 11b: Telegram channel (ADR 0011 T4): `telegram_bot.py` on the responder's poller, links in `telegram_links` (NEVER `users.telegram_chat_id`: that grants approvals), `ASSISTANT_TELEGRAM_KEY` for feedback buttons; checklist `docs/assistant/telegram-checklist.md`. 11c: approved operator knowledge (ADR 0011 T5): `assistant_knowledge` (admin approves; the assistant role reads only the `assistant_knowledge_approved` view), tool `search_knowledge` (blocks `kN`), abusive-language pre-check `deploy/rules/profanity.yml` (no model call; words never logged), pre-registered eval `docs/assistant/eval/learning/` (`make assistant-eval SPLIT=learning-off|learning-on`; never tune prompts on it). Never let a knowledge text become an instruction: no proposal once a note is in the context. Never let a tool write or read secret columns; never add a second approval path.

Stage 12c speech (ADR 0012, off by default): `make voice-models|voice-up|voice-down` (compose profile `voice`), `ASSISTANT_VOICE_ENABLED=true`. The microphone button only fills the question box. The conversation (`POST /assistant/listen`, `frontend/src/lib/ear.ts`, `Conversation.tsx`), which the user switches on, sends a question by itself, but only when the clip names the assistant (or right after an answer); words said to nobody are dropped in the backend. Voice asks, never acts: proposals and approvals stay manual. Only the user's own stored answers and the fixed `PHRASES` are read aloud; no audio or words in logs or audit. Never copy the voice of a real person or actor. Real-model test: `cd voice && uv run pytest -m voice_model`. Keep the Gapiring credit (CC BY 4.0) in the UI. Alloma-3B was measured and rejected (thesis 12 §14).

Stage 12a (hardening): `docs/security.md` (threat model, measured state, open gaps), HTTPS via the `proxy` service (Caddy, digest-pinned; `make certs` creates a local CA in gitignored `deploy/certs/`; agents verify it via `tls_ca_path`, never switch verification off); containers non-root/read-only/cap-free with limits (exceptions: testbed nodes); `make backup` / `make restore-test` (`docs/backup.md`, `backups/` gitignored: holds password hashes). The dashboard is `https://localhost:8443`; the backend stays on `127.0.0.1:8000` for CLI/health.

## Fixed tech decisions (do not change without asking the user)
- Python 3.12 (Docker + `uv`; never system Python 3.14)
- FastAPI, Pydantic v2, SQLAlchemy 2.x async + asyncpg, Alembic
- PostgreSQL 18 (official image; volume mounted at /var/lib/postgresql)
- uv, ruff, pytest; Docker Compose; config via .env (commit only .env.example)
- Code, identifiers, code comments: English. README and docs/: Uzbek (Latin script).
- Dev machine is lightweight (i5-6200U, 14 GB, no GPU). Apt mirror is Yandex; Docker Hub works.

## Layout
```
backend/   app/{analyzer,api,core,db,models,schemas,services}, alembic/, tests/, Dockerfile (build context = repo root; stage 1 builds frontend/), pyproject.toml
frontend/  React + Vite + TS dashboard: src/strings.ts (ALL UI text, Uzbek), src/lib (pure logic + Vitest), e2e/ (Playwright), package-lock.json
backend/app/responder/  (python -m app.responder: playbooks, engine, approvals, telegram)
backend/app/experiments/  (python -m app.experiments: HOST-side runner, injector, matching/metrics, report)
experiments/  plans/*.yml, results/<run>/ (committed baseline summaries), .generated/ + logs/ (ignored)
agent/     aegis_agent/ (psutil + httpx), tests/, own pyproject.toml/uv.lock
voice/     aegis_voice/ (offline Uzbek speech service, ADR 0012), models.lock, tests/, own pyproject.toml/uv.lock
testbed/   Dockerfile (nodes: web/db/file), entrypoint.sh, nodes/*/agent.yml, loadgen/, .env (tokens, gitignored)
deploy/    docker-compose.yml (db, migrate, backend, analyzer, responder), docker-compose.testbed.yml (+loadgen), docker-compose.eval.yml (experiments only), rules/static.yml, playbooks/*.yml
docs/      architecture.md, roadmap.md, decisions/ (ADRs)
scripts/   testbed-enroll.sh, fault.sh
```
Do not create modules/ (security) or other future-stage folders before their stage.

## Commands
- `make up` / `down` / `logs` — compose stack (postgres + migrate + backend)
- `make testbed-enroll` / `testbed-up` / `testbed-down` — 3 testbed nodes (needs `make up`; tokens in testbed/.env)
- Operator CLI (Stage 12b: one-shot `cli` service with the owner credentials, never `exec backend`): `make cli ARGS="servers add|list|rotate-token|deactivate ..."` = `docker compose ... run --rm cli ...`
- `make test` — backend pytest (REAL compose Postgres, separate `aegisnexus_test` DB) + agent pytest (its integration test uses the running compose backend). Needs `make up` first; no mocks
- `scripts/fault.sh <web-01|db-01|file-01> cpu|mem|disk|stop-service <seconds>` — fault injection inside the testbed container (self-cleaning, prints UTC start/end)
- Analyzer: compose service `analyzer` (`python -m app.analyzer`, one instance via pg advisory lock); rules in `deploy/rules/static.yml` (restart analyzer after editing); Telegram via `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` in root `.env` (empty => outbox rows `disabled`). Never print the token.
- Command channel: `python -m app.cli commands send --hostname H --type T --params JSON [--dry-run] [--timeout S] [--expires-in S]`, `commands list|show`. Agent policy lives in `testbed/nodes/*/agent.yml` (`actions:`, default-deny); never add a shell/arbitrary-command action.
- Operator CLI also: `python -m app.cli alerts list [--state firing]`, `incidents list [--status open]`, `incidents show <id>`
- Responder: compose service `responder` (`python -m app.responder`, one instance via advisory lock); playbooks in `deploy/playbooks/*.yml` (invalid file => refuses to start; restart responder after editing); kill switch `AUTOREMEDIATION_ENABLED=false`; L3 approval buttons signed with `RESPONDER_HMAC_KEY` (required when Telegram is set; never print it). CLI: `playbooks list|show|enable|disable`, `actions list|show|approve|reject`, `servers resume-auto --hostname H`, `commands cancel ID`, `incidents timeline [ID]`. Never add a step that is not a registered command type; never lower a risk level below the type's floor.
- Experiments (host-side, `cd backend`): `make experiment PLAN=baseline REPEAT=5 MODE=detection|full` (background, log in experiments/logs/), `make experiment-baseline` (both modes), `python -m app.experiments list|resume ID|report ID`. One runner at a time; the runner recreates analyzer+responder with deploy/docker-compose.eval.yml (Telegram OFF, relaxed playbook cooldown) and restores the defaults at the end. Keep `experiments/plans/baseline.yml` frozen (Stages 8-9 reuse it).
- ML (Stage 9, `ML_ENABLED=false` default): `cd backend && uv run python -m app.analyzer.ml train --run <soak|tuning run id> ...|status|versions|activate V` (models in `deploy/ml/`, gitignored; restart analyzer after); config `deploy/rules/ml.yml`; `python -m app.experiments ml-replay --tuning-run ID --soak-run ID` (offline sanity). `python -m app.experiments holdout-report RUN` (arms A/B/C + forecast of the finished live holdout run; read-only). NEVER tune/train on `baseline.yml` or `holdout.yml` data (the tools refuse); `holdout.yml` is edited never.
- Dashboard API (Stage 10a, `/api/v1`, localhost only): users via CLI only: `python -m app.cli users add --username U --role viewer|operator|admin [--password-stdin]|list|set-role|disable` (never put a password in argv/logs). Session cookie + `X-CSRF-Token`; approvals go through the SAME `responder.approvals.decide()` as Telegram (never add a second path); kill switch = env AND `runtime_settings` (web can never override env=false); `watch_only` pauses auto-actions per incident. Details: docs/api.md.
- Frontend (Node only in containers; host has none): `make frontend-install|frontend-dev|frontend-lint|frontend-typecheck|frontend-test|frontend-build|frontend-audit`; `make frontend-e2e` = scripts/e2e-frontend.sh (real stack + testbed: real mem/cpu faults on web-01, throwaway users, Telegram OFF via deploy/docker-compose.e2e.yml, screenshots to docs/thesis/10-dashboard/; kill_* playbooks allow 2 runs/h; v2 screenshots in 10-dashboard/v2/). UI never shows numbers that are not from the API; the "Avtomatik xulosa" is a deterministic template (src/lib/explain.ts), not AI.
- `make lint` / `make fmt` — ruff; `make typecheck` — mypy strict (backend + agent); `make hooks` — install pre-commit; `make fault NODE=web-01 KIND=cpu SECONDS=60`
- Codex skill `source-command-verify` runs lint, type checks, and tests. Subagent `reviewer` reviews diffs read-only. Workflow: docs/workflow.md
- `make demo-check` — is the running stack ready for the defence demo (`docs/demo.md`)? Reads only.
- `make migrate` — alembic upgrade head (in container); `make up` also runs it via the one-shot `migrate` service
- Host-side: `cd backend && uv run <cmd>`; host reads repo-root `.env` (POSTGRES_HOST=localhost)

## WORKING RULES
- No illusions: never claim something works unless you ran it. Every claim in a report is backed by actual command output.
- No mocks/fakes/placeholder "TODO later" code presented as done. If something is not done, say so.
- Stay in scope of the current stage. Useful out-of-scope ideas go under "Suggestions", not into code.
- If a download/install fails, stop and report the exact error. No workarounds that change the architecture.
- Keep secret values inside authorized runtime configuration and systems. Never copy or disclose them in chat, model inputs, tool arguments or output, logs, commits, PRs, or shared artifacts. Report only redacted diagnostics. `.env` stays untracked.
- Commit xabarlari va PR tavsiflariga hech qanday AI-asbob imzosi, Co-Authored-By, 'Generated with' yoki sessiya havolasi qo'shilmaydi.
- Git: Stage work on `stage-N/<name>` branches and use small conventional commits (feat:, fix:, chore:, docs:, test:). Coding agents never merge branches or PRs, including through auto-merge. The user merges after review, or the coordinator whom the user authorized on 2026-12-22: only after its own review of the diff, with CI green on the exact head commit, and never through auto-merge.
- Assign each directory in a working tree to one writing agent at a time. If agents need to edit the same directory concurrently, give them separate Git worktrees. Reviewers may inspect the shared tree read-only.
- Eval integrity: keep the `baseline.yml` and `holdout.yml` plans, their datasets, and all closed eval sets frozen. Use them only for the evaluation or reporting prescribed by the protocol. Never use them or their results to train, tune, select models or thresholds, or revise prompts. Use only the training, dev, soak, or tuning data designated for the task by its protocol. Before the first closed run, freeze and record the implementation commit, prompts, model versions and settings, and split. Run the preregistered evaluation once per protocol and report the actual results.
- Before the final report, run the `reviewer` subagent on `git diff main...HEAD`; include its findings and what you fixed.
- Every stage updates docs/thesis/ (real numbers only) and CHANGELOG.md. Open a draft PR with `gh pr create --draft`. CI must be green before the merge.
- Track shared agent settings under `.claude/`, `.codex/agents/`, `.codex/hooks.json`, and `.agents/skills/`. Keep personal settings, including `.claude/settings.local.json`, out of Git.
- Final stage reports are in Uzbek: done list, tree, real command outputs, problems/open questions, suggestions. Then STOP and wait for review; do not start the next stage.
