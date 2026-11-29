# Arxitektura

Tizim beshta asosiy komponentdan iborat (Stage 0 da faqat backend skeleti va baza mavjud).

## 1. Agent
Har bir serverda ishlaydigan Python (psutil) agenti. Har 15 soniyada CPU, RAM, disk, tarmoq va
xizmatlar holatini yig'ib, HTTPS + token orqali backendga yuboradi.

## 2. Backend + PostgreSQL
FastAPI backend va PostgreSQL. Asosiy jadvallar: `servers`, `metrics` (vaqt bo'yicha
partitsiyalangan), `alerts`, `incidents`, `playbooks`, `actions`, `audit_logs`.

## 3. Analyzer
Python (scikit-learn) moduli. Bosqichma-bosqich: statik chegaralar → adaptiv chegaralar
(EWMA, 3-sigma) → Isolation Forest + diskning to'lishini prognozlash.

## 4. Response engine
YAML playbook'lar va xavf darajalari:

- **L1** — avtomatik bajariladi;
- **L2** — avtomatik bajariladi + xabar yuboriladi;
- **L3** — Telegram orqali tasdiq talab qiladi.

Dry-run rejimi, bajarilgandan keyingi tekshiruv (post-check) va audit log mavjud.

## 5. Telegram bot va web dashboard
Keyingi bosqichlarda.

## 6. Testbed
3 ta Docker konteyner (web, db, file) + nosozlik kiritish (fault injection); MTTD/MTTR o'lchanadi.

## 7. modules/security (ixtiyoriy)
Suricata va shunga o'xshash vositalar. Ixtiyoriy modul, sukut bo'yicha o'chirilgan, hozirgi
doiraga kirmaydi.

## Oqim

```
Agent ──HTTPS+token──▶ Backend ──▶ PostgreSQL
                          │
                      Analyzer ──▶ alert/incident ──▶ Response engine ──▶ (L3) Telegram
```
