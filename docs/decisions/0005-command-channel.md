# ADR 0005: Agent buyruq kanali (xavfsiz masofaviy amallar)

- Holat: qabul qilingan
- Sana: 2026-11-29

## Kontekst
Stage 6 (playbook engine) serverda amal bajarishi kerak (servisni qayta ishga tushirish, disk
tozalash...). Bu agentning eng xavfli qismi: kanal buzilsa, har bir kuzatilayotgan server
ostida masofaviy buyruq bajaruvchi eshik ochiladi. Shuning uchun kanal quyidagi to'rt tamoyilga
qurilgan.

## Qarorlar

### 1. Pull modeli
Agent backend'dan buyruq **so'raydi** (`POST /api/v1/agent/commands/poll`, har 5 s). Kuzatilayotgan
serverda hech qanday kiruvchi port ochilmaydi, backend serverga hech qachon ulanmaydi. Poll — metrika
yuborishdan **alohida asyncio task** (alohida httpx klient): sekin buyruq yoki o'lik backend metrika
yig'ishni kechiktirmaydi. Agent bir vaqtda **bitta** buyruq bajaradi.

### 2. Yetkazish semantikasi: AT-MOST-ONCE
Buyruq agentga **bir marta** "ijaraga" (lease) beriladi: `queued → dispatched`, `lease_until =
dispatched_at + timeout + 30 s`. Agar lease tugagunicha natija kelmasa buyruq `timed_out` bo'ladi va
**hech qachon qayta yuborilmaydi**. Sabab: "servisni qayta ishga tushir" yoki "fayllarni o'chir" kabi
amallar idempotent emas; agent natijani yuborishdan oldin qulasa, backend buyruq bajarilgan-bajarilmaganini
bilmaydi — ikki marta bajarishdan ko'ra bajarmaslik xavfsizroq. Qayta urinish qarorini Stage 6
playbook engine (yangi buyruq yaratib) qabul qiladi, kanal emas.

- Hech qachon `dispatched` bo'lmagan buyruq `expires_at` (standart +5 daq) dan keyin `expired` bo'ladi:
  o'chiq agent qaytganda eskirgan buyruqni bajarmaydi.
- Kech kelgan natija (`timed_out` dan keyin) **yozib olinadi** (`late_result = true`, chiqish/xato
  saqlanadi), lekin `status` `timed_out` bo'lib qoladi — "kanal natijani o'z vaqtida olmadi" faktini
  yo'qotmaslik uchun. Audit: `command.late_result`.
- Natija **idempotent**: ikkinchi POST hech narsani o'zgartirmaydi (`recorded: false`).
- Bir serverda bir vaqtda bitta `dispatched` buyruq: bazada qisman UNIQUE indeks
  (`uq_commands_one_dispatched_per_server`) + poll serverning qatorini `FOR UPDATE` bilan qulflaydi,
  buyruqni `FOR UPDATE SKIP LOCKED` bilan tanlaydi.

### 3. Ikki qavatli allowlist
1. **Backend**: faqat ro'yxatdan o'tgan buyruq turlarini beradi (`app/services/command_types.py`),
   parametrlar Pydantic sxemasi (`extra=forbid`) bilan tekshiriladi; noma'lum tur / yomon parametr
   yaratish vaqtida rad etiladi (HTTP 422 ekvivalenti — `CommandValidationError`; hozircha buyruq
   yaratadigan HTTP endpoint yo'q, chunki foydalanuvchi autentifikatsiyasi Stage 10 da: yaratish
   CLI va servis funksiyasi orqali).
2. **Agent**: backend'ga ishonmaydi. `agent.yml` dagi `actions:` siyosati — qaysi turlar ruxsat etilgan
   va ularning chegaralari (qaysi servislar, qaysi yo'llar, himoyalangan jarayonlar). Siyosatdan tashqari
   hamma narsa `rejected_by_agent` (hech narsa bajarilmaydi). Backend'ning to'liq buzilishi ham agentning
   lokal siyosatidan oshib keta olmaydi.

### 4. Qobiq (shell) yo'q — hech qachon
Buyruqlar — agent kodida yozilgan **tipli amallar**. Ichki subprocess'lar faqat `argv` ro'yxati bilan
(`shell=True` yo'q), yangi process group'da (`start_new_session`); timeout bo'lsa butun guruh o'ldiriladi.
Backend yoki operator agentga hech qachon buyruq matni yubormaydi, faqat tur + tekshirilgan parametrlar.

## Buyruq turlari
| Tur | Parametrlar | Tavsif |
|---|---|---|
| `diagnostics.collect` | — | faqat o'qish: top-5 CPU/RAM jarayonlar, disk, load, uptime |
| `service.restart` | `service` | faqat `agent.yml` da e'lon qilingan servislar; post-check |
| `disk.cleanup` | `path`, `older_than_minutes`, `glob` | `realpath` ruxsat etilgan yo'l ichida; faqat fayllar |
| `process.kill_top` | `by: cpu\|mem` | himoyalanganlardan tashqari; SIGTERM → SIGKILL |

Har tur `dry_run` ni qo'llaydi: tekshiradi va nima bo'lishini aniq hisobot qiladi, hech narsani o'zgartirmaydi.
Batafsil: `docs/actions.md`.

## Holat mashinasi
```
queued ──poll──► dispatched ──result──► succeeded | failed | rejected_by_agent
  │                  └─ lease tugadi ─► timed_out ──kech natija──► (status o'zgarmaydi, late_result)
  └─ expires_at ────► expired
```
Barcha o'tishlar `audit_logs` ga yoziladi (`command.created|dispatched|result|timed_out|expired|late_result`).

## Natijalar agent tomonida
Backend o'chiq bo'lsa agent natijani xotirada saqlaydi (oxirgi 50 ta) va qayta yuboradi (exponential
backoff). Agent qayta ishga tushsa xotiradagi natijalar yo'qoladi — bu at-most-once bilan mos:
backend buyruqni `timed_out` qiladi. Natijani diskda saqlash — yaxshilash sifatida qoldirildi.

## Oqibatlar
- (+) Kirish porti yo'q; ikki mustaqil tekshiruv; buyruq hech qachon ikki marta bajarilmaydi.
- (−) Kechikish: o'rtacha ~poll/2 (2,5 s), eng yomoni 5 s. Real-time kerak emas.
- (−) `timed_out` buyruq bajarilgan bo'lishi mumkin (natija yo'qolgan): operator `late_result` va
  `diagnostics.collect` bilan tekshiradi.
- (−) `systemd` backend'i amalga oshirilgan, lekin konteynerli testbedda sinalmaydi (systemd yo'q).
