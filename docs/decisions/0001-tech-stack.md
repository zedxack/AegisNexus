# ADR 0001: Texnologiyalar steki

- Holat: qabul qilingan
- Sana: 2026-11-29

## Qaror

| Soha | Tanlov |
|---|---|
| Til | Python 3.12 (Docker ichida va `uv` orqali; tizim Python 3.14 ishlatilmaydi) |
| Web | FastAPI, Pydantic v2 |
| ORM | SQLAlchemy 2.x (async) + asyncpg, migratsiya: Alembic |
| Baza | PostgreSQL 18 (rasmiy Docker image) |
| Paketlar | uv |
| Sifat | ruff (lint/format), pytest |
| Ishga tushirish | Docker Compose; sozlamalar `.env` orqali (faqat `.env.example` commit qilinadi) |
| Til qoidasi | Kod, identifikatorlar va izohlar — inglizcha; README va docs/ — o'zbekcha (lotin) |

## Sabablar

- Yengillik: dev mashina (i5-6200U, 14 GB RAM, GPU yo'q) uchun mos.
- Async stek FastAPI + asyncpg bilan bir butun, metrikalar oqimi uchun qulay.
- PostgreSQL vaqt bo'yicha partitsiyalashni qo'llab-quvvatlaydi.
- uv — tez va takrorlanuvchi (lock fayl) muhit.

## Oqibatlar

Bu qarorlarni o'zgartirish uchun yangi ADR kerak.
