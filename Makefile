COMPOSE = docker compose --env-file .env -f deploy/docker-compose.yml
UV = uv run --directory backend

.PHONY: up down logs test lint fmt migrate

up: deploy/.env
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=100

# Tests use the real compose database (db must be up: `make up`).
test:
	$(UV) pytest -v

lint:
	$(UV) ruff check . && $(UV) ruff format --check .

fmt:
	$(UV) ruff check --fix . && $(UV) ruff format .

migrate:
	$(COMPOSE) run --rm backend alembic upgrade head

# Lets plain `docker compose -f deploy/docker-compose.yml ...` find the root .env.
deploy/.env:
	ln -s ../.env deploy/.env
