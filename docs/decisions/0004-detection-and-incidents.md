# ADR 0004: Statik aniqlash, alert'lar, insident'lar va bildirishnomalar

- Holat: qabul qilingan
- Sana: 2026-11-29

## Qarorlar

### 1. Analyzer — alohida jarayon
`python -m app.analyzer` (backend bilan bir xil kod va image, boshqa buyruq; compose'da `analyzer`
xizmati). API jarayonidan ajratilgan: tahlil og'ir bo'lib qolsa ingest sekinlashmaydi, va u mustaqil
qayta ishga tushadi. **Faqat bitta nusxa**: ishga tushganda `pg_try_advisory_lock` (alohida, doimiy
ochiq ulanishda). Lock olinmasa — chiqish kodi 3. Ulanish uzilsa lock ham yo'qoladi, shuning uchun
har siklda ulanish tekshiriladi va uzilgan bo'lsa jarayon chiqadi (kod 4, docker qayta ishga tushiradi).
Noto'g'ri qoidalar fayli — chiqish kodi 2 (ishga tushmaydi).

### 2. "Barqaror buzilish" ta'rifi (`app/analyzer/window.py`)
Seriyaning oxiridan orqaga qarab **oxirgi yaxlit qator** (run) topiladi: ketma-ket, bir xil holatdagi
(buzayotgan / buzmayotgan) namunalar, ular orasidagi masofa ≤ `sample_gap_seconds` (40 s; agent har
15 s yuboradi, ya'ni bitta yo'qolgan namunaga chidaydi, ikkitasiga yo'q). Eng yangi namuna ham
40 s dan eski bo'lmasligi kerak, aks holat "noma'lum".

- **Fire**: qator buzayotgan va `oxirgi_ts − birinchi_ts ≥ for_seconds`.
- **Resolve**: qator buzmayotgan va uzunligi ≥ `clear_for_seconds` (gisterezis).

Ikkala taqqoslashda `window_tolerance_seconds` (2 s) yengillik bor: namuna vaqti agent yig'ishni
boshlagan paytda olinadi, shuning uchun "3 namuna = 30 s" ba'zan 29,6 s chiqadi va qat'iy taqqoslash
alert'ni tasodifan 15 s kechiktirardi (testbedda aynan shu kuzatildi). 2 s bir namuna oralig'idan
keskin kichik, ya'ni yo'qolgan namunani "qoplamaydi".

Natijalar: bitta spike hech qachon fire qilmaydi; ma'lumotdagi teshik qatorni uzadi (teshik "orqali"
fire yo'q); **ma'lumot yo'qligi alert'ni hech qachon yopmaydi** (agent jim bo'lsa alert firing
qoladi; server o'chiq bo'lsa `server_offline` qoidasi ishlaydi).

### 3. Alert hayot sikli
`firing` (INSERT; deduplikatsiya — `uq_alerts_fingerprint_firing` qisman UNIQUE indeks,
`fingerprint = sha256(server_id|rule_key|label)`, `ON CONFLICT DO NOTHING`) → `resolved`.
`first_breach_at` = buzilish qatorining birinchi namunasi vaqti (MTTD uchun); `started_at` = alert
ochilgan paytdagi tahlil vaqti. Har o'tish `audit_logs` ga yoziladi (`alert.firing`, `alert.resolved`).

**Heartbeat** (o'rnatilgan qoida `server_offline`, critical): `servers.status = 'offline'` bo'lsa fire,
`online` bo'lsa darhol resolve (offline chegarasining o'zi gisterezis vazifasini bajaradi).
`first_breach_at` = `last_seen_at`. `maintenance` holatidagi server uchun yangi alert ochilmaydi.

### 4. Insident'lar
Serverda ochiq (open/acknowledged/mitigating) insident bo'lsa, yangi alert unga qo'shiladi, bo'lmasa
yangisi ochiladi (`detected_at` = alert `started_at`). Bitta serverda bitta ochiq insident —
`uq_incidents_one_open_per_server` qisman UNIQUE indeks bilan **bazada** kafolatlangan.
Bir siklda bir nechta alert chiqsa, eng og'iri birinchi biriktiriladi (bitta insident, to'g'ri
og'irlik bilan; "warning ochib darhol critical'ga ko'tarish" shovqini yo'q).
Insident og'irligi = alert'lar maksimumi va faqat **ko'tariladi** (pasaymaydi).
Insident **hal bo'ladi**, agar barcha alert'lari `resolved` bo'lsa va oxirgisi yopilganiga
`incident_resolve_after_seconds` (5 daq) o'tgan bo'lsa. `incidents.resolved_at` = oxirgi alert
yopilgan **haqiqiy** vaqt (5 daqiqalik kutish emas) — MTTR to'g'ri chiqishi uchun. Kutish davrida
yangi alert chiqsa, u shu insidentga qo'shiladi (flapping uchun yangi insident ochilmaydi).

### 5. Bildirishnomalar — outbox
`notifications` jadvali: analyzer faqat **insident o'tishlari** uchun qator yozadi (ochildi / og'irligi
ko'tarildi / hal bo'ldi), alert uchun emas — Telegram'ga spam yo'q. Qator o'zgarishlar bilan **bir
tranzaksiyada** yoziladi (xabar yo'qolmaydi va ikkilanmaydi). Alohida job (analyzer ichida) qatorlarni
Telegram Bot API'ga `httpx` bilan yuboradi: xato bo'lsa eksponensial backoff (5, 10, 20, 40 s), ko'pi
bilan 5 urinish, so'ng `failed`. Token/chat id yo'q bo'lsa qatorlar `disabled` bo'ladi, jarayon
yiqilmaydi va start logida aniq qator chiqadi. **Token hech qachon logga/bazaga tushmaydi**: `httpx`
loggerlari o'chirilgan (URL'da token bor), xato matnlari `<token>` bilan almashtiriladi.
Xabarlar o'zbekcha, qisqa, insidentning qisqa id'si (UUID oxirgi 8 hex — UUIDv7 boshi vaqtga bog'liq,
shuning uchun oxiri ishlatiladi) bilan.

### 6. Qoidalar YAML'da
`deploy/rules/static.yml`, Pydantic bilan startda tekshiriladi (noma'lum metrika/maydon, noto'g'ri
shablon, dublikat kalit — rad etiladi). Qarang: `docs/rules.md`.

### 7. Ingest: qisman qabul (ADR 0003 §4 ni o'zgartiradi)
Diapazondan tashqari `ts` (> now+120 s yoki > 24 soat eski) endi butun paketni rad etmaydi: to'g'ri
namunalar saqlanadi, noto'g'rilari tashlanadi va javobda `rejected` + `rejected_reasons` qaytadi
(agent buni logga yozadi). Auth/hostname xatosi va noto'g'ri payload (noma'lum metrika, NaN, naive
`ts`) hamon butun paketni rad etadi. Sabab: bitta noto'g'ri soatli namuna butun paketni (va
undagi to'g'ri ma'lumotni) yo'qotmasligi kerak. Tana hajmi chegarasi: 1 MiB (Content-Length yoki
oqim bo'yicha) — JSON parse'dan oldin 413.

## Ma'lum cheklovlar
- ~~Backend qayta ishga tushsa, maintenance loop kechikkan serverlarni darhol `offline` qiladi.~~
  **Stage 4 da tuzatildi:** offline tekshiruvi jarayon ishga tushganidan keyin
  `OFFLINE_AFTER_SECONDS` + bitta tekshiruv intervali o'tmaguncha boshlanmaydi (startup grace).
- ~~Ma'lumot yo'qligi alert'ni yopmaydi.~~ **Stage 4 da aniqlashtirildi:** server `online` bo'lib,
  alert seriyasida `STALE_ALERT_SECONDS` (600 s) dan beri namuna bo'lmasa, alert
  `details.reason = "no_data"` bilan yopiladi (masalan, yo'qolgan disk mount yoki xizmat).
  Server `offline` bo'lsa alert tegilmaydi (`server_offline` qoidasi ishlaydi).
- Qoidalar fayli o'zgarsa analyzer qayta ishga tushirilishi kerak (hot-reload yo'q).
- Adaptiv chegaralar, Isolation Forest, prognoz — keyingi bosqich.

- `no_data` bilan yopilgan alert oddiy "hal bo'ldi" kabi insidentni ham yopishi mumkin (sabab faqat
  audit `details.reason` da). Agent sog'lom, lekin collector buzilgan bo'lsa, operator "hal bo'ldi"
  xabarini haqiqiy tiklanish deb o'ylashi mumkin. Keyingi bosqichda xabar matniga sabab qo'shiladi.
