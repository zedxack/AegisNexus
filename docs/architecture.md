# Arxitektura

Tizim beshta asosiy komponentdan iborat. Hozirgi holat (Stage 3): backend + baza, agent (`agent/`), testbed (`testbed/`), analyzer (statik qoidalar) va Telegram bildirishnomalar mavjud; response engine va interaktiv bot hali yo'q.

## 1. Agent
Har bir serverda ishlaydigan Python (psutil) agenti. Har 15 soniyada CPU, RAM, disk, tarmoq va
xizmatlar holatini yig'ib, HTTPS + token orqali backendga yuboradi (push). Konteynerda CPU/RAM
cgroup v2 dan olinadi. Backend yetib bo'lmasa diskdagi SQLite WAL navbatida buferlaydi (standart yosh chegarasi 1 soat). Qarang:
`agent/README.md`, ADR 0003.

## 2. Backend + PostgreSQL
FastAPI backend va PostgreSQL. Asosiy jadvallar: `servers`, `metric_samples` (kunlik
partitsiyalangan), `alerts`, `incidents`, `playbooks`, `actions`, `audit_logs` (qarang
`docs/database.md`). Backend ichida bitta asyncio "maintenance loop": partitsiyalar, retention,
offline aniqlash. Serverlar CLI orqali ro'yxatga olinadi (`python -m app.cli servers ...`).

## 3. Analyzer
Alohida jarayon (`python -m app.analyzer`, compose'da `analyzer`; bitta nusxa — advisory lock).
Har 15 s `deploy/rules/static.yml` qoidalarini baholaydi (`docs/rules.md`) → alert → insident →
`notifications` outbox → Telegram (Bot API, httpx; token bo'lmasa `disabled`). Qarang ADR 0004.
Statik qoidalarga adaptiv EWMA/3-sigma, Isolation Forest anomaliya detektori va Theil–Sen
disk prognozi qo'shilgan. B4 da disk prognozi model pipeline'idan ajratildi.
`FORECAST_ENABLED=true` standart, Isolation Forest esa `ML_ENABLED=false` bilan standartda o'chiq.
Prognoz NumPy yordamida `deploy/rules/ml.yml` dagi o'zgarmagan oynalar va chegaralarni qo'llaydi.
Scikit-learn Isolation Forest modeli kerak bo'lganda yuklanadi. Prognoz alerti odatdagi
`forecast` detektori sifatida Dashboard insidentida va assistentning alert natijalarida ko'rinadi.
Tarixiy tajriba Compose profilida prognoz avvalgi tajriba rejimlariga mos ravishda `ML_ENABLED` ga bog'liq.

## 4. Response engine
YAML playbook'lar va xavf darajalari:

- **L1** — avtomatik bajariladi;
- **L2** — avtomatik bajariladi + xabar yuboriladi;
- **L3** — Telegram orqali tasdiq talab qiladi.

Dry-run rejimi, bajarilgandan keyingi tekshiruv (post-check) va audit log mavjud.

## 5. Telegram bot va web dashboard
Keyingi bosqichlarda.

## 6. Testbed
3 ta Docker konteyner (web-01 nginx, db-01 postgres, file-01 httpd); har birida xizmat + agent
(tini bilan), 0.5 CPU / 256 MB limit. `make testbed-enroll && make testbed-up`.

> ⚠️ **Xavfsizlik ogohlantirishi:** testbed'dagi `db-01` PostgreSQL'i `trust` autentifikatsiyasi
> bilan ishga tushiriladi (`initdb --auth=trust`, `testbed/entrypoint.sh`) — ya'ni parolsiz kirish
> mumkin. Bu faqat izolyatsiyalangan testbed tarmog'i uchun mo'ljallangan (portlar hostga
> chiqarilmaydi). Bunday sozlamani hech qachon real/ishlab chiqarish serverida ishlatmang.

Nosozlik kiritish: `scripts/fault.sh <node> cpu|mem|disk|stop-service <soniya>` (konteyner ichida
ishlaydi, o'zini tozalaydi, UTC vaqtlarni chop etadi). `disk` 32 MiB tmpfs `/data` ni to'ldiradi.
B4 smoke uchun `scripts/fault.sh web-01 disk 510 ramp_kib_per_sec=72` shu tmpfs'ni sekin to'ldiradi.
MTTD/MTTR uchun manba `v_incident_timeline` (Stage 6, ADR 0006).

## 7. modules/security (ixtiyoriy)
Suricata va shunga o'xshash vositalar. Ixtiyoriy modul, sukut bo'yicha o'chirilgan, hozirgi
doiraga kirmaydi.

## Oqim

```
Agent ──HTTPS+token──▶ Backend ──▶ PostgreSQL
                          │
                      Analyzer ──▶ alert/incident ──▶ Response engine ──▶ (L3) Telegram
```
