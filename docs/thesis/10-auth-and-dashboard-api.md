# 10 — Autentifikatsiya, dashboard API (10a), web dashboard (10b) va V2 "operator stoli" (10c)

> Holat: **10a (auth + API), 10b (React dashboard, 8-bo'lim) va 10c (V2 qayta bezash, 9-bo'lim) bajarildi.** Qaror: ADR 0010. Raqamlar — haqiqiy testbed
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
4-bob: paritet testi va kechikish jadvali. Frontend (10b) — 8-bo'lim.

## 7. Mustaqil ko'rib chiqish (reviewer subagent) va tuzatishlar
Reviewer auth chetlab o'tish, SQL in'ektsiya, path traversal, tasdiqlash paritetida **muammo topmadi**. Haqiqiy kamchiliklar: (1) login throttle
parallel so'rovlarda aylanib o'tilardi (hammasi "0 xato" ni o'qirdi) — tuzatildi, 30 parallel urinishdan 5 tasi baholanadi (test);
(2) ochiq SSE oqimi sessiya tugagach ham ma'lumot yuborardi — endi har pollda tekshiriladi (test); (3) kechikib commit bo'lgan qator
oqimdan tushib qolishi mumkin edi — oyna 2 s→10 s (test), qolgan cheklov ADR §13 da; (4) noto'g'ri `Last-Event-ID` 500 berardi (test);
(5) argon2 event loop'ni to'sardi (`to_thread`). Hujjatlangan, kodga olinmagan: proksi ortida IP limiti, backend/responder env mosligi, viewer ko'radigan maydonlar.
Migratsiya `0007→0009→0007→head→base` sikli xatosiz o'tdi.

## 8. 10b — Web dashboard (frontend)
**Usul.** React 19 + Vite + TypeScript (strict), TanStack Query; jonli yangilanish — `EventSource('/api/v1/stream')` hodisasi
tegishli so'rovlarni invalidatsiya qiladi, ma'lumot esa doim oddiy o'qish API'sidan qayta olinadi (ruxsat va shakl bir joyda).
Grafiklar qo'lda SVG (`src/lib/chart.ts`, sof funksiyalar, testlangan): haqiqiy chiziq, "kutilgan oraliq · joriy baza bo'yicha"
(ADR §6 halollik izohi grafik ostida), anomaliya belgisi (alertning `first_breach_at`), disk uchun Theil–Sen prognoz chizig'i va
95 % chegara. Barcha matnlar bitta modulda (`src/strings.ts`). Dashboard backend imijida (multi-stage, runtime'da Node yo'q)
va API bilan **bitta origin**da (`app/web.py`): CORS yo'q, `SameSite=Strict` cookie ishlaydi, CSP `default-src 'self'` va
`'unsafe-inline'` siz; shriftlar `dist` ichida — internetsiz ishlaydi (CI: HTML/CSS da tashqi URL yo'q).
"Nima bo'lyapti?" — **deterministik shablon** (`src/lib/explain.ts`), "Avtomatik xulosa · sun'iy intellekt emas" deb
belgilangan: kuzatilgan / kutilgan / σ / detektor / qachondan — faqat API maydonlaridan; kutilgan qiymat va σ faqat ochiq
hodisada (joriy baza), hal bo'lganida — alert paytidagi qiymat, detektor chegarasi, davomiylik; birlashgan hodisada hozir faol
alertlar (har biri o'z qiymati va chegarasi bilan) ham aytiladi.

**Rollar.** Tasdiqlash / faqat kuzatish / rad etish tugmalari faqat `operator+` ga; kill switch faqat `admin` ga, env
`AUTOREMEDIATION_ENABLED=false` bo'lsa qulflangan va sababi yoziladi. Server baribir 403/409 qaytaradi; tugmalar 10a dagi
**o'sha** `decide()` ni chaqiradi (yangi yozish yo'li yo'q).

**Natijalar (o'lchangan).**
* **Bundle** (yakuniy build, `gzip -9`): JS jami 118 443 bayt (asosiy chunk 108 924 B; 7 ta sahifa lazy-chunk 0,9–4,3 KB), CSS 4,0 KB;
  shriftlar (woff2) 136 KB. Byudjet 300 KB — ishlatilgani 39 %. CI ham har push'da o'lchaydi va > 307 200 B bo'lsa yiqiladi (`frontend` job).
* **Testlar**: Vitest 29 (formatlash, rollar/kill switch qulfi, xulosa shabloni, grafik matematikasi, audit xronologiyasi, Markdown
  kichik to'plami — HTML matn bo'lib qoladi); backend `test_web.py` 8 (SPA fallback — nuqtali hostname ham, `immutable` aktivlar, yo'q fayl 404,
  noma'lum `/api/*` JSON 404, path traversal, NUL bayt 404, HEAD, CSP, build yo'qligida hech narsa ulanmaydi).
* **E2E (haqiqiy stek, `scripts/e2e-frontend.sh`)**: Playwright (Chromium) desktop 1440 — 4/4, telefon 390 — 2/2 (yakuniy yugurish 2026-12-04 08:02–08:13 UTC, telefon takrori 08:16–08:26; tozalash/quritish ≈ 7 daq).
  Har sahifada axe WCAG 2.1 A/AA (rang kontrasti bilan) — 0 buzilish; konsol/CSP xatosi — 0. Viewer haqiqiy kutilayotgan L3
  amalni ko'radi, lekin tugma yo'q; operator **klaviatura** bilan (Tab → Enter, ko'rinadigan fokus) tasdiqlaydi; telefonda
  qaror birinchi ekranda (tugma ≥ 48 px, yon tomonga scroll yo'q), "Toʻliq hodisani ochish" xronologiyani ochadi.
* **Brauzer orqali tasdiqlangan haqiqiy L3 amallar** (testbed web-01; vaqtlar audit jurnalidan, nosozlik boshlanishi e2e
  logidan; n = 5, kichik tanlama — taxminiy):

| amal | nosozlik (kanal) | nosozlik → alert | so'rov → dry-run tayyor | tasdiq → tugadi (qadam + post-check) | natija |
|---|---|---|---|---|---|
| `kill_mem_hog` #3749df23 | mem (desktop) | 80 s | 6,2 s | 74,0 s | succeeded, post-check o'tdi |
| `kill_mem_hog` #8889dd85 | mem (desktop) | 79 s | 3,3 s | 78,1 s | succeeded, post-check o'tdi |
| `kill_cpu_hog` #1598a934 | cpu (telefon) | 93 s | 6,2 s | 87,7 s | succeeded, post-check o'tdi |
| `kill_mem_hog` #8657f7f7 | mem (desktop) | 65 s | 3,1 s | 75,0 s | succeeded, post-check o'tdi |
| `kill_cpu_hog` #eff7a681 | cpu (telefon) | 95 s | 3,1 s | 94,4 s | succeeded, post-check o'tdi |

  Mediana: nosozlik → alert 80 s, dry-run 3,3 s, tasdiqdan keyin 78,1 s (qadam + post-check; post-check alert tugashini kutadi, alert esa
  `clear_for_seconds: 60` dan keyin tugaydi). Nosozlik → alert ≈ statik qoidaning `for_seconds: 60` + agent davri 15 s
  (`deploy/rules/static.yml`); bu MTTD baseline'idan (45 s) uzun, chunki bu yerda L3 playbook'ni ishga tushiradigan **statik**
  `mem_high`/`cpu_high` alerti o'lchangan. Oltinchi tasdiq (#51284b10) **muvaffaqiyatsiz**: skript telefon testi tugashi bilan
  nosozlikni to'xtatgan, agent qadamni bajarishdan oldin nishon o'zgarganini ko'rib rad etgan ("target changed ... nothing
  killed") — skript xatosi, tuzatildi (nosozlik endi tasdiqlangan amal bajarilgandan keyin to'xtatiladi), takroriy yugurish
  (#eff7a681) muvaffaqiyatli.

**Skrinshotlar** (v1 ko'rinishi; keyingi versiyalar bilan almashtirilgan — git tarixida; haqiqiy stekdan, e2e vaqtida avtomatik): 01 login, 02 umumiy holat, 03 hodisa
(tasdiq kutilmoqda), 04 hodisa (tasdiqlandi), 05 server (kutilgan oraliq), 06 hodisalar, 07 amallar, 08 amal tafsiloti
(dry-run), 09 playbooklar, 10 himoya, 11 tajribalar — desktop 1440; 21–31 — telefon 390 (login, umumiy holat, ro'yxatlar,
menyu, hodisa tasdig'i oldin/keyin, server).

**Cheklovlar (halol).**
* `signal` (API) birinchi alertdan quriladi: mem bilan ochilib, keyin cpu qo'shilgan hodisada sarlavha va asosiy raqamlar xotira
  haqida qoladi; xulosa buni "Hozir faol" jumlasi bilan to'ldiradi, lekin sarlavha/`signal` ni backend o'zgartirmaydi (Suggestions).
* E2E faqat lokal (testbed + ≈ 15–25 daqiqa + `kill_*` playbook'lari soatiga 2 marta): CI da faqat lint/tsc/Vitest/build/audit.
* Tasdiqlagan test foydalanuvchisi o'chirilmaydi, `disable` qilinadi (FK `actions.approved_by` — kim tasdiqlaganini saqlaydi).
* **E2E tozalashidagi xato (topildi va tuzatildi).** Dastlabki skript Telegram'ni testdan keyin darhol qayta yoqardi. Natijada
  e2e paytida boshlangan voqealar haqiqiy chatga yetib bordi: bitta L3 tasdiq so'rovi (#aea660cb — chatdan tasdiqlandi,
  agent qo'riqlovi nishon o'zgarganini ko'rib **hech narsani o'ldirmadi**: `target changed ... nothing killed`) va 4 ta xabar
  (`action_expired`, `action_failed`, `action_done`, `incident_resolved`; `notifications` jadvali, status `sent`).
  Sabablar: (1) ochiq qolgan test amali; (2) post-check (≤ 4 daq) va insident yopilishi (300 s) Telegram qayta yoqilgandan
  keyin tugadi; (3) `fault.sh` TERM'ni faqat 600 s lik fon buyrug'i tugagach bajaradi — nosozlik to'xtamasdi (reviewer topdi).
  Tuzatish: tozalash avval nosozlik jarayonini konteyner ichida o'ldiradi, so'ng **Telegram hali o'chiq holda** yugurishni
  "quritadi" — kutayotgan L3 amallar CLI orqali rad etiladi, hamma amal yakuniy holatga, server tinch holatga kelguncha
  kutiladi, yugurishning navbatdagi xabarlari `disabled` qilinadi — va faqat shundan keyin standart sozlama tiklanadi.
* ESLint 9 (eslint-plugin-jsx-a11y hali 10 ni qo'llamaydi; npm "no longer supported" ogohlantiradi, zaiflik yo'q).

## 9. 10c — V2 "operator stoli" (qayta bezash)
**Usul.** Tasdiqlangan V2 dizayn (`docs/design/v2/Desk*.dc.html`; V1 tarix uchun qoldirilgan, ADR 0010 §10.2) — skeuomorfik
"operator stoli": zig'ir mato fon, tikilgan charm yon panel, cho'tkalangan po'lat panellar, latun tugmalar, qog'oz, yopishqoq
eslatmalar, Dymo yorliqlar, rezina muhrlar, LCD, CRT ossillograf, "greenbar" printer qog'ozi, probka doska, chiziqli daftar.
Hammasi **faqat CSS gradientlari** bilan (rasm fayllari yo'q, CSP o'zgarmadi); shriftlar `@fontsource` orqali `dist` ichida
(Playfair Display, Inter, Caveat, Courier Prime, VT323; latin + latin-ext) — internetsiz ishlaydi. Yangi komponentlar:
`AnalogGauge` (270° shkala; strelka — oxirgi namuna, adaptiv oraliq va kutilgan qiymat belgisi, statik warn/crit yoylari),
`Oscilloscope`, `RackUnit`, `GuardedButton` (L3 tasdiq qopqoq ostida: avval qopqoqni ochish, keyin tugma; klaviatura: Tab → Enter
→ Tab → Enter, Esc — yopish, fokus qopqoqqa qaytadi), qizil qopqoqli `KillSwitch` (faqat admin; env o'chirgan bo'lsa qulf
plastinkasi va sababi), `StickyNote`, `Ledger`, `GreenbarPrintout`, `CorkBoard`. Ekranlar: umumiy holat stoli, `/servers`
(javon + asboblar paneli: barcha detektorlar bitta shkalada), hodisa varag'i va 390 px "pager" kartasi, hodisalar probka
doskasi, tajribalar daftari (run ID lar bilan).

**Ma'lumot qoidalari.** Har bir raqam API dan. Yopishqoq eslatmalar haqiqiy holatdan hosil qilinadi (`src/lib/notes.ts`, sof
funksiya): kutilayotgan tasdiq, diqqat talab qiladigan server, bugungi avtotuzatish; hech narsa bo'lmasa — tinch bo'sh holat.
"Bugun N ta amal" faqat **haqiqatan bajarilgan** (`succeeded`/`failed`) amallarni sanaydi; ro'yxat sahifasi (≤ 500 qator) kun
boshigacha yetmasa son "N+" (pastki chegara) deb ko'rsatiladi. Sayqal: σ "> 10σ" bilan cheklangan, qisqa sarlavha (raqamlar
pastki satrda), cooldown o'tkazishlari xronologiyada bitta qatorga yig'iladi (×N), ish stolida Telegram matni yo'q, disk
prognozida "o'sish yo'q" holati, server rollari odam tilida.

**Natijalar (o'lchangan).**
* **Bundle** (yakuniy build, `gzip -9`): JS jami **133 791 B** — byudjet 307 200 B ning **43,6 %** (asosiy chunk 117 547 B; 7 ta
  sahifa lazy-chunk 1,0–4,5 KB). CSS 43 202 B (gzip 9 952 B). 10b ga nisbatan JS +15,3 KB, CSS gzip +6 KB.
* **Shriftlar alohida**: woff2 — 23 fayl, 532 996 B (Inter 187 448; Caveat 138 028; Playfair Display 109 560; Courier Prime
  63 652; VT323 34 308) + eski brauzerlar uchun woff 622 016 B (Chromium uni so'ramadi). Brauzerda o'lchandi (Playwright,
  bo'sh kesh): login sahifasi — 9 fayl, 223 576 B; 9 ta ekrandan keyin — **23 faylning hammasi, 532 996 B** (keyin `immutable`
  keshdan). Sabab: `@fontsource` ning subset fayllarida (`latin-400.css` va h.k.) `unicode-range` yo'q, shuning uchun brauzer
  latin-ext va greek fayllarini ham yuklaydi. 10b da 136 KB edi — o'sish 5 ta shrift oilasi hisobiga (dizayn talabi).
* **HTML/CSS da tashqi URL yo'q** (CI tekshiruvi ham shuni qiladi).
* **Testlar**: Vitest 46 (shkala geometriyasi, eslatmalar hosil qilish va "N+" chegarasi, σ cheklovi, sarlavha qisqartirish,
  o'tkazishlarni yig'ish va 10b testlari); backend jami 527 (shu jumladan `test_dashboard_api.py` 15 — statik qoida chegaralari
  glob, fayl o'zgarishi va buzilgan fayl bilan), agent 95; `make lint`, `make typecheck` (mypy 0 xato) — toza.
* **E2E (haqiqiy stek, Telegram o'chiq)**: yakuniy yugurish 2026-12-05 06:04–06:15 UTC (qopqoq tuzatishidan keyin) — desktop
  1440: **4/4** (2,4 daq), telefon 390: **2/2** (1,6 daq); quritish/tozalash 6,7 daq. Undagi ikkita L3 amal (#01a244ce
  `kill_mem_hog`, #01a244d1 `kill_cpu_hog`) — succeeded, `post_check_passed = true`. Oldingi o'tgan yugurishlar: 2026-12-04
  19:36–19:47 va 2026-12-05 04:12–04:23 (ikkalasi 4/4 + 2/2). axe WCAG 2.1 A/AA (rang kontrasti bilan) desktopdagi har bir ekranda
  va telefondagi tasdiq ekranida — 0 buzilish; konsol/CSP xatosi — 0. Telefon ro'yxat ekranlarida axe ishlamaydi, faqat yon
  scroll yo'qligi tekshiriladi (cheklov). Viewer haqiqiy kutilayotgan L3 amalni ko'radi, qaror tugmasi va kill switch qopqog'i
  yo'q (qulf plastinkasi + "Faqat administrator…"). Operator **klaviatura** bilan: qopqoqqa Tab (ko'rinadigan fokus) → Enter
  (qopqoq ochildi, `aria-expanded=true`) → Tab → Enter; qopqoq yopiq paytda tasdiq tugmasi `disabled`. Telefonda qopqoq,
  tasdiq va "Rad etish" birinchi ekranda (pastki chegara ≤ 844 px, balandlik ≥ 44 px).
* **Brauzer orqali tasdiqlangan haqiqiy L3 amallar** (testbed web-01; vaqtlar `audit_logs`, `alerts`, `actions` jadvallaridan,
  nosozlik boshlanishi e2e logidan; n = 3, kichik tanlama — taxminiy):

| amal | nosozlik (kanal) | nosozlik → alert | so'rov → dry-run tayyor | tasdiq → tugadi (qadam + post-check) | natija |
|---|---|---|---|---|---|
| `kill_mem_hog` #96d8f93c | mem (desktop, 19:15 yugurish) | 79 s | 3,1 s | 75,4 s | succeeded, post-check o'tdi |
| `kill_mem_hog` #337aef18 | mem (desktop, klaviatura) | 79 s | 6,1 s | 83,9 s | succeeded, post-check o'tdi |
| `kill_cpu_hog` #1dd73c53 | cpu (telefon, tap) | 82 s | 6,2 s | 77,8 s | succeeded, post-check o'tdi |

  Mediana: nosozlik → alert 79 s, dry-run 6,1 s, tasdiqdan keyin 77,8 s. 10b dagi o'lchovlarga mos (80 s / 3,3 s / 78,1 s):
  qayta bezash tasdiq yo'lini o'zgartirmadi — tugma o'sha `decide()` ni chaqiradi. #96d8f93c — 19:15 dagi yugurishdan: unda
  tasdiq testi o'tgan, keyingi test yiqilgan (pastda).

**E2E paytida topilgan va tuzatilgan xatolar (halol).** To'rtta yugurish yiqildi (1–4), keyingi uchtasi o'tdi (loglar:
`experiments/logs/e2e-10c-*.log`, git'da emas); har bir yiqilgan yugurish
Telegram o'chiq holda to'g'ri quritildi (qolgan L3 amallar CLI orqali rad etildi, haqiqiy chatga hech narsa ketmadi).
1. 10:06 — axe `label-content-name-mismatch` (WCAG 2.5.3): javon qatorlari va doska kartalarining `aria-label` i ko'rinadigan
   matnni o'z ichiga olmagan. Tuzatish: havola nomi ko'rinadigan matndan olinadi.
2. 10:31 — Playwright strict mode: "Tasdiqlash va bajarish" nomi ham qopqoqqa, ham tugmaga mos kelgan. Tuzatish: aniq nom
   (`exact`); qopqoq yozuviga o'z qorong'i foni berildi (kontrast), izoh faqat desktopda (telefonda tugmalar birinchi ekranda qoladi).
3. 19:15 — "Dry-run natijasi" kutilgan, lekin greenbar sarlavhasi JS da katta harfga o'giriladi. Test xatosi; katta-kichik
   harfni farqlamaydigan tekshiruv.
4. 19:25 dagi yugurish (19:26:50 da) — `ECONNRESET`: test API ni har 5 s da so'ragan, uvicorn ning keep-alive vaqti ham 5 s — server bo'sh ulanishni aynan
   qayta ishlatilayotgan paytda yopgan. Tuzatish: so'rov oralig'i 3 s, vaqtinchalik tarmoq xatosi qayta urinadi (HTTP xato yashirilmaydi).
   Isbot (2026-12-05, xuddi shu Playwright mijozi va backend, 8 parallel ulanish × 40 so'rov): oraliq 4990–4998 ms da
   120 dan 19 tasi aynan `socket hang up (ECONNRESET)`; 5000–5020 ms va 3000 ms da — 0. Ilova xatosi emas (HTTP keep-alive
   standart xatti-harakati), test xatosi. Tuzatishdan keyingi yugurishlar (19:36, 04:12, 06:04) — 0 uzilish.
5. (E2E yugurishi emas.) Admin sifatida oldindan axe tekshiruvi: kill switch qopqog'ining nomi ko'rinadigan "QOPQOQ" so'zini o'z ichiga olmagan
   (2.5.3). Tuzatish: nomlar ko'rinadigan matn bilan boshlanadi; qayta tekshiruv — 0 buzilish.
Yiqilgan yugurishlarning `trace.zip`/`error-context.md` fayllari saqlanmagan: Playwright `test-results/` ni har ishga
tushishda o'chiradi, aniq xato matni faqat loglarda qolgan. Endi `scripts/e2e-frontend.sh` Playwright yiqilsa
`test-results/` ni `experiments/logs/e2e-<vaqt>-<loyiha>/` ga ko'chiradi (git'da emas; atayin yiqitilgan sinov yugurishida
tekshirildi: `trace.zip` va `error-context.md` ko'chirildi, skript chiqish kodi 1). Trace login formasini yozadi, ya'ni shu
yugurishning bir martalik parolini saqlashi mumkin: papka faqat egasiga ochiq (`chmod go-rwx`), commit qilinmaydi.
(Shuningdek: noutbuk uyqu rejimiga o'tishidan oldin kutish skripti `pgrep -f` bilan o'zini topib, yakuniy yugurishni
boshlamagan — bu ish jarayoni xatosi, mahsulot emas; yugurish qo'lda qayta boshlandi.)

**Mustaqil ko'rib chiqish (reviewer) va tuzatishlar.** Topilganlar va tuzatilgani: (1) bugungi amallar sonida holatlar aralash
va sahifa bilan kesilgan edi → faqat bajarilganlar, limit 500, kesilsa "N+"; (2) statik qoidalar har so'rovda o'qilardi → fayl
versiyasi (mtime) bo'yicha keshlanadi, buzilgan faylda bitta ogohlantirish va bo'sh ro'yxat; (3) ochiq qopqoq tasmasi
bosishlarni ushlab qolardi → `pointer-events: none`; (4) bosishdan keyin fokus `<body>` ga tushardi → qopqoqqa qaytadi;
(5) ikki qopqoqning nomi bir xil edi → alohida nomlar; (6) disk qatorlari so'rovi ikki marta va yangilanishsiz edi → bitta, 60 s;
(7) NET shkalasi `lo` ni tanlashi mumkin edi → chiqarib tashlandi; (8) takroriy React kaliti; (9) env o'chirgan holat ikki marta
ko'rsatilardi; (10) backend testi jonli `static.yml` ga bog'liq edi → vaqtinchalik fayl bilan test.
Merge oldidan foydalanuvchi ko'rib chiqishi: desktopda ochiq qopqoq ingichka sariq chiziq bo'lib panel chetlaridan
chiqib turgan (03b skrinshot). Sabab: ochiq qopqoq `perspective(360px) rotateX(80deg)` bilan aylantirilgan, uning fokus
halqasi (`--focus-dark`, sariq) proyeksiyada korpusdan ancha keng chiziqqa aylangan. Tuzatish: ochiq qopqoq 3D aylantirishsiz
korpusning yuqori chetidagi 7 px "sharnir" tasmasiga yig'iladi; u fokuslanuvchi tugma bo'lib qoladi (Esc/Enter yopadi,
`aria-expanded`), `pointer-events: none` saqlangan; fokus halqasi korpusning yuqori chetida turadi (≈3 px yuqoriga chiqadi,
lekin panel chetlaridan chiqmaydi; 03b va 29b skrinshotlari). Qoldiq kamchilik: tasma o'rtasida bo'sh yorliqning qora foni
kichik chiziqcha bo'lib ko'rinadi (kosmetik; skrinshotlar yakuniy yugurishga mos qolishi uchun o'zgartirilmadi).

**Skrinshotlar** (`docs/thesis/10-dashboard/v2/`, yakuniy o'tgan yugurishdan — 2026-12-05 06:04–06:08 UTC, avtomatik; 26 ta): 01 login, 02 umumiy holat stoli, 03 hodisa
(tasdiq kutilmoqda), **03b qopqoq ochiq**, 04 hodisa (tasdiqlandi), 05 server asboblar paneli, **05b `/servers`**, 06 probka
doska, 07 amallar daftari, 08 amal tafsiloti (dry-run greenbar), 09 playbooklar, 10 himoya, 11 tajribalar daftari — desktop
1440; 21 login, 22 umumiy holat, **22b serverlar**, 23–27 ro'yxatlar, 28 menyu, 29 pager (tasdiq kutilmoqda), **29b qopqoq
ochiq**, 30 tasdiqlandi, 31 server — telefon 390. Teksturalar sababli 17 ta PNG 0,5–1,8 MB chiqdi (pre-commit chegarasi
500 KiB); ular 256 rangli palitraga o'tkazildi (`scripts/shrink-screenshots.py`, e2e oxirida avtomatik; octree + Floyd–Steinberg).
Median-cut usuli rad etildi: kam uchraydigan qizil ranglarni (nishon, muhr siyohi, strelka) jigarrangga aylantirgan — bu
yerda qizil holat rangi. Chegaradan kichik fayllar yo'qotishsiz qoldi; eng kattasi endi 408 997 B.

**Cheklovlar (halol).**
* Vizual qatlam (materiallar, joylashuv) faqat e2e skrinshotlari va axe bilan tekshiriladi; Vitest faqat sof mantiqni qamraydi.
* Admin kill switch'ni almashtirish e2e da yo'q: bu jonli global sozlamani o'zgartirardi. Qopqoq brauzerda alohida skript bilan
  tekshirildi (qopqoq → richag faollashdi → Esc → fokus qopqoqqa qaytdi; `db_enabled` o'zgarmadi); mantig'i Vitest'da.
* Dizayndagi API ma'lumoti yo'q elementlar qo'yilmadi (ADR §10.2): qidiruv/Ctrl K, audit sahifasi, "AVTOTUZATISH 25/25"
  kartasi, KPI sparklinelari, jarayonlarning 15 daqiqalik o'zgarish ustuni, detektorlar holati paneli, McNemar/holdout xulosa
  eslatmalari, server diagnostikasi paneli.
* 8-bo'limdagi `signal` cheklovi skrinshotda ko'rinadi: telefon fazasidagi cpu tasdig'i mem bilan ochilgan o'sha hodisada
  (bitta serverda bitta ochiq hodisa), shuning uchun pager sarlavhasi xotira haqida.
* Skrinshotlar palitrali (yo'qotishli) — diplom uchun yetarli, lekin piksel-aniq emas.
* Shriftlar birinchi tashrifda 533 KB (JS dan ~4 baravar ko'p); `unicode-range` bilan latin-ext/greek yuklanmasdi
  (taklif sifatida qoldirildi, shrift sozlamasi bu bosqich oxirida o'zgartirilmadi).

## 10. 11a-5 — Dizayn v3 "Nazorat markazi"

**Nega o'zgardi.** 2026-12-08 da foydalanuvchi v3 yo'nalishini tanladi va V2 "operator stoli"ni bekor qildi.
`docs/design/v3/DESIGN.md` tamoyillari: ma'lumot birinchi (tekstura, qog'oz, skeuomorf elementlar yo'q); rang faqat ma'no
tashiydi (holat — yashil/sariq/qizil, interaktiv — ko'k) va doim matn yorlig'i bilan; diqqat talab qiladigan narsa tepada;
xavfli amal ikki qadamda; jonli, lekin tinch. V2 haqidagi o'lchangan kuzatuvlar (§9) shu qarorni qo'llab-quvvatlaydi:
shriftlar 533 KB edi va teksturalar sababli skrinshotlar 0,5–1,8 MB chiqardi. Foydalanuvchilar bilan qulaylik sinovi
o'tkazilmagan — "v3 yaxshiroq o'qiladi" degan da'vo o'lchanmagan.

**Nima o'zgardi.** Barcha ranglar bitta faylda (`frontend/src/tokens.css`); Inter + JetBrains Mono `@fontsource` orqali
(internetsiz). L3 tasdiq: belgi ("Nishon, qadamlar va dry-run natijasini tekshirdim") → "Tasdiqlash" faollashadi;
"Rad etish" har doim faol; qaror o'sha `decide()` yo'lidan o'tadi. Kill switch: tasdiq oynasi, faqat admin, env=false ustun.
Grafiklarda adaptiv kutilgan oraliq va statik chegaralar (DESIGN §5); foizli ko'rsatkichlar doim 0–100 shkalada.
Moslashuv: ≤ 1100 px ikonkali menyu, ≤ 760 px pastki menyu va bitta ustun. API shartnomasi o'zgarmadi; Sardor sahifasi
uchun faqat o'qiydigan qo'shimchalar kiritildi (thesis 11 §10).

**Maketdan ataylab chekinishlar** (maketda bor, API da ma'lumoti yo'q yoki qoidaga zid — qo'yilmadi yoki almashtirildi):
* Analyzer va Telegram holat pill'lari yo'q.
* Bannerda bitta tugma ("Ko'rib chiqish" + "Tasdiqlash…" o'rniga); PID/jarayon nomi bannerda yo'q (insident sahifasida bor).
* KPI: tajriba MTTD, MTTR, aniqlash ulushi (nozik nosozliklar izohi bilan) va kutilayotgan tasdiq — "24 soat" va
  "Avtomatik hal" emas.
* Sparkline 15 daqiqalik (API bergani), 1 soatlik emas; server kartasida uptime o'rniga "signal N oldin".
* Insident raqami `#1842` emas, UUID ning 8 belgisi.
* Server sahifasida tab'lar, 7 kunlik oraliq, "Texnik xizmat" va "Avtomatikani to'xtatish" tugmalari yo'q.
* "Sabab gipotezalari" kartasi o'rniga savolni oldindan yozib beradigan havola (o'zi yubormaydi).
* Versiya `package.json` dan; "lokal" yozuvi yo'q.
* `--dim #5B6576` matn uchun WCAG AA dan o'tmaydi; uchinchi darajali matn `--dim-ink #818b9d` bilan yozilgan.

**V2 dan yo'qolganlar.** Umumiy holatdagi ossillograf (kanal/oraliq tanlash), disk ko'rsatkichi, so'nggi amallar daftari va
yopishqoq eslatmalar — ma'lumot server sahifasi, server kartalari va "Amallar" sahifasida. Telefonda "To'liq insidentni
ochish" yig'ish tugmasi yo'q: tasdiq paneli birinchi, qolgani bitta ustunda.

**Tekshiruv (o'lchangan, 2026-12-08).** Vitest 62/62; haqiqiy stekda `make frontend-e2e` (web-01 da haqiqiy mem va cpu
nosozligi, Telegram o'chiq): desktop 6/6, telefon 2/2, axe WCAG 2.1 A/AA topilmasiz. Birinchi yugurish yiqildi: logo
havolasining `aria-label`i ko'rinadigan matnga mos emas edi (`label-content-name-mismatch`). JS jami gzip 130 067 B
(byudjet 307 200 B; §9 dagi V2 — 133 791 B).

**Skrinshotlar** (`docs/thesis/10-dashboard/`, o'tgan yugurishdan): 01 login, 02 umumiy holat, 02b kill switch oynasi,
03/03b/04 insident (kutilmoqda / belgi qo'yilgan / tasdiqlangan), 05/05b server, 06 insidentlar, 07/08 amallar,
09 playbooklar, 10 himoyalar, 11 eksperimentlar, 12 Sardor o'chiq, 13 planshet 1024; 21–31 telefon 390 (login, umumiy,
serverlar, ro'yxatlar, menyu, Sardor o'chiq, tasdiq, server). Suratlardan keyin bitta kosmetik tuzatish kiritilgan:
telefonda sarlavha ostidagi chiplarning 10 px chekinishi olib tashlandi, shuning uchun suratlarda u hali ko'rinadi.

**Cheklovlar.** 29-suratda cpu tasdig'i xotira nomli insidentda turibdi (bitta serverda bitta ochiq insident, §8);
"Ko'rsatkichlar" kartasi ham xotirani ko'rsatadi. Admin kill switch'ni haqiqatda almashtirish e2e da yo'q (oyna ochilib
bekor qilinadi), mantig'i Vitest'da.

**Mustaqil ko'rib chiqish (reviewer subagent) va tuzatishlar.** Yuqori darajali topilma yo'q. Tuzatildi: (1) tugagan suhbat
keyingi tayyor savolni (`?q=`) bosib ketardi; (2) umumiy holat kartasi yangi savol ostida eski javobni ko'rsatishi mumkin
edi; (3) V2 dagi "tasdiq kutilmoqda" qo'ng'irog'i yo'qolgan edi — endi har sahifa sarlavhasida pill; (4) grafik o'qidagi
sonlar birliksiz edi; (5) kill switch oynasi yopilgach fokus yo'qolardi; (6) javobning o'zi "qadam" deb sanalardi,
muvaffaqiyatsiz qadamlar yashil belgi olardi; (7) eski taklif begona insidentga havola berardi; (8) holat so'rovining
2 s chegarasi ishlamasdi; (9) eval "bir marta" jurnalini commit qilmasdan o'chirib chetlab o'tish mumkin edi (scorer
o'zgarmadi); (10–12) mayda holatlar: `done` dan keyingi savol yo'qolishi, uzilishda savol ikki marta chiqishi, ekran
o'quvchiga javob e'lon qilinmasligi, telefon menyusida Esc; (13) "0/3 xato" API da yo'q son edi (V2 dan qolgan).
