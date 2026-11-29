# ADR 0006: Avtomatik javob (responder) va playbook engine

- Holat: qabul qilingan
- Sana: 2026-11-29

## Kontekst
Stage 3 aniqlaydi (alert → insident), Stage 5 agentga xavfsiz buyruq yubora oladi. Stage 6 ikkisini
ulaydi: **alert chiqqanda tegishli playbook'ni avtomatik (yoki odam tasdig'i bilan) bajarish** va
natijani tekshirish. Xavf: noto'g'ri avtomatik amal muammoni kuchaytirishi mumkin. Shuning uchun
dizaynning asosi — *cheklash*: xavf darajalari, dry-run, post-check, cooldown, rate limit, circuit breaker,
kill switch.

## Qarorlar

### 1. Alohida jarayon: `responder`
`python -m app.responder` — o'z compose servisi (`responder`), analyzer bilan **bir xil image**, bitta nusxa
(PostgreSQL advisory lock, kalit `RESPONDER_LOCK_KEY`; ikkinchisi `exit 3`). Aniqlash (analyzer) va javob
ajratilgan: responder qulasa aniqlash davom etadi; analyzer sekin bo'lsa javob kechikmaydi. Ular faqat
**ma'lumotlar bazasi** orqali gaplashadi (alert → action → command); bir-biriga to'g'ridan-to'g'ri
bog'lanmaydi. Responder xabarlarining oddiy qismini analyzer'ning mavjud *outbox* yetkazuvchisi
(retry + backoff) jo'natadi; inline tugmali tasdiq xabari (message_id kerak) responder'ning o'zida yuboriladi.

### 2. Trigger moslashuvi
Har ~3 s: `state='firing'` alert'lar × yoqilgan playbook'lar. Moslik: `trigger.rule_keys` (bo'sh = istalgan),
`label_glob` (fnmatch), `min_severity`, `applies_to_roles`. Har (alert, playbook) juftligi uchun **bitta**
`actions` qatori (qisman UNIQUE indeks `uq_actions_alert_playbook`) — responder qayta ishga tushsa ham
takrorlanmaydi. Skip qilingan holatlar ham **yoziladi** (`status=skipped`, sabab `reason`) — "nega hech narsa
bo'lmadi" degan savolga javob bor. Juda eski alert (`RESPONDER_ALERT_MAX_AGE_SECONDS`, 900 s) avtomatik tuzatilmaydi.

### 3. Playbook = YAML, qat'iy tekshiriladi
`deploy/playbooks/*.yml`, Pydantic (`extra=forbid`). **Yaroqsiz fayl = responder ishga tushmaydi (exit 2).**
- Qadam = ro'yxatdan o'tgan buyruq turi (Stage 5 registri); parametrlar o'sha qat'iy validatsiyadan o'tadi.
- **Shablon faqat ikki token**: `{label}`, `{hostname}` — oddiy almashtirish (ifoda, format spetsifikatsiyasi,
  atribut yo'q; almashtirilgan qiymat qayta skanerlanmaydi). Qiymat **ma'lumot**: `nginx; reboot` kabi label
  buyruq yaratishdan oldin `validate_command` da rad etiladi (`skipped: invalid_params`, buyruq yaratilmaydi).
- **Xavf pastki chegarasi**: `process.kill_top` ≥ L3, `disk.cleanup` ≥ L2 — halokatli qadamni L1 ga qo'yib bo'lmaydi.
- DB ga sinxronlash: `source_sha256`; o'zgarsa `version += 1` + audit; o'zgarmasa CLI `enable/disable` saqlanadi;
  fayli o'chirilgan playbook o'chiriladi (disabled). Har action o'z qadamlarini **nusxa qilib** saqlaydi
  (`actions.steps`), shuning uchun yo'lda playbook o'zgarsa ham bajarilayotgan action o'zgarmaydi.

### 4. Xavf darajalari
| Daraja | Xatti-harakat |
|---|---|
| **L1** | avtomatik; jim (faqat muvaffaqiyatsizlikda xabar) |
| **L2** | avtomatik + Telegram'ga "nima qilindi + natija" |
| **L3** | avval **dry-run**; Telegram'da tasdiq so'raladi; tasdiqsiz hech narsa o'zgarmaydi |

### 5. L3: dry-run → tasdiq → qo'riqli real bajarish
1. Har qadam uchun `dry_run=true` buyruq (serverda hech narsa o'zgarmaydi). Natija (masalan nishon jarayon
   `pid`, `name`, CPU) **reja** sifatida tasdiq xabariga yoziladi.
2. Xabar: `[✅ Tasdiqlash] [❌ Rad etish]`. Dry-run bajarilmasa (masalan nishon himoyalangan) — action `skipped`,
   hech kimdan tasdiq so'ralmaydi, circuit breaker'ga ta'sir qilmaydi.
3. Tasdiqdan keyingina real buyruq; `process.kill_top` ga dry-run'da ko'rsatilgan **`expect_pid` + `expect_name`**
   beriladi: agent joriy top jarayon aynan shu bo'lsagina o'ldiradi, aks holda `Rejected("target changed")` —
   odam ko'rgan nishon va o'ldirilgan nishon farq qila olmaydi.
4. `approval_timeout_seconds` ichida javob bo'lmasa action `expired` (+ xabar tahrirlanadi + bildirishnoma).
   Muammo tasdiqdan oldin o'zi hal bo'lsa ham `expired` (`alert_resolved before approval`).

### 6. Tasdiq xavfsizligi
- `callback_data = <a|r>:<action uuid hex>:<mac>`, mac = base64url(HMAC-SHA256(kalit, verb+":"+id)[:16]),
  kalit = HMAC-SHA256(`RESPONDER_HMAC_KEY`, "aegisnexus/approval/v1"). 57 bayt (Telegram chegarasi 64).
  Tasdiq MAC'ini rad etishga ko'chirib bo'lmaydi (verb MAC ichida). Taqqoslash `hmac.compare_digest`.
- Faqat `TELEGRAM_CHAT_ID` chatidagi xabardan kelgan callback: yuboruvchi shu chatning o'zi (shaxsiy chat) **yoki**
  `users.telegram_chat_id` mos, faol, roli `operator`/`admin` foydalanuvchi. Qolgani — **e'tiborsiz + audit**
  (`approval.ignored`, sabab: `bad_hmac_or_malformed | foreign_chat | unauthorized_user`).
- Qaror bitta shartli `UPDATE ... WHERE status='pending_approval' AND approval_expires_at > now`: ikki marta bosish,
  kech bosish, CLI va Telegram poygasi — faqat birinchisi o'tadi.
- Telegram: `getUpdates` long polling (ommaviy URL kerak emas), `answerCallbackQuery`, xabar natijaga qarab tahrirlanadi
  (tugmalar olib tashlanadi). CLI zaxirasi: `actions approve|reject`.
- Bot tokeni hech qachon logga/bazaga tushmaydi (xato matnlaridan tozalanadi). `RESPONDER_HMAC_KEY` yo'q bo'lsa va
  Telegram sozlangan bo'lsa responder ishga tushmaydi.

### 7. Post-check
Oxirgi qadamdan keyin `within_seconds` gacha kutiladi: `alert_resolved` (trigger alert yopildi) yoki
`metric {metric,label,op,value,for_seconds}` (qadamdan **keyingi** namunalarda shart `for_seconds` davomida
uzluksiz bajarilsin; analyzer'ning `trailing_run` mantig'i qayta ishlatiladi). O'tsa `succeeded`
(`post_check_passed=true`), o'tmasa `failed` + eskalatsiya xabari. **Avtomatik qayta urinish yo'q** (Stage 5:
at-most-once, noidempotent amallar).

### 8. Cheklovlar (yuqoridan pastga tekshiriladi, birinchisi yutadi)
1. **Kill switch** `AUTOREMEDIATION_ENABLED=false` — hamma moslashuv `skipped (kill_switch)`.
2. `alert_stale`, `server_inactive`, **`maintenance`** (server holati), **`circuit_breaker`**, `server_offline`
   (buyruq yetkazadigan agent yo'q).
3. **Cooldown**: (playbook, server, alert label) uchun oxirgi *skip bo'lmagan* action'dan `cooldown_seconds` o'tmaguncha.
4. **Rate limit**: (playbook, server) uchun oxirgi soatda `max_runs_per_hour` dan ortiq emas. Skip qilingan
   action'lar na cooldown'ni uzaytiradi, na kvotani ishlatadi.
5. **Circuit breaker**: bitta serverda ketma-ket 3 ta (`CIRCUIT_BREAKER_THRESHOLD`) *maqsadli* (post-check'li)
   action `failed` → server `auto_remediation_paused` (bayroq + sabab + xabar + audit); keyin hamma playbook
   `skipped (circuit_breaker)`. Diagnostika (post-check yo'q) hisobga olinmaydi, shuning uchun uning muvaffaqiyati
   ketma-ketlikni uzmaydi. Tiklash: `servers resume-auto --hostname H` (hisob shu paytdan boshlanadi).

Bilib qabul qilingan cheklovlar:
- **Skip — shu alert uchun yakuniy.** (alert, playbook) juftligi uchun UNIQUE indeks tufayli `skipped` (cooldown, rate_limit,
  maintenance, ...) qayta urinilmaydi, alert hali yonib turgan bo'lsa ham; qayta urinish uchun alert yopilib, yangidan yonishi kerak.
  Sabab: ommaviy qayta urinish "bo'ron"i va noaniq xatti-harakatdan qochish. Operator qo'lda `commands send` qila oladi.
- **Cooldown / kvota** faqat haqiqatan boshlangan action'larni hisoblaydi: `skipped`, `rejected`, `expired` hisobga kirmaydi
  (javobsiz tasdiq real tuzatishni to'sib qo'ymasin).
- **Circuit breaker** `failed` ni infratuzilma xatosidan (buyruq `timed_out`/`expired`) ajratmaydi: agent o'chiq bo'lsa ham
  ketma-ket 3 ta shunday action serverni pauza qiladi (`server_offline` skip'i asosiy himoya).
- **Bekor qilish:** kill switch / maintenance / `is_active` / pauza tasdiq paytida va har keyingi real qadam oldidan qayta
  tekshiriladi (`blocked_reason`); tasdiq kutayotgan action `skipped (approval refused: ...)` bo'ladi, ko'p qadamli action
  `failed (aborted ...)` (breaker'ga hisoblanmaydi).
- **Qo'riq fail-closed:** `process.kill_top` uchun dry-run natijasida `target.pid/name` bo'lmasa tasdiq so'ralmaydi (`skipped`).
- Ruxsatsiz callback'lar har biri `audit_logs` ga yoziladi (throttle yo'q): guruh a'zosi jadvalni to'ldirishi mumkin.

### 9. Holat mashinasi (`actions.phase` + `status`)
```
L1/L2:  running[steps] → [post_check] → succeeded | failed
L3:     pending_approval[dry_run] → pending_approval[approval] → running[steps] → [post_check] → succeeded | failed
                                  ├→ rejected   └→ expired        (dry-run xatosi → skipped)
har qanday: skipped (kill_switch | maintenance | cooldown | rate_limit | circuit_breaker | invalid_params | ...)
```
DB invarianti: `phase='done'` ⇔ status terminal (`ck_actions_done_iff_terminal`). Holat bazada saqlanadi —
responder qayta ishga tushsa action'lar qolgan joyidan davom etadi. Har o'tish `audit_logs` ga yoziladi (kim/nima/nima uchun).

## Tezis metrikalari: `v_incident_timeline`
Bir insident — bir qator. Ta'riflar:
| Ustun | Ma'no |
|---|---|
| `first_breach_at` | insident alert'lari orasida eng erta `first_breach_at` — chegaradan o'tishning **birinchi o'lchangan namunasi** (haqiqiy nosozlik boshlanishi tizimga noma'lum) |
| `detected_at` | insident ochilgan payt (alert yondi) |
| `first_action_at` | birinchi haqiqatan boshlangan action (`started_at`; skipped/rejected/expired hisobga olinmaydi) |
| `first_fix_attempt_at` | shunday, lekin faqat maqsadli (post-check'li) action |
| `action_succeeded_at` | post-check'dan o'tgan birinchi action tugagan payt |
| `resolved_at` | insident `resolved` (oxirgi alert yopilgan payt) |
Hosilalar: `detection_latency_s = detected − first_breach`, `response_latency_s = first_action − detected`,
`fix_latency_s = action_succeeded − detected`, **MTTR = resolved − detected**. Eslatma: `resolved_at` — oxirgi alert
yopilgan payt (insident `incident_resolve_after_seconds` jimlikdan keyin yopiladi, lekin vaqt alert yopilgan paytga qo'yiladi).

## Oqibatlar
- (+) Har qadam tekshiriladi va izlanadi; noto'g'ri avtomatik amalning zarari cheklangan; tasdiq soxtalashtirib bo'lmaydi.
- (−) L1 uchun ham kamida: aniqlash (≥30 s `for_seconds`) + responder tick (≤3 s) + poll (≤5 s) + bajarish.
- (−) Responder xabarlarining bir qismi analyzer outbox'iga bog'liq (analyzer o'chiq bo'lsa xabar kechikadi; alert ham bo'lmaydi).
- (−) Tasdiq xabari yuborilib, DB yozuvidan oldin jarayon qulasa, qayta ishga tushganda ikkinchi xabar ketishi mumkin
  (ikkalasi ham bitta action'ga tegishli; birinchi qaror yutadi).
- Kill switch hozircha muhit o'zgaruvchisi (o'zgartirish uchun servisni qayta yaratish kerak).
