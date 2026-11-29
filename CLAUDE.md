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

Roadmap: docs/roadmap.md (Stages 0–6). Current: Stage 1 (database core).

## Fixed tech decisions (do not change without asking the user)
- Python 3.12 (Docker + `uv`; never system Python 3.14)
- FastAPI, Pydantic v2, SQLAlchemy 2.x async + asyncpg, Alembic
- PostgreSQL 18 (official image; volume mounted at /var/lib/postgresql)
- uv, ruff, pytest; Docker Compose; config via .env (commit only .env.example)
- Code, identifiers, code comments: English. README and docs/: Uzbek (Latin script).
- Dev machine is lightweight (i5-6200U, 14 GB, no GPU). Apt mirror is Yandex; Docker Hub works.

## Layout
```
backend/   app/{api,core,db,models,schemas,services}, alembic/, tests/, Dockerfile, pyproject.toml
deploy/    docker-compose.yml
docs/      architecture.md, roadmap.md, decisions/ (ADRs)
scripts/
```
Do not create agent/analyzer/testbed/modules folders before their stage.

## Commands
- `make up` / `down` / `logs` — compose stack (postgres + backend)
- `make test` — pytest against the REAL compose Postgres, but a separate `aegisnexus_test` DB (needs `make up` first; no mocks)
- `make lint` / `make fmt` — ruff
- `make migrate` — alembic upgrade head (in container); `make up` also runs it via the one-shot `migrate` service
- Host-side: `cd backend && uv run <cmd>`; host reads repo-root `.env` (POSTGRES_HOST=localhost)

## WORKING RULES
- No illusions: never claim something works unless you ran it. Every claim in a report is backed by actual command output.
- No mocks/fakes/placeholder "TODO later" code presented as done. If something is not done, say so.
- Stay in scope of the current stage. Useful out-of-scope ideas go under "Suggestions", not into code.
- If a download/install fails, stop and report the exact error. No workarounds that change the architecture.
- Never commit secrets. `.env` stays untracked.
- Git: Stage work on `stage-N/<name>` branches, small conventional commits (feat:, chore:, docs:, test:). Push main and the branch to origin. Never merge into main yourself; the user merges after review.
- Final stage reports are in Uzbek: done list, tree, real command outputs, problems/open questions, suggestions. Then STOP and wait for review; do not start the next stage.
