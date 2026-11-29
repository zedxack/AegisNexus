# Stage 1 — Ma'lumotlar modeli va vaqt-qatorlarini saqlash

## Muammo
Agentlar har 15 s da ~20 metrika yuboradi. Ma'lumotni eski qismini arzon o'chirish va vaqt
oralig'i bo'yicha tez o'qish kerak; shu bilan birga alert, insident, playbook va audit
yozuvlari izchil bo'lishi shart.

## Tanlangan yondashuv va muqobillar (ADR 0002)
- **Tor jadval** `metric_samples(server_id, ts, metric, label, value)` + **kunlik native
  RANGE partitsiya**. Muqobillar: keng jadval (har metrika — ustun; yangi metrika sxema
  o'zgarishini talab qiladi); TimescaleDB (rasmiy `postgres:18` image'ida yo'q, qo'shimcha
  komponent va versiya xavfi; hajm kichik — ADR baholashi bo'yicha ~10,4 mln qator/30 kun,
  bu **hisob-kitob bahosi**, o'lchov emas).
- **Default partitsiya yo'q:** partitsiyasiz kun uchun INSERT ochiq xato beradi (ma'lumot
  jimgina noto'g'ri joyga tushmaydi).
- **Append-only `audit_logs`:** UPDATE/DELETE/TRUNCATE trigger bilan rad etiladi.
- Dublikat alertlardan himoya: `fingerprint` bo'yicha qisman UNIQUE indeks (`state='firing'`).
- PostgreSQL ENUM o'rniga `text` + `CHECK` (migratsiya osonroq).

## Amalga oshirish
Qo'lda yozilgan Alembic migratsiyasi, SQLAlchemy modellari, `app/services/partitions.py`
(`ensure`/`prune`), testlar: migratsiya, cheklovlar, partitsiyalar.

## O'lchangan natijalar
Saqlash hajmi va so'rov tezligi **o'lchanmagan** (ADR dagi raqamlar taxminiy). 7-bosqich
baholash freymvorki yoki 12-bosqich yakuniy eksperimentlarida o'lchanadi.

## Cheklovlar
Compression/downsampling yo'q; partitsiyalarni o'zimiz yaratamiz (maintenance loop, Stage 2).
Yuzlab server uchun yangi ADR kerak bo'lishi mumkin.
