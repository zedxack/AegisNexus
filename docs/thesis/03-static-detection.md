# Stage 3 — Statik aniqlash, alert/insident va bildirishnomalar

## Muammo
Metrikalar oqimidan "haqiqiy" muammoni (barqaror buzilish) tasodifiy spike'dan ajratish,
takroriy signallarni birlashtirish va operatorga o'z vaqtida, ortiqcha shovqinsiz xabar berish.
Bu — keyingi (adaptiv, ML) usullar solishtiriladigan **baseline**.

## Tanlangan yondashuv va muqobillar (ADR 0004)
- **Chegara + davomiylik qoidalari** (YAML): signal faqat `for_seconds` davomida **har bir**
  namuna chegarani buzsa beriladi; yopilish `clear_for_seconds` bilan (gisterezis).
  Muqobil: bitta namunaga asoslangan chegara (spike'larda yolg'on signal), o'rtacha
  (EWMA/oyna o'rtachasi) — adaptiv usullar 8-bosqichda alohida baholanadi.
- **"Oxirgi yaxlit qator"** algoritmi (`window.py`): namunalar orasidagi teshik (>40 s) qatorni
  uzadi; ma'lumot yo'qligi alertni yopmaydi (Stage 4 da: server online bo'lsa va 600 s
  namuna bo'lmasa — `no_data` sababi bilan yopiladi).
- **Deduplikatsiya:** `fingerprint` + qisman UNIQUE indeks; bitta serverda bitta ochiq insident
  (bazada kafolatlangan).
- **Outbox naqshi** bildirishnomalar uchun: xabar holat o'zgarishi bilan bir tranzaksiyada
  yoziladi; Telegram'ga eksponensial backoff bilan yuboriladi. Muqobil — to'g'ridan-to'g'ri
  HTTP chaqiruv: xabar yo'qolishi/ikkilanishi xavfi.
- **Analyzer alohida jarayon**, advisory lock bilan bitta nusxa.
- **Namuna vaqti jitter'iga 2 s yengillik:** "3 namuna = 30 s" ba'zan 29,6 s chiqib, alertni
  tasodifan 15 s kechiktirgan (testbedda kuzatilgan).

## Amalga oshirish
`backend/app/analyzer/` (engine, rules, window, notifier, lock), `deploy/rules/static.yml`
(cpu_high, mem_high, disk_warn, disk_crit, service_down + o'rnatilgan `server_offline`),
operator CLI, `scripts/fault.sh` (cpu / mem / disk / stop-service).

## O'lchangan natijalar (dev bazadan, 2026-11-29; bir martalik kuzatuvlar)
`alerts` va `incidents` jadvallaridan. "Aniqlash kechikishi" = alert ochilgan vaqt −
`first_breach_at` (buzilish qatorining birinchi namunasi). Eslatma: haqiqiy nosozlik
boshlangan vaqt (fault.sh `start_utc`) bazada yo'q, shuning uchun bu to'liq MTTD emas,
faqat "birinchi buzuvchi namunadan alertgacha" qismi.

| Server | Qoida (label) | Og'irlik | Birinchi buzuvchi namuna → alert | Alert yopilishi |
|---|---|---|---|---|
| web-01 | cpu_high | warning | 67,2 s | 12:36:41 UTC |
| web-01 | service_down (nginx) | critical | 51,5 s | 12:52:25 UTC |
| web-01 | service_down (http) | critical | 51,5 s | 12:52:25 UTC |
| db-01 | service_down (postgres) | critical | 41,0 s | 13:04:40 UTC |
| db-01 | service_down (postgres-port) | critical | 41,0 s | 13:04:40 UTC |

Natijada 3 ta insident ochilib, hammasi `resolved` bo'ldi (web-01 warning: 12:34:55 → 12:36:41;
web-01 critical: 12:50:54 → 12:52:25; db-01 critical: 13:03:40 → 13:04:40, UTC). Bir xizmat
to'xtashi ikki alert (xizmat + port/HTTP tekshiruvi) berdi, lekin bitta insidentga birlashdi.
Bildirishnomalar: 6 tadan 4 tasi `sent`, 2 tasi `failed` (5 urinishdan keyin, Telegram API
HTTP 403 — bot chatga yoza olmagan; sozlama muammosi, kod xatosi emas). file-01 ni to'xtatish
tajribasida server `offline` holati to'xtatishdan ~55 s keyin qayd etildi (Stage 3 sessiya
chiqishi; repoda saqlanmagan, shuning uchun **qayta tekshirilmagan** — keyingi baholashda qayta o'lchanadi).

## Cheklovlar
- Namunalar soni juda kichik (3 insident); precision/recall va MTTD/MTTR taqsimoti **hali
  o'lchanmagan** — 7-bosqichdagi baholash freymvorki buni to'g'ri ground-truth bilan o'lchaydi.
- Statik chegaralar server profiliga moslashmaydi (yolg'on signal/o'tkazib yuborish xavfi).
- Qoidalar fayli o'zgarsa analyzer qayta ishga tushirilishi kerak.
