COMPOSE = docker compose --env-file .env -f deploy/docker-compose.yml
UV = uv run --directory backend
UV_AGENT = uv run --directory agent
UV_VOICE = uv run --directory voice
# the proxy container runs as the operator's uid (private key stays mode 600), see deploy/docker-compose.yml
export PROXY_UID := $(shell id -u)
export PROXY_GID := $(shell id -g)
# A changed Caddyfile must reach a running proxy: the hash is a label, so `make up` recreates the container.
export CADDYFILE_SHA := $(shell sha256sum deploy/caddy/Caddyfile | cut -c1-12)
TESTBED = docker compose -p aegisnexus-testbed --env-file testbed/.env -f deploy/docker-compose.testbed.yml

# Frontend (Stage 10b): Node runs in a container (the host has no Node; the runtime image has none).
NODE_IMAGE = node:24-alpine
NODE_RUN = docker run --rm -u $$(id -u):$$(id -g) -e HOME=/tmp -e npm_config_cache=/tmp/.npm -v $(CURDIR)/frontend:/app -w /app

.PHONY: up down logs test test-roles cli lint fmt migrate testbed-up testbed-down testbed-enroll fault hooks typecheck experiment experiment-baseline experiment-report assistant-eval assistant-eval-learning-v2
.PHONY: frontend-install frontend-dev frontend-lint frontend-typecheck frontend-test frontend-build frontend-audit frontend-e2e e2e-assistant
.PHONY: assistant-up assistant-down assistant-logs voice-models voice-up voice-down test-assistant backup backup-verify backup-status restore-test certs

up: deploy/.env deploy/certs/server.pem
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=100

# Tests use the real compose Postgres (separate aegisnexus_test DB); the agent integration
# test also needs the running backend. Both require `make up` first.
test:
	$(UV) pytest -v -rs --cov=app --cov-report=term --cov-report=xml
	$(MAKE) test-roles
	$(UV_AGENT) pytest -v --cov=aegis_agent --cov-report=term --cov-report=xml
	$(UV_VOICE) pytest -v -rs
	PYTHONPATH="$(CURDIR)/backend:$(CURDIR)/agent" $(UV) pytest -c pyproject.toml -q ../experiments/load/test_measurement.py
	$(MAKE) frontend-test

# Operator CLI (Stage 12b): one-shot container with the owner's credentials, e.g. make cli ARGS="servers list"
ARGS ?=
cli:
	$(COMPOSE) run --rm cli $(ARGS)

# Stage 12b (G10): the API test modules again, the application's engine running as aegis_backend
# (fixtures stay the owner): a missing grant fails here as it would in the deployed backend.
ROLE_TESTS := tests/test_health.py tests/test_auth_api.py tests/test_dashboard_api.py \
	tests/test_control_api.py tests/test_stream_api.py tests/test_ingest.py tests/test_commands.py \
	tests/test_web.py tests/test_assistant_api.py tests/test_assistant_knowledge.py \
	tests/test_assistant_chat.py tests/test_assistant_voice.py
test-roles:
	AEGIS_TEST_APP_ROLE=aegis_backend $(UV) pytest -q -p no:cacheprovider $(ROLE_TESTS)

typecheck:
	$(UV) mypy
	$(UV_AGENT) mypy
	$(UV_VOICE) mypy
	$(MAKE) frontend-typecheck

# Installs the git pre-commit hook (needs `uv tool install pre-commit` or pipx once).
hooks:
	pre-commit install

lint:
	$(UV) ruff check . && $(UV) ruff format --check .
	$(UV_AGENT) ruff check . && $(UV_AGENT) ruff format --check .
	$(UV_VOICE) ruff check . && $(UV_VOICE) ruff format --check .
	$(MAKE) frontend-lint

fmt:
	$(UV) ruff check --fix . && $(UV) ruff format .
	$(UV_AGENT) ruff check --fix . && $(UV_AGENT) ruff format .
	$(UV_VOICE) ruff check --fix . && $(UV_VOICE) ruff format .

migrate:
	$(COMPOSE) run --rm migrate

# Testbed: 3 service+agent containers on the main stack's network (needs `make up` first).
testbed-enroll:
	./scripts/testbed-enroll.sh

testbed-up: testbed/.env
	$(TESTBED) up -d --build

testbed-down:
	$(TESTBED) down

testbed/.env:
	@echo "testbed/.env missing: run 'make testbed-enroll' first" >&2; exit 1

# Lets plain `docker compose -f deploy/docker-compose.yml ...` find the root .env.
deploy/.env:
	ln -s ../.env deploy/.env

# make fault NODE=web-01 KIND=cpu SECONDS=60   (see scripts/fault.sh)
NODE ?= web-01
KIND ?= cpu
SECONDS ?= 60
fault:
	./scripts/fault.sh $(NODE) $(KIND) $(SECONDS)

# Defence demo (docs/demo.md): is everything ready? Reads only.
.PHONY: demo-check
demo-check:
	@scripts/demo-check.sh

# Experiments (Stage 7, docs/experiments.md). Runs in the BACKGROUND (nohup), log in experiments/logs/.
#   make experiment PLAN=baseline REPEAT=5 MODE=detection
#   make experiment-baseline          (detection, then full, one after the other)
#   make experiment-report RUN=<run id>
PLAN ?= smoke
REPEAT ?= 1
MODE ?= detection
# Keep the laptop awake while an experiment runs (a suspend invalidates the running injection;
# the runner also detects it and re-queues, but sleeping wastes hours).
# Probed, not just looked up: under WSL2 systemd-inhibit exists but polkit refuses it without interactive authentication
# ("Access denied"), which would abort the run at once. Then INHIBIT is empty: disable Windows sleep by hand.
INHIBIT := $(shell systemd-inhibit --what=sleep:idle:handle-lid-switch --who=aegisnexus --why=probe true >/dev/null 2>&1 && echo systemd-inhibit --what=sleep:idle:handle-lid-switch --who=aegisnexus --why=experiment)
EXPERIMENTS = $(INHIBIT) uv run --directory backend python -m app.experiments
experiment:
	@mkdir -p experiments/logs
	@log=experiments/logs/$(PLAN)-$(MODE)-$$(date -u +%Y%m%dT%H%M%SZ).log; \
	nohup setsid sh -c '$(EXPERIMENTS) run --plan $(PLAN) --repeat $(REPEAT) --mode $(MODE)' > $$PWD/$$log 2>&1 & \
	echo "started in background; follow with: tail -f $$log"

experiment-baseline:
	@mkdir -p experiments/logs
	@log=experiments/logs/baseline-both-$$(date -u +%Y%m%dT%H%M%SZ).log; \
	nohup setsid sh -c '$(EXPERIMENTS) run --plan baseline --repeat 5 --mode detection; $(EXPERIMENTS) run --plan baseline --repeat 5 --mode full' > $$PWD/$$log 2>&1 & \
	echo "started in background; follow with: tail -f $$log"

# Assistant evaluation (Stage 11a-3; 11a-4 v2: dev2|test2): SPLIT=dev|test|dev2|test2, OUT=<result dir> resumes a run.
SPLIT ?= dev
OUT ?=
EVAL_INHIBIT := $(subst --why=experiment,--why=assistant-eval,$(INHIBIT))
assistant-eval:
	@mkdir -p experiments/logs
	@log=experiments/logs/assistant-eval-$(SPLIT)-$$(date -u +%Y%m%dT%H%M%SZ).log; \
	nohup setsid $(EVAL_INHIBIT) bash experiments/assistant-eval/run.sh $(SPLIT) $(OUT) > $$PWD/$$log 2>&1 & \
	echo "started in background; follow with: tail -f $$log"

# Stage 12b: the closed learning v2 set (docs/assistant/eval/learning-v2/README.md s.5): once per arm,
# only after the freeze; the harness refuses otherwise. Tuning runs: make assistant-eval SPLIT=learning-dev-on
ARM ?=
assistant-eval-learning-v2:
	@[ "$(ARM)" = off ] || [ "$(ARM)" = on ] || { echo "ARM=off|on" >&2; exit 2; }
	$(MAKE) assistant-eval SPLIT=learning-v2-$(ARM)

RUN ?=
experiment-report:
	$(EXPERIMENTS) report $(RUN)

# --- frontend (Stage 10b) ------------------------------------------------------------------
frontend/node_modules: frontend/package-lock.json
	$(NODE_RUN) $(NODE_IMAGE) npm ci --no-audit --no-fund
	@touch $@

frontend-install:
	$(NODE_RUN) $(NODE_IMAGE) npm ci --no-audit --no-fund

# Dev server on http://127.0.0.1:5173; /api (and the SSE stream) is proxied to the running
# backend (`make up`), so the browser sees one origin exactly like production.
frontend-dev: frontend/node_modules
	$(NODE_RUN) -it --network host $(NODE_IMAGE) npm run dev

frontend-lint: frontend/node_modules
	$(NODE_RUN) $(NODE_IMAGE) npm run lint

frontend-typecheck: frontend/node_modules
	$(NODE_RUN) $(NODE_IMAGE) npm run typecheck

frontend-test: frontend/node_modules
	$(NODE_RUN) $(NODE_IMAGE) npm test

frontend-build: frontend/node_modules
	$(NODE_RUN) $(NODE_IMAGE) npm run build

frontend-audit: frontend/node_modules
	$(NODE_RUN) $(NODE_IMAGE) npm audit --audit-level=high

# Real-stack browser test + screenshots (needs make up + make testbed-up; ~15-25 min).
frontend-e2e: frontend/node_modules
	./scripts/e2e-frontend.sh

# The same harness with the real local model (needs make assistant-up); skipped in CI with a reason.
e2e-assistant:
	ASSISTANT=1 ./scripts/e2e-frontend.sh

# Assistant (Stage 11, ADR 0011). Model containers live in compose profile "assistant": `make up`
# never starts them. Models are fetched once, checksum-verified (experiments/assistant-spike).
ASSISTANT_MODELS = deploy/models/qwen35-4b/Qwen3.5-4B-Q4_K_M.gguf deploy/models/nomic-embed-v2/nomic-embed-text-v2-moe-q8_0.gguf
ASSISTANT_COMPOSE = $(COMPOSE) --profile assistant

assistant-up:
	@for f in $(ASSISTANT_MODELS); do \
	  if [ ! -f "$$f" ]; then \
	    echo "assistant: model file missing: $$f" >&2; \
	    echo "  fetch it once (internet, checksum-verified): experiments/assistant-spike/fetch-models.sh $$(basename $$(dirname $$f))" >&2; \
	    exit 1; \
	  fi; \
	done
	$(ASSISTANT_COMPOSE) up -d --wait assistant-llm assistant-embed
	$(COMPOSE) run --rm -T cli assistant warmup

# `stop` keeps the containers (nothing is deleted); `make assistant-up` starts them again.
assistant-down:
	$(ASSISTANT_COMPOSE) stop assistant-llm assistant-embed

assistant-logs:
	$(ASSISTANT_COMPOSE) logs -f --tail=100 assistant-llm assistant-embed

# Speech for the assistant page (ADR 0012), optional and offline: models once, then the service.
# The page shows the microphone only with ASSISTANT_VOICE_ENABLED=true in .env.
VOICE_MODELS = $(shell grep -v '^\#' voice/models.lock | awk '{print "deploy/models/" $$4}')
VOICE_COMPOSE = $(COMPOSE) --profile voice

voice-models:
	LOCK=voice/models.lock experiments/assistant-spike/fetch-models.sh

voice-up:
	@for f in $(VOICE_MODELS); do \
	  if [ ! -f "$$f" ]; then echo "voice: model file missing: $$f (fetch once: make voice-models)" >&2; exit 1; fi; \
	done
	$(VOICE_COMPOSE) up -d --build --wait assistant-voice

voice-down:
	$(VOICE_COMPOSE) stop assistant-voice

# Model integration tests (real llama-server, 5 questions). Needs `make up` + `make assistant-up`.
# The host reaches the internal-network containers by their bridge IP. Without a model (CI) these
# tests are skipped with the reason printed (-rs).
ASSISTANT_IP = docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'
test-assistant:
	ASSISTANT_LLM_URL=http://$$($(ASSISTANT_IP) aegisnexus-assistant-llm-1):8080 \
	ASSISTANT_EMBED_URL=http://$$($(ASSISTANT_IP) aegisnexus-assistant-embed-1):8080 \
	$(UV) pytest -v -m assistant_model -rs

# Stage 12a/12c: database backup (docs/backup.md). One verified set per run in BACKUP_DIR (default
# backups/): BACKUP_DIR/aegis-<id>/ with dump, globals, tables.tsv, privileges.txt, MANIFEST (SHA-256).
backup:
	scripts/backup.sh

# Checks a set's manifest, sizes and SHA-256, and the dump's table of contents (no database touched).
# Default: the newest set; `make backup-verify BACKUP_SET=<id or directory>` for another one.
backup-verify:
	scripts/backup-verify.sh $(if $(BACKUP_SET),"$(BACKUP_SET)")

# VALID / STALE / CORRUPTED / INCOMPLETE / LEGACY_UNVERIFIED / NO_BACKUP of BACKUP_DIR (files only).
backup-status:
	scripts/backup-status.sh

# Restores a verified set into a disposable, network-less PostgreSQL container (never the live one),
# checks data, owners, ACLs and roles against the manifest, removes the container. BACKUP_SET= as above.
restore-test:
	scripts/restore-test.sh $(if $(BACKUP_SET),"$(BACKUP_SET)")

# Stage 12c B2. The CLI uses the existing uv-managed Python without syncing dependencies.
OFFSITE_PYTHON = uv run --no-project --no-python-downloads --offline --python 3.12 python

.PHONY: backup-keygen backup-offsite restore-test-offsite backup-offsite-extract
backup-keygen:
	$(OFFSITE_PYTHON) scripts/offsite-backup.py keygen

backup-offsite:
	$(OFFSITE_PYTHON) scripts/offsite-backup.py copy

restore-test-offsite:
	$(OFFSITE_PYTHON) scripts/offsite-backup.py restore-test

backup-offsite-extract:
	$(OFFSITE_PYTHON) scripts/offsite-backup.py extract

# Stage 12a: local CA + server certificate for the HTTPS proxy (docs/security.md). `make certs RENEW=1`
# issues a new server certificate; extra names: CERT_HOSTS="aegis.lan,192.168.1.20".
certs deploy/certs/server.pem:
	scripts/gen-certs.sh $(if $(RENEW),--renew,)
