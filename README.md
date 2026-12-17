# AegisNexus

Korxona IT-infratuzilmasida serverlar holatini intellektual monitoring qilish va nosozliklarga
avtomatlashtirilgan javob berish tizimi (bitiruv malakaviy ishi).

Tizim serverlardan metrikalarni yig'adi, anomaliyalarni aniqlaydi (statik va adaptiv
chegaralar, Isolation Forest, diskning to'lish prognozi) va xavf darajasiga qarab (L1/L2/L3)
playbook asosida avtomatik javob choralarini ko'radi.

> Joriy holat: **Stage 0** — loyiha poydevori (backend skeleti, PostgreSQL, Docker Compose).
> Jadvallar va biznes-mantiq keyingi bosqichlarda. Qarang: [docs/roadmap.md](docs/roadmap.md).

## Talablar

- Docker + Docker Compose
- [uv](https://docs.astral.sh/uv/) (Python 3.12 ni o'zi o'rnatadi)
- make, git

## Ishga tushirish

```bash
cp .env.example .env        # POSTGRES_PASSWORD ni o'zgartiring; BACKEND_/ANALYZER_/RESPONDER_DB_PASSWORD ni to'ldiring (openssl rand -hex 24)
make up                     # postgres + backend (deploy/.env -> ../.env symlink yaratiladi)
curl -s localhost:8000/api/v1/health
# dashboard: https://localhost:8443/ (avval `make certs`, brauzerga deploy/certs/ca.pem ni ishonchli qiling; foydalanuvchi: `make cli ARGS="users add ..."`)
make test                   # haqiqiy compose bazasiga qarshi testlar
make lint                   # ruff tekshiruvi
make down
```

Barcha buyruqlar: `up`, `down`, `logs`, `test`, `lint`, `fmt`, `migrate`.
Frontend (Node faqat konteynerda): `frontend-install`, `frontend-dev` (http://127.0.0.1:5173, `/api` backend'ga proksi),
`frontend-lint|typecheck|test|build|audit`, `frontend-e2e` (haqiqiy stek + testbed, skrinshotlar). `make lint|typecheck|test`
frontendni ham tekshiradi.

## Tuzilma

```
backend/   FastAPI ilovasi (app/api, core, db, models, schemas, services) + Alembic + testlar
frontend/  dashboard: React + Vite + TypeScript (src/strings.ts — barcha matnlar), e2e/ (Playwright)
deploy/    docker-compose.yml
docs/      arxitektura, yo'l xaritasi, qarorlar (ADR)
scripts/   yordamchi skriptlar
```

## Hujjatlar

- [docs/architecture.md](docs/architecture.md)
- [docs/roadmap.md](docs/roadmap.md)
- [docs/experiments.md](docs/experiments.md) — baholash freymvorki (Stage 7)
- [docs/decisions/0001-tech-stack.md](docs/decisions/0001-tech-stack.md)
