# AegisNexus

Korxona IT-infratuzilmasida serverlar holatini intellektual monitoring qilish va nosozliklarga
avtomatlashtirilgan javob berish tizimi (bitiruv malakaviy ishi).

Tizim serverlardan metrikalarni yig'adi, anomaliyalarni aniqlaydi (statik va adaptiv
chegaralar, Isolation Forest, diskning to'lish prognozi) va xavf darajasiga qarab (L1/L2/L3)
playbook asosida avtomatik javob choralarini ko'radi.

Mahalliy yordamchi **Jarvis** monitoring ma'lumoti haqidagi savollarga o'zbekcha matn va ovoz bilan javob beradi. U internetsiz
ishlaydi, faqat o'qiydi: xavfli amalni har doim odam tasdiqlaydi.

> Joriy holat: **v0.12.0**, Stage 12 (mustahkamlash, yakuniy eksperimentlar, himoya demosi) yakunlangan. Qarang: [docs/roadmap.md](docs/roadmap.md).

## Talablar

- Docker + Docker Compose
- [uv](https://docs.astral.sh/uv/) (Python 3.12 ni o'zi o'rnatadi)
- make, git

## Ishga tushirish

```bash
cp .env.example .env        # POSTGRES_PASSWORD ni o'zgartiring; BACKEND_/ANALYZER_/RESPONDER_DB_PASSWORD ni to'ldiring (openssl rand -hex 24)
make up                     # baza, backend, analyzer, responder, HTTPS proksi (deploy/.env -> ../.env symlink yaratiladi)
curl -s localhost:8000/api/v1/health
# dashboard: https://localhost:8443/ (avval `make certs`, brauzerga deploy/certs/ca.pem ni ishonchli qiling; foydalanuvchi: `make cli ARGS="users add ..."`)
make testbed-enroll testbed-up   # uchta sinov serveri agent bilan
make test                   # haqiqiy compose bazasiga qarshi testlar
make lint                   # ruff tekshiruvi
make down
```

Jarvis (ixtiyoriy, modellar uchun 3 GB dan ortiq yuklanadi, bir marta):

```bash
experiments/assistant-spike/fetch-models.sh qwen35-4b && experiments/assistant-spike/fetch-models.sh nomic-embed-v2
make voice-models           # ovoz uchun
# .env: ASSISTANT_DB_PASSWORD (openssl rand -hex 24), ASSISTANT_ENABLED=true, ASSISTANT_VOICE_ENABLED=true
make up assistant-up voice-up
```

Himoya demosiga tayyorlikni `make demo-check` tekshiradi ([docs/demo.md](docs/demo.md)).

Asosiy buyruqlar: `up`, `down`, `logs`, `test`, `lint`, `fmt`, `migrate`.
Frontend (Node faqat konteynerda): `frontend-install`, `frontend-dev` (http://127.0.0.1:5173, `/api` backend'ga proksi),
`frontend-lint|typecheck|test|build|audit`, `frontend-e2e` (haqiqiy stek + testbed, skrinshotlar). `make lint|typecheck|test`
frontendni ham tekshiradi.

## Tuzilma

```
backend/   FastAPI ilovasi (app/api, core, db, models, schemas, services) + Alembic + testlar
frontend/  dashboard: React + Vite + TypeScript (src/strings.ts — barcha matnlar), e2e/ (Playwright)
agent/     serverdagi agent (psutil, HTTPS)
voice/     Jarvis uchun oflayn o'zbekcha nutq xizmati
testbed/   sinov serverlari (web, db, file) va yuklama
experiments/  eksperiment rejalari va natijalari
deploy/    docker-compose.yml, qoidalar (rules/), playbook'lar
docs/      arxitektura, yo'l xaritasi, qarorlar (ADR)
scripts/   yordamchi skriptlar
```

## Hujjatlar

- [docs/architecture.md](docs/architecture.md)
- [docs/roadmap.md](docs/roadmap.md)
- [docs/experiments.md](docs/experiments.md) — baholash freymvorki (Stage 7)
- [docs/security.md](docs/security.md) — tahdid modeli va himoya holati
- [docs/demo.md](docs/demo.md) — himoya demosi ssenariysi
- [docs/thesis/README.md](docs/thesis/README.md) — diplom uchun yozuvlar
- [docs/decisions/](docs/decisions/) — qarorlar (ADR)
