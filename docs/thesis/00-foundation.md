# Stage 0 — Poydevor

## Muammo
Diplom tizimi (serverlarni intellektual monitoring qilish va hodisalarga avtomatik javob)
ko'p komponentli bo'ladi. Boshidanoq takrorlanuvchi muhit, sinov infratuzilmasi va
hujjatlash qoidalari kerak, aks holda keyingi bosqichlarda o'lchovlarni qayta ishlab
chiqarib bo'lmaydi.

## Tanlangan yondashuv va muqobillar
- **Til/freymvork:** Python 3.12, FastAPI + Pydantic v2, SQLAlchemy 2.x (async) + asyncpg, Alembic
  (ADR 0001). Sabab: async stek metrikalar oqimi uchun mos; Python — ML (scikit-learn) bilan
  bir tilda. Muqobil (Go/Node.js) ko'rib chiqilmadi: ML bosqichi Python talab qiladi.
- **Baza:** PostgreSQL 18 (rasmiy image). Vaqt bo'yicha partitsiyalash ichki imkoniyat.
- **Muhit:** `uv` (lock fayl) + Docker Compose; sozlama `.env` orqali.
- **Cheklov:** dev mashina yengil (i5-6200U, 14 GB RAM, GPU yo'q) — og'ir komponentlar
  (masalan, TimescaleDB, katta LLM) tanlanmadi yoki keyinga qoldirildi.
- **Test siyosati:** mock'lar yo'q — testlar haqiqiy Compose PostgreSQL'ga qarshi
  (alohida `aegisnexus_test` bazasi).

## Amalga oshirish
Monorepo (`backend/`, `deploy/`, `docs/`), `/api/v1/health`, async Alembic, bir martalik
`migrate` xizmati, Makefile, ruff/pytest. Hujjatlar o'zbekcha, kod inglizcha.

## O'lchangan natijalar
Bu bosqichda tajriba o'lchovlari olinmagan (faqat infratuzilma).

## Cheklovlar
Bitta xost, bitta PostgreSQL nusxasi; yuqori mavjudlik (HA) ko'zda tutilmagan.
