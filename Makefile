COMPOSE = docker compose --env-file .env -f deploy/docker-compose.yml
UV = uv run --directory backend
UV_AGENT = uv run --directory agent
TESTBED = docker compose -p aegisnexus-testbed --env-file testbed/.env -f deploy/docker-compose.testbed.yml

.PHONY: up down logs test lint fmt migrate testbed-up testbed-down testbed-enroll fault hooks typecheck experiment experiment-baseline experiment-report

up: deploy/.env
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=100

# Tests use the real compose Postgres (separate aegisnexus_test DB); the agent integration
# test also needs the running backend. Both require `make up` first.
test:
	$(UV) pytest -v --cov=app --cov-report=term --cov-report=xml
	$(UV_AGENT) pytest -v --cov=aegis_agent --cov-report=term --cov-report=xml

typecheck:
	$(UV) mypy
	$(UV_AGENT) mypy

# Installs the git pre-commit hook (needs `uv tool install pre-commit` or pipx once).
hooks:
	pre-commit install

lint:
	$(UV) ruff check . && $(UV) ruff format --check .
	$(UV_AGENT) ruff check . && $(UV_AGENT) ruff format --check .

fmt:
	$(UV) ruff check --fix . && $(UV) ruff format .
	$(UV_AGENT) ruff check --fix . && $(UV_AGENT) ruff format .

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

# Experiments (Stage 7, docs/experiments.md). Runs in the BACKGROUND (nohup), log in experiments/logs/.
#   make experiment PLAN=baseline REPEAT=5 MODE=detection
#   make experiment-baseline          (detection, then full, one after the other)
#   make experiment-report RUN=<run id>
PLAN ?= smoke
REPEAT ?= 1
MODE ?= detection
# Keep the laptop awake while an experiment runs (a suspend invalidates the running injection;
# the runner also detects it and re-queues, but sleeping wastes hours).
INHIBIT := $(shell command -v systemd-inhibit >/dev/null 2>&1 && echo systemd-inhibit --what=sleep:idle:handle-lid-switch --who=aegisnexus --why=experiment)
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

RUN ?=
experiment-report:
	$(EXPERIMENTS) report $(RUN)
