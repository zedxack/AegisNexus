# 10 — Autentifikatsiya va dashboard API (Stage 10a)

> Holat: **10a (auth + API) bajarildi; 10b (frontend) bajarilmagan.** Qaror: ADR 0010. Raqamlar — haqiqiy testbed
> stack'idagi o'lchovlar (3 server, 833 mingdan ortiq `metric_samples` qatori) va testlar chiqishi. Hali o'lchanmagan
> narsa shunday deb yozilgan.

## 1. Muammo
Tizim ikki kanal orqali boshqariladi: CLI (serverga kirish kerak) va Telegram. Operator uchun uchinchi — brauzer
kanali kerak: holatni ko'rish, L3 amalni tasdiqlash, kill switch. Ilmiy/muhandislik savol: **yangi kanal xavfsizlik
darajasini pasaytirmasdan** qanday qo'shiladi? Xavf — veb-tasdiq Telegramdagi tekshiruvlarni (HMAC, chat, muddat,
atomik bir martalik qaror, kill switch, circuit breaker) aylanib o'tuvchi alohida kod yo'liga aylanishi.

## 2. Usul
**Autentifikatsiya.** Server tomonli opaque sessiya (JWT emas): rol o'zgarishi va foydalanuvchini o'chirish *keyingi
so'rovdayoq* kuchga kiradi, logout haqiqiy. Cookie: tasodifiy 256-bit, DB'da faqat SHA-256, `HttpOnly; SameSite=Strict`.
Parol — argon2id. Mavjud bo'lmagan foydalanuvchi uchun ham soxta hash tekshiriladi (vaqt orqali nomni bilish yo'q).
**CSRF.** `SameSite=Strict` + sessiyaga bog'liq token (`X-CSRF-Token`, doimiy vaqtli taqqoslash) + `Origin`↔`Host` tekshiruvi.
**Rate limit.** `audit_logs` dan hisoblanadi (5 xato/5 daq foydalanuvchi bo'yicha, 20 — IP bo'yicha): yangi jadval yo'q,
qayta ishga tushganda saqlanadi.
**Yozish yo'li.** `POST /actions/{id}/approve|reject` Telegram va CLI chaqiradigan **o'sha** `responder.approvals.decide()` ni
chaqiradi. API faqat avtorizatsiyani (sessiya + rol) almashtiradi.
**Kill switch.** Avval faqat env; endi `env AND db`. Veb uni istalgan paytda o'chira oladi; env `false` bo'lsa yoqishni **rad etadi**
(409, `autoremediation.set_refused` audit'da, DB o'zgarmaydi) — fail-safe: operatorning ruxsati hamma narsadan ustun.
**"Faqat kuzatish."** Dizayn va'da qilgan xatti-harakat: amal rad etiladi + insidentga `watch_until = +30 daq`; responder
shu vaqt yangi avto-amal yaratmaydi (`skipped: watch_only`).
**Kutilgan oraliq.** `detector_state` dagi *hozirgi* baseline'ni oynaga proyeksiya (`expected ± k·σ`, mavsumiy bucket bo'lsa
shu bucket o'rtachasi) — analyzer'ning `step_ewma` formulasi bilan bir xil kod. Tarixiy "o'sha paytdagi" oraliq emas
(DB faqat joriy holatni saqlaydi); javobda `band.kind="current_baseline"`.
**Jonli yangilanish.** SSE + DB polling (2 s): ishlab chiqaruvchilar boshqa jarayonlar. Audit natijasi: analyzer incident UPDATE'lari
`updated_at` ni o'zi qo'yar edi, lekin `alerts`/`actions` da bunday ustun yo'q va responder'ning faza o'tishlari (`dry_run→approval`)
statusni ham o'zgartirmaydi — oqim ularni ko'rmas edi. Yechim: migratsiya `0009` (ustunlar + `touch_updated_at()` triggeri).

## 3. Amalga oshirish
`app/auth/` (parol, sessiya, CSRF/rol bog'liqliklari, audit, rate limit), `app/api/v1/{auth,dashboard,control,stream}.py`,
`app/services/{dashboard,baseline,runtime}.py`, migratsiya `0008` (`user_sessions`, `runtime_settings`, `incidents.watch_until`,
`audit_logs(action, ts)` indeksi), CLI `users add|list|set-role|disable`. Responder'da ikki o'zgarish: kill switch DB'dan
o'qiladi; `watch_only` sababi. Hujjat: `docs/api.md`.

## 4. Natijalar (o'lchangan)
**Testlar** (haqiqiy PostgreSQL, mock yo'q): yangi 80 ta — auth 41 (cookie bayroqlari, argon2id, bir xil 401 javob,
rate limit, o'chirilgan foydalanuvchi, muddati o'tgan sessiya, CSRF, `Origin`, 3 rol × 4 yozuv endpointi, 14 himoyalangan
o'qish yo'li), control 15, dashboard 13, SSE 8 (generator + haqiqiy uvicorn HTTP oqimi; analyzer eskalatsiyasi; faza o'zgarishi; trigger), CLI 3.
**Telegram bilan paritet** (`test_api_approval_is_identical_to_the_telegram_path`): bir xil ikki L3 amal, biri API, biri
`handle_callback` orqali tasdiqlandi — holat, `steps` (jumladan `expect_pid=4321` muzlatilgan nishon), navbatga qo'yilgan
buyruq va umumiy audit izi **teng**; farq faqat `decided_by` (`user:<nom>` / `telegram:<id>`) va API'ning qo'shimcha
`api.action_decision` qatori (IP bilan). Rad etish uchun ham xuddi shunday. Ikkinchi qaror, muddati o'tgan tasdiq, kill switch
(DB) — 409 va buyruq navbatga **qo'yilmaydi**.
**Haqiqiy stack** (`make up`, jonli agentlar): login 200 + cookie; himoyasiz so'rov 401; CSRFsiz PUT 403; viewer PUT 403;
admin kill switch o'chirildi/yoqildi, `audit_logs` da foydalanuvchi va IP bilan ikki qator.
**Kechikish** (haqiqiy stack, 5 o'lchovning medianasi, localhost; n kichik — taxminiy): login (argon2id) 0.22 s;
`/overview` 51 ms; `/servers` 30 ms; `/servers/{h}` 12 ms; seriya 1 soat 15 ms, 24 soat 22 ms; `/incidents` 11 ms; `/actions` 13 ms.
**SSE kechikishi**: DB'dagi o'zgarishdan hodisagacha 0.54–2.58 s (5 o'lchov); bu `docker exec psql` ishga tushishining
≈0.4–0.5 s ni o'z ichiga oladi, yuqori chegara = polling davri 2 s + qo'shimcha.
**KPI**: `/overview` dagi MTTD (45.3 s, aniq nosozliklar), MTTR (119.7 s), nozik nosozlik 0/20 (statik) — commit qilingan
`baseline-*` natijalaridan **hisoblangan** (`source` maydonida run nomi), jonli statistika emas.

## 5. Cheklovlar va xavflar (halol)
* Sessiya cookie'si o'g'irlansa — operator huquqi bilan tasdiqlash mumkin; yengillashtirish: 12 soat, `HttpOnly`, audit; to'liq
  yechim (2FA) qilinmagan.
* Rate limit to'g'ri foydalanuvchini 5 daqiqaga bloklashi mumkin (DoS) — bitta-foydalanuvchili tizimda qabul qilingan.
* HTTP (TLS yo'q): `Secure` bayrog'i `SESSION_COOKIE_SECURE` bilan; HTTPS — Stage 12.
* "Kutilgan oraliq" — hozirgi baseline'ning proyeksiyasi, tarixiy emas; kunlar oldingi nuqta uchun "o'sha paytdagi" emas.
* Agent ruxsatlari ("4 ta amal turi" dizaynda): agent o'z `agent.yml` siyosatini backend'ga **yubormaydi**; API faqat
  backend ro'yxatini (`backend_command_types`) beradi. Dizayndagi raqam hozircha manbasiz.
* Dizayndagi "Tushuntirish" matni (LLM) — Stage 11; API `signal` (kuzatilgan/kutilgan/σ) va alert xabarlarini beradi, matnni emas.
* Hamma testlar localhost'da; ko'p foydalanuvchili yuklama o'lchanmagan.
* SSE hodisasining `id` si — o'zgarish vaqti (mikrosekund); bir xil mikrosekundli ikki hodisa `Last-Event-ID` bilan davom
  ettirilganda ikkinchisi tushib qolishi mumkin (mijoz qayta ulanganda baribir ro'yxatni qayta o'qiydi).
* Qayta ishga tushirishda yo'qolgan hodisa yo'q, lekin kechikkan commit (>2 s eski vaqt belgisi bilan) oqimda ko'rinmasligi mumkin.

## 6. Diplomga
2-bob: sessiya vs JWT taqqoslash jadvali (ADR 0010 §2), CSRF uch qavati, "bir xil yo'l" prinsipi. 3-bob: modul sxemasi.
4-bob: paritet testi va kechikish jadvali. Frontend (10b) natijalari keyingi bobda.

## 7. Mustaqil ko'rib chiqish (reviewer subagent) va tuzatishlar
Reviewer auth chetlab o'tish, SQL in'ektsiya, path traversal, tasdiqlash paritetida **muammo topmadi**. Haqiqiy kamchiliklar: (1) login throttle
parallel so'rovlarda aylanib o'tilardi (hammasi "0 xato" ni o'qirdi) — tuzatildi, 30 parallel urinishdan 5 tasi baholanadi (test);
(2) ochiq SSE oqimi sessiya tugagach ham ma'lumot yuborardi — endi har pollda tekshiriladi (test); (3) kechikib commit bo'lgan qator
oqimdan tushib qolishi mumkin edi — oyna 2 s→10 s (test), qolgan cheklov ADR §13 da; (4) noto'g'ri `Last-Event-ID` 500 berardi (test);
(5) argon2 event loop'ni to'sardi (`to_thread`). Hujjatlangan, kodga olinmagan: proksi ortida IP limiti, backend/responder env mosligi, viewer ko'radigan maydonlar.
Migratsiya `0007→0009→0007→head→base` sikli xatosiz o'tdi.
