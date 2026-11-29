# Stage 2 — Agent, qabul qilish API va testbed

## Muammo
Serverlardan metrikalarni xavfsiz va ishonchli yig'ish, va tajribalar uchun nazorat qilinadigan,
qayta ishlab chiqariladigan muhit (testbed) qurish. Konteynerda `psutil` host qiymatlarini
qaytaradi — bu uch konteynerli testbedda izolyatsiyani buzadi.

## Tanlangan yondashuv va muqobillar (ADR 0003)
- **Push modeli** (agent → backend, HTTPS + token). Muqobil: pull (backend agentga ulanadi) —
  NAT/firewall ortidagi serverlar va ochiq port talabi sabab tanlanmadi. Kamchiligi: backend
  yo'q paytida agent buferlashi kerak (xotirada ≤ 1 soat, eksponensial backoff + jitter).
- **Token:** 32 bayt tasodifiy, bazada faqat SHA-256 hash (token yuqori entropiyali, sekin hash
  shart emas); `hmac.compare_digest`.
- **Idempotent yozish:** PK bo'yicha `ON CONFLICT DO NOTHING`.
- **Vaqt:** `ts` jimgina siljitilmaydi; `skew` qaytariladi. (Stage 3: diapazondan tashqari
  namunalar qisman rad etiladi, ADR 0004 §7.)
- **cgroup v2** metrikalari konteyner ichida: CPU — `cpu.stat usage_usec` farqi / (vaqt × kvota),
  RAM — `memory.current − inactive_file` / `memory.max`.
- **Testbed:** 3 konteyner (web: nginx, db: postgres, file: httpd), har birida agent;
  resurs chegaralari (web uchun 0,5 CPU).

## Amalga oshirish
`agent/aegis_agent/` (collector, cgroup, rates, sender, services), backend ingest API, metrika
katalogi (backend va agent katalogi mosligi testda tekshiriladi), maintenance loop
(partitsiyalar, retention, offline aniqlash), enrollment CLI, `testbed/`.

## O'lchangan natijalar (izolyatsiya)
Dev bazadagi `metric_samples` dan (2026-11-29, web-01 da CPU yuklamasi paytida,
11:34:55–11:36:00 UTC oralig'i; har serverda 4–5 namuna):

| Server | Namunalar | O'rtacha cpu.percent | Maksimum cpu.percent |
|---|---|---|---|
| web-01 (yuklama berilgan) | 4 | 94,9 | 100,0 |
| db-01 | 5 | 2,4 | 6,7 |
| file-01 | 4 | 0,5 | 0,8 |

Ya'ni yuklama faqat web-01 da ko'rindi, qolgan konteynerlar tinch qoldi (cgroup manbasi ishlaydi).
Bu — bitta kuzatuv, kichik tanlama; statistik xulosa emas.

## Cheklovlar
Agent buferi xotirada (agent qayta ishga tushsa, yuborilmagan ma'lumot yo'qoladi). Testbed
yagona xostda — tarmoq kechikishi/yo'qotishi real emas. Ingest uchun yuklama testi o'tkazilmagan.
