# 06. Avtomatik javob: playbook engine (Stage 6)

## Muammo
Stage 3 muammoni topadi, Stage 5 serverda xavfsiz amal bajarishni beradi, lekin ikkalasi orasida hali **odam** turardi
(Stage 5 da buyruqni qo'lda yuborganmiz). Maqsad: tipik hodisalarni (servis to'xtashi, disk to'lishi, CPU/RAM yeyuvchi
jarayon) avtomatik tuzatish, lekin xavfi yuqori amallarni odam tasdig'isiz bajarmaslik va har qadamni tekshirish.

## Usul va muqobillar
| Qaror | Tanlandi | Muqobil va rad etish sababi |
|---|---|---|
| Joylashuv | alohida jarayon `responder` (analyzer'dan ajratilgan) | analyzer ichida: aniqlash va javob bir-biriga bog'lanib qoladi |
| Playbook | YAML + Pydantic, yaroqsiz fayl = ishga tushmaydi | kodda yozilgan qoidalar: o'zgartirish uchun deploy kerak; tekshiruvsiz YAML: xato ish vaqtida chiqadi |
| Xavf | L1 avto / L2 avto+xabar / L3 dry-run + tasdiq | hammasi avtomatik: noto'g'ri `kill` ma'lumot yo'qotadi; hammasi qo'lda: MTTR odam tezligiga bog'liq |
| Tasdiq | Telegram inline tugma + HMAC callback_data, `getUpdates` | webhook: ommaviy URL kerak; imzosiz tugma: soxta callback |
| Qo'riq | `expect_pid + expect_name` (dry-run'da ko'rsatilgan nishon) | faqat `by: cpu`: tasdiq va bajarish orasida top jarayon almashishi mumkin |
| Xatoda | qayta urinish yo'q, post-check, eskalatsiya | avto-retry: noidempotent amal ikki marta bajarilishi mumkin |

Batafsil: `docs/decisions/0006-responder.md`, `docs/playbooks.md`.

## O'lchangan natijalar (2026-11-29, haqiqiy testbed + haqiqiy Telegram; har biri BITTA tajriba)
Vaqtlar UTC; manba: `incidents timeline`, `actions show`, DB so'rovlari, `scripts/fault.sh` chiqishi.

**1. Servis to'xtashi → L1 avtomatik restart (odamsiz).** `fault.sh web-01 stop-service`: nginx 17:22:14 da o'ldirildi.

| Hodisa | Vaqt | Oldingisidan |
|---|---|---|
| birinchi `service.up=0` namuna (`first_breach_at`) | 17:22:24 | — |
| alert + insident (`detected_at`) | 17:22:58 | 34 s (aniqlash kechikishi) |
| action boshlandi, buyruq yaratildi | 17:23:00,129 | ~1 s |
| agent buyruqni oldi (lease) | 17:23:03,067 | 2,9 s (poll) |
| restart tugadi, `succeeded` | 17:23:03,597 | 0,53 s |
| birinchi `service.up=1` namuna | 17:23:09 | |
| alert'lar yopildi | 17:23:43 | |
| post-check o'tdi (`action_succeeded_at`) | 17:23:45 | |

`v_incident_timeline`: aniqlash 34 s / javob 1 s / tuzatish (detected→fixed) 47 s. **Alert davomiyligi** 17:22:58 → 17:23:43 = **45 s**.
Eslatma: bu insident keyingi tajribalar (disk, CPU) alert'larini ham o'ziga qo'shdi (serverga bitta ochiq insident), shuning
uchun uning `mttr_s` (734 s) bu nosozlik uchun ma'noli emas — shu sababli alert darajasidagi vaqt keltirildi.

*Stage 5 (qo'lda) bilan solishtirish* (`05-command-channel.md`, o'sha turdagi nosozlik): nosozlik 15:19:16, insident 15:19:53, buyruq odam
tomonidan 15:20:01 da yuborildi (aniqlangandan **8 s** keyin), restart 1,1 s, alert'lar 15:21:39 da yopildi → alert davomiyligi
15:19:53 → 15:21:39 = **106 s**. Stage 6 da: javob 1 s (odam kerak emas), alert davomiyligi **45 s**. Ehtiyotkorlik: bu bitta-bittadan
o'lchov; farqning bir qismi odam kechikishi (8 s), qolgan qismini (yopilish: 83 s va 34 s) alohida tekshirmadik, shuning uchun sababini
aytmaymiz va statistik xulosa qilmaymiz.

**2. Disk to'lishi → L2 tozalash.** `/data` (32 MB tmpfs) ga 3 ta 9 MB eski (3 soatlik) `*.log`, 1 ta yangi 1 MB `recent.log`, `notes.keep`: 88 %.
`disk_warn` 17:27:26 da (birinchi namuna 17:26:54); action 17:27:27, buyruq ~2 s da tugadi: `matched_files=3`, `matched_bytes=28311552`
(27,0 MB), `too_recent=1`. Keyin `/data`: faqat `notes.keep` va `recent.log`, **3 %**. Post-check (`disk.used_percent{/data} < 85`, 30 s) 17:28:10 da o'tdi;
alert 17:28:42 da yopildi. Telegram'ga "🛠 Amal bajarildi … 3 ta fayl o'chirildi (27.0 MB bo'shadi) … ✅ post-check o'tdi" yuborildi.

**3. CPU → L3 tasdiq.** `fault.sh web-01 cpu 540`: 17:29:17 da boshlandi; `cpu_high` 17:30:42 (birinchi namuna 17:29:39); `collect_diagnostics` (L1) 17:30:44–17:30:51
(natija insidentga biriktirildi); L3 dry-run 17:30:49 da tugadi, tasdiq xabari 17:30:51: "sh (pid 75), CPU 48,8 %, RAM 0,9 MB to'xtatiladi".
Foydalanuvchi telefonda ✅ ni **17:33:57** da bosdi (xabardan 186 s keyin; qaror `telegram:<id>`, audit'da). Real buyruq `expect_pid=75, expect_name=sh`
bilan 17:34:02 da tugadi — burner yo'qoldi (`fault.sh` 17:34:02 da erta tugadi), alert 17:35:13 da yopildi, post-check 17:35:16 da o'tdi, xabar natijaga qarab tahrirlandi.
- Ikkinchi CPU tajribasida foydalanuvchi **adashib** ✅ ni bosdi (rad etish rejalashtirilgan edi): 17:41:27 da tasdiqlandi, burner (pid 104) o'ldirildi, post-check o'tdi (17:42:45).
  Bu tasodifiy holat ham tasdiq yo'li ishlashini qayta ko'rsatdi, lekin **rad etish yo'lini** CPU playbook'ida ko'rsata olmadi: `kill_cpu_hog` soatiga 2 marta bilan cheklangan va kvota tugagan edi.
- **Rad etish** `kill_mem_hog` (L3) bilan tekshirildi (`fault.sh web-01 mem 420`): "python (pid 127), RAM 215,3 MB"; ❌ 17:44:54 da bosildi → action `rejected`; `commands` da faqat **dry-run** buyrug'i bor
  (real buyruq yaratilmagan), python (pid 127) jarayoni o'ldirilmadi (tekshirildi).

**4. Cooldown / rate limit / circuit breaker.** `restart_failed_service` (cooldown 120 s, soatiga 3 ta):
- 17:50:46 — bajarildi (soatdagi 3-chisi; oldingi 2 tasi 17:23 dagi action'lar);
- 17:52:17 — `skipped: cooldown`; 17:55:50 — `skipped: rate_limit`. 3-chi va 4-chi nosozlik (17:54:56 va 17:56:36) ketma-ket berilgani uchun nginx alert'i orasida yopilmadi va ular **bitta** alert bo'ldi
  (4 nosozlik → 3 ta alohida alert/natija). Soat davomida jami `skipped`: rate_limit 12, cooldown 3 (diagnostika playbook'lari ham hisobda).
- Circuit breaker: playbook'ga vaqtincha *bajarib bo'lmaydigan* post-check berildi (`service.up < 0`; sinov tugagach `git checkout`/qayta tiklandi), 3 ta nosozlik 18:08:15, 18:11:03 va 18:13:51 da `failed`
  → server **18:13:51** da `auto_remediation_paused` ("3 consecutive failed actions"), Telegram xabari yuborildi; keyingi nosozlikda 3 ta moslashuv `skipped: circuit_breaker`; `servers resume-auto` bilan tiklandi.
  *Bu "majburlangan" muvaffaqiyatsizlik*: nginx har safar haqiqatan qayta ishga tushgan, post-check shartli ravishda o'tmaydigan qilingan.

**5. Kill switch.** `AUTOREMEDIATION_ENABLED=false` + responder qayta yaratildi: nginx o'ldirildi → 18:03:35 da 3 ta moslashuv `skipped: kill_switch`, hech qanday buyruq yaratilmadi.

**Haqiqiy testbed topilmasi (xato topildi va tuzatildi).** web-01 da bitta nosozlik **ikkita** `service_down` alert beradi: `nginx` (jarayon) va `http` (TCP port, bu — alomat). Dastlabki
playbook ikkalasiga ham restart yubordi; `http` agent siyosatida e'lon qilinmagani uchun `rejected_by_agent` → action `failed`, soxta "MUVAFFAQIYATSIZ" xabari va circuit breaker hisobiga +1.
Tuzatish: `trigger.label_glob` ro'yxat qabul qiladi, playbook faqat `[nginx, postgres, httpd]` ga mos keladi. Unit testlar buni ushlamagan (ular bitta label bilan sinaydi) — faqat real testbed ko'rsatdi.

**Testlar** (`make test`, haqiqiy PostgreSQL): backend **227**, agent **95** ta o'tdi (review tuzatishlaridan keyin; tuzatishlardan oldin 214); qamrov (qatorlar): backend 89 %, agent 90 %. `app/responder/engine.py` 94 %, `approvals.py` 91 %, `playbooks.py` 99 %; `__main__.py` 33 % (u
subprocess ichida ishlaydi, qamrov hisobiga kirmaydi; 4 ta jarayon testi bilan alohida tekshiriladi). Telegram testlarda **lokal stub HTTP server**, agent natijasi esa buyruq qatorini
yangilash bilan **simulyatsiya qilinadi** (haqiqiy agent+backend kanali Stage 5 testlarida va yuqoridagi real tajribalarda tekshirilgan).

## Cheklovlar
- Hamma raqamlar bitta tajribadan; statistik xulosa emas. Aniqlash kechikishi qoidaning `for_seconds` (30–60 s) qiymatiga bog'liq — bu Stage 8/9 (adaptiv/ML) maqsadi.
- Tasdiq vaqti odamga bog'liq (186 s); L3 uchun MTTR shu bilan cheklangan.
- Kill switch muhit o'zgaruvchisi: o'zgartirish uchun responder konteynerini qayta yaratish kerak.
- Tasdiq xabari yuborilib, DB yozuvidan oldin jarayon qulasa, ikkinchi xabar ketishi mumkin (birinchi qaror yutadi).
- Responder bildirishnomalarining bir qismi analyzer outbox'iga bog'liq.
- `process.kill_top` ning "top jarayon" tushunchasi bitta namunaga (CPU uchun 1 s) tayanadi; qo'riq (pid+name) almashinuvdan himoya qiladi, lekin noto'g'ri nishonni tanlashdan emas — shuning uchun L3.

## Mustaqil review (`reviewer` subagent) va tuzatishlar
Topilmalar → qaror:
- **O'rta — tasdiq paytida kill switch / maintenance qayta tekshirilmaydi** → tuzatildi (`blocked_reason`, tasdiqda va har keyingi real qadam oldidan) + 3 ta test.
- **O'rta — qo'riq (guard) fail-open: dry-run'da nishon bo'lmasa qo'riqsiz o'ldiradi** → tuzatildi (fail-closed: tasdiq so'ralmaydi, `skipped`) + 6 parametrli test.
- **O'rta — bir tick fazasi xatosi qolganlarini to'xtatadi; `ServerNotFoundError` ushlanmagan** → tuzatildi (faza/alert/action izolyatsiyasi, yaroqsiz saqlangan playbook qatori o'tkazib yuboriladi) + test.
- **Past-o'rta — bajarib bo'lmaydigan metrik post-check** → yuklashda rad etiladi + test.
- **Past-o'rta — rad etilgan/muddati o'tgan action cooldown/kvotani yeydi** → tuzatildi + test.
- **Past — `exclude_none` hamma buyruq turiga ta'sir qiladi** → faqat default'i `None` bo'lgan ixtiyoriy maydonlarga cheklandi (mavjud Stage 5 testlari o'tadi).
- **O'rta — skip shu alert uchun yakuniy; past — infratuzilma xatosi breaker'ga hisoblanadi; past — ruxsatsiz callback audit'i throttle'siz** → ADR 0006 da **bilib qabul qilingan cheklov** sifatida yozildi (tuzatilmadi).
- "Thesis yozuvi yo'q" topilmasi review olingan paytda fayl hali commit qilinmaganidan edi; hozir mavjud.
Review testlarni ishga tushirmadi va mutatsion tekshirmadi (o'zi shunday dedi); biz o'zimiz `make test` ni ishga tushirdik.
