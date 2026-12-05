# ADR 0010 — Autentifikatsiya va dashboard API (Stage 10a)

Holat: qabul qilingan (Stage 10a: auth + API). Frontend (10b) — foydalanuvchi ko'rigidan keyin.
Bog'liq: ADR 0004 (insident), 0006 (responder, tasdiqlash), 0008 (adaptiv holat), 0009 (prognoz).
Vizual spetsifikatsiya: V1 — `docs/design/{Main,Incident,Mobile}.dc.html` (10b, tarix uchun saqlanadi); **V2 "operator stoli"** —
`docs/design/v2/Desk{Overview,Rack,Incident,Board,Lab,Pager}.dc.html` (10c, foydalanuvchi tasdiqlagan; amaldagi spetsifikatsiya, §10.2).

## 1. Muammo
Hozircha tizimni faqat CLI va Telegram orqali boshqarish mumkin. Dashboard (10b) uchun kerak:
(1) foydalanuvchilar va rollar, (2) o'qish API'si — dizayndagi ekranlar aynan shu ma'lumotni
ko'rsatadi, (3) L3 amalni **Telegram bilan bir xil yo'ldan** tasdiqlash, (4) jonli yangilanish.
Asosiy xavf: veb-tasdiq yangi "orqa eshik" bo'lib, Telegramdagi tekshiruvlarni aylanib o'tishi.

## 2. Autentifikatsiya modeli
**Server tomonli opaque sessiya** (JWT emas).

| | Sessiya (tanlandi) | Qisqa muddatli JWT |
|---|---|---|
| Rol o'zgarishi / foydalanuvchini o'chirish | darrov kuchga kiradi (har so'rovda DB) | token tugaguncha amal qiladi |
| Logout | haqiqiy (qator o'chadi) | faqat brauzerda |
| Kalit boshqaruvi | yo'q | imzo kaliti, rotatsiya |
| Narx | har so'rovga 1 indekslangan SELECT | yo'q |

Bir foydalanuvchi, bitta server, bir necha so'rov/soniya: DB so'rovi arzon, darrov bekor qilish esa
xavfsizlik uchun muhimroq. Tanlov shu sabab.

* Parol: **argon2id** (`argon2-cffi`, kutubxona standart parametrlari), qayta hash kerak bo'lsa kirishda yangilanadi.
  Mavjud bo'lmagan foydalanuvchi uchun ham soxta hash tekshiriladi (vaqt orqali foydalanuvchi nomini bilib bo'lmasin).
  Parol minimal uzunligi 12.
* Cookie `aegis_session`: tasodifiy 256-bit token; DB'da faqat SHA-256 hash (agent tokenlari kabi).
  `HttpOnly`, `SameSite=Strict`, `Path=/`, `Secure` — `SESSION_COOKIE_SECURE` (localhost HTTP'da `false`,
  TLS ortida `true`). Muddat: 12 soat (mutlaq) — `SESSION_TTL_SECONDS`.
* Rollar: `viewer < operator < admin`. Har so'rovda sessiya + `users.is_active` + joriy rol DB'dan o'qiladi.
* `users disable` foydalanuvchining barcha sessiyalarini o'chiradi; rol o'zgarishi sessiyani tugatmaydi, lekin keyingi
  so'rovdayoq kuchga kiradi (rol har so'rovda DB'dan o'qiladi).
* Birinchi admin faqat **CLI** orqali yaratiladi (`users add`); ro'yxatdan o'tish endpointi yo'q.

## 3. CSRF
Cookie avtomatik yuboriladi, shuning uchun holatni o'zgartiruvchi so'rovlarga (POST/PUT/PATCH/DELETE) uch qavat:
1. `SameSite=Strict`;
2. har sessiyaga bog'langan **CSRF token** (login javobida va `GET /auth/me` da beriladi), so'rovda
   `X-CSRF-Token` sarlavhasi, `hmac.compare_digest` bilan tekshiriladi — yo'q/xato bo'lsa 403;
3. `Origin` sarlavhasi bor bo'lsa, u `Host` bilan mos kelishi shart (yoki `ALLOWED_ORIGINS` da).
`POST /auth/login` ham `Origin` tekshiruvidan o'tadi (login-CSRF). Agent endpointlari (`/ingest`,
`/agent/...`) alohida Bearer-token bilan ishlaydi va cookie ishlatmaydi — o'zgarmagan.

## 4. Login rate limit
`audit_logs` dan hisoblanadi (yangi jadval yo'q, jarayon qayta ishga tushsa ham saqlanadi):
oxirgi 300 s ichida `auth.login_failed` — **foydalanuvchi nomi bo'yicha ≥ 5** yoki **IP bo'yicha ≥ 20** bo'lsa,
login 429 + `Retry-After` (to'g'ri parol ham o'tmaydi — taxmin qilishni to'xtatish uchun). Bloklangan urinish
ham `auth.login_blocked` sifatida yoziladi. Cheklov: haqiqiy foydalanuvchini 5 daqiqaga bloklash mumkin
(DoS); bitta-foydalanuvchili tizimda bu qabul qilinadi, admin CLI orqali kira oladi.
IP — faqat `request.client.host` (ishonchsiz `X-Forwarded-For` o'qilmaydi).

## 5. Audit
Har login (muvaffaqiyatli/muvaffaqiyatsiz/bloklangan), logout va **har holat o'zgarishi** `audit_logs` ga
(`actor_type='user'`, `actor_id=<username>`, `source_ip`). Holat o'zgarishi: `action.approved|rejected`
(mavjud `decide()` yozadi), `api.action_decision`, `incident.watch_only`, `autoremediation.set`.
Jadval allaqachon append-only (trigger).

## 6. API shakli (`/api/v1`)
O'qish — `viewer+`:
`GET /overview`, `/servers`, `/servers/{hostname}`, `/servers/{hostname}/series?metric&label&range`,
`/incidents`, `/incidents/{id}` (xronologiya bilan), `/actions`, `/actions/{id}`, `/playbooks`,
`/experiments`, `/protections`.
Yozish: `POST /actions/{id}/approve|reject|watch` (`operator+`), `PUT /autoremediation` (**faqat admin**).
Auth: `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`. Jonli: `GET /stream` (SSE, `viewer+`).

Dizayn ↔ API:
* "3 serverdan 2 tasi sog'lom", KPI'lar → `/overview` (KPI'lar `experiments/results/*` dagi
  commit qilingan xulosalardan; real o'lchov, jonli emas — maydon `source` run id'ni ko'rsatadi).
* Server kartalari + sparkline → `/servers` (oxirgi 15 daqiqa, 4 metrika).
* "Kutilgan oraliq" grafigi → `/servers/{h}/series` (`points`, `band`, `anomaly_ts`).
* Disk prognozi → `/servers/{h}/series?metric=disk.used_percent` ichidagi `forecast` (Theil–Sen ETA).
* Faol hodisa, xronologiya, tavsiya etilgan amal, "himoya mexanizmlari" → `/incidents/{id}`, `/protections`.
* "Tasdiqlash / Rad etish / Faqat kuzatish" → `POST /actions/{id}/approve|reject|watch`.
* "Avtomatik tuzatish" tumbleri → `PUT /autoremediation` (admin).

**Kutilgan oraliq haqida halollik.** `detector_state` faqat *hozirgi* baseline'ni saqlaydi, tarixiy emas.
Shuning uchun oraliq = hozirgi baseline'ning (mavsumiy bucket o'rtachasi, aks holda global o'rtacha) tanlangan oynaga
proyeksiyasi: `expected ± k·σ`, `k` — `adaptive.yml` dagi detektorniki. Baseline anomaliya paytida muzlaydi
(anti-poisoning), shuning uchun anomaliya oynasida oraliq to'g'ri; lekin kunlar oldingi nuqta uchun "o'sha paytdagi"
oraliq emas. Javobda `band.kind = "current_baseline"` deb yoziladi, frontend buni ko'rsatishi mumkin.

## 7. Yozish yo'li: Telegram bilan bir xil
`POST /actions/{id}/approve|reject` to'g'ridan-to'g'ri `responder.approvals.decide()` ni chaqiradi — Telegram ham,
CLI ham shuni chaqiradi. Demak bir xil: atomik `UPDATE ... WHERE status='pending_approval' AND approval_expires_at > now`
(ikki marta bosish/poyga), `blocked_reason()` (kill switch, maintenance, circuit breaker), `guard_steps()`
(`process.kill_top` nishoni muzlatiladi), audit yozuvi. Faqat avtorizatsiya farq qiladi: Telegramda chat/HMAC, API'da
sessiya + rol `operator+`. HMAC kerak emas — u Telegram tugmasini soxtalashtirishdan himoya qiladi; API'da buning
o'rnini autentifikatsiyalangan sessiya + CSRF token bajaradi. Yangi tekshiruvni chetlab o'tadigan kod yo'li yo'q.

**"Faqat kuzatish"** = amalni rad etish (`decide(approve=False)`, sabab `watch_only`) + shu serverning ochiq
hodisasiga `watch_until = now + 30 daqiqa`. Responder `watch_until` ichida shu server uchun yangi amal yaratmaydi
(`skipped`, sabab `watch_only`) va kutayotganini bajarmaydi. Dizayn shu 30 daqiqani va'da qiladi
("30 daqiqa avtomatik amal qilinmaydi"). Alert/insident oqimi davom etadi (faqat avto-amal to'xtaydi).

**Kill switch.** Hozir u faqat `AUTOREMEDIATION_ENABLED` env. API uni runtime'da o'zgartira olishi uchun yangi
`runtime_settings` jadvali (`autoremediation_enabled`, kim/qachon). Samarali holat = `env AND db`: env `false` bo'lsa
API uni yoqa olmaydi (operator ruxsati hamma narsadan ustun), `true` bo'lsa admin API'dan o'chirib/yoqa oladi.
**Fail-safe qoida:** veb kill switch'ni istalgan paytda *o'chira* oladi, lekin env `false` bo'lganda *yoqishni rad
etadi* (HTTP 409, aniq xabar; urinish `autoremediation.set_refused` sifatida audit'ga yoziladi, DB qiymati o'zgarmaydi).
Responder uni har tickda va har tasdiqlashda DB'dan o'qiydi (qayta ishga tushirish kerak emas).

## 8. Jonli yangilanish: SSE
`GET /stream` (`text/event-stream`). Ishlab chiqaruvchilar (analyzer, responder) boshqa jarayonlar, shuning uchun
backend DB'ni 2 s da bir so'raydi: alerts/incidents/actions ning o'zgargan qatorlari (`updated_at` kursori).
`updated_at` ni **DB triggeri** (migratsiya `0009`) har UPDATE'da suradi — qaysi jarayon va qanday raw-SQL yozganidan
qat'i nazar (analyzer o'z qiymatini bersa, u saqlanadi). Trigger kerak edi: responder'ning `dry_run→approval`,
`steps→post_check`, `plan/steps/output` UPDATE'lari na status, na vaqt belgisini o'zgartiradi, `alerts`/`actions` da esa
`updated_at` ustuni yo'q edi. Hodisalar `alert`, `incident`, `action` (`data` = qisqa JSON: id, status, hostname...). `Last-Event-ID`
bilan qayta ulanish; 15 s da bir `: ping`. WebSocket emas: oqim bir tomonlama, brauzer `EventSource` o'zi qayta
ulaydi, proksi/CSRF bilan muammo yo'q. Alternativa — LISTEN/NOTIFY: ishlab chiqaruvchilarga trigger va yangi ulanish
kerak; 15 s ingest davrida 2 s polling yetarli (kechikish ≤ 2 s), murakkabligi kam. Cheklov: bir ulanish — bitta DB
so'rov/2 s; bir necha ochiq tab uchun ham arzon.

## 9. Tarmoq
API yangi port ochmaydi: `backend` servisi allaqachon `127.0.0.1:${BACKEND_PORT:-8000}` ga publish qilingan.
Dashboard ham shu originda (10b) xizmat qilinadi → CORS yo'q, cookie `SameSite=Strict` ishlaydi. Tashqaridan kirish
(SSH tunnel yoki TLS-proksi) — joylashtirish masalasi, ushbu bosqich doirasida emas; proksi ortida
`SESSION_COOKIE_SECURE=true` qo'yiladi. Testbed agentlari backend'ga docker tarmog'i orqali ulanadi — o'zgarmagan.

## 10. Frontend stek (10b — amalga oshirildi, quyida 10.1)
React 19 + Vite + TypeScript; chart'lar — qo'lda SVG (dizayn allaqachon SVG: polyline/polygon) yoki yengil
kutubxona; holat — TanStack Query + SSE invalidatsiyasi. **Docker multi-stage**: `node:*-alpine` bosqichida
`npm ci && vite build`, natija (`dist/`) backend imijiga `/app/static` ga ko'chiriladi va FastAPI uni `/`
da `StaticFiles` bilan beradi (bitta origin, yangi konteyner/port yo'q; Node faqat build bosqichida, runtime'da yo'q).
**Shriftlar o'z serverimizda** (`@fontsource/inter`, `jetbrains-mono`, `space-grotesk` → woff2 `dist` ichida);
dizayn fayllaridagi Google Fonts `<link>` **olib tashlanadi**: dashboard internetsiz ishlashi shart
(CDN, tashqi skript, analytics — yo'q). Tekshiruv: build'dan keyin `dist/` da `https://` havolalar yo'qligini grep
bilan tasdiqlash. Til: Uzbek (Lotin), dizayndagi matnlar bilan bir xil. Eslatma: dizayn fayllari
`./support.js` (dizayn vositasining ish vaqti) ga bog'liq — u repoda yo'q va frontendga **kirmaydi**; ular faqat
vizual spetsifikatsiya.


### 10.1. 10b: amalga oshirilgan va taklifdan farqlar
* Stek taklifdagidek: React 19, Vite, TypeScript (strict), TanStack Query + SSE invalidatsiyasi, React Router, qo'lda SVG
  grafiklar (kutubxona yo'q), `@fontsource` (Inter, JetBrains Mono, Space Grotesk; faqat kerakli og'irlik/subset).
* **Build konteksti = repo ildizi** (`deploy/docker-compose.yml`: `context: .., dockerfile: backend/Dockerfile`), chunki imij
  `frontend/` ni ham quradi; ruxsat ro'yxati `backend/Dockerfile.dockerignore` da (testbed build'iga ta'sir qilmaydi).
* **CSP taklifdan qat'iyroq**: `style-src 'self'` (`'unsafe-inline'` yo'q) — React `style` ni CSSOM orqali qo'yadi; e2e har
  sahifada konsolda CSP xatosi yo'qligini tekshiradi.
* **Barcha matnlar bitta modulda** (`frontend/src/strings.ts`), keyingi i18n uchun tayyor.
* **"Nima bo'lyapti?"** — deterministik shablon (`src/lib/explain.ts`), "Avtomatik xulosa · sun'iy intellekt emas" deb
  belgilangan (LLM — Stage 11). Kutilgan qiymat/σ faqat hodisa ochiq paytda (joriy baza); hal bo'lgan hodisa faqat alert
  paytidagi faktlar (kuzatilgan qiymat, detektor chegarasi, davomiylik) bilan tasvirlanadi — bugungi bazani eski qiymatga
  solishtirish noto'g'ri bo'lardi.
* Dizayndagi "4 ta amal turi" o'rniga `backend_command_types` uzunligi; "Kutilgan uzilish 4–6 s" va "Xato signal/soat"
  KPI API'da yo'q — ko'rsatilmaydi (soxta raqam yo'q). Dizayndagi "Audit jurnali" menyusi uchun endpoint yo'q — qo'shilmadi.
* E2E faqat haqiqiy stekka qarshi (`scripts/e2e-frontend.sh`): haqiqiy nosozlik → haqiqiy L3 tasdiq so'rovi. Telegram e2e
  vaqtida o'chiriladi (`deploy/docker-compose.e2e.yml`), oxirida tiklanadi. Tasdiqlagan test foydalanuvchisi **o'chirilmaydi,
  balki `disable` qilinadi**: `actions.approved_by` FK kim tasdiqlaganini saqlaydi (audit izini buzmaslik uchun).

### 10.2. 10c: V2 "operator stoli" (skeuomorf) qayta bezash
**Qaror.** Foydalanuvchi V2 dizaynni tasdiqladi (`docs/design/v2/`): zig'ir fon, tikilgan charm yon panel, cho'tkalangan po'lat
panellar (vintlar bilan), latun tugmalar, qog'oz kartalar, yopishqoq eslatmalar, Dymo yorliqlar, rezina muhrlar, LCD (VT323),
CRT ossillograf, "greenbar" printout, probka taxta, chiziqli daftar, katakli daftar. V1 fayllari tarix uchun qoldi.
**Nima o'zgarmaydi:** API, ruxsatlar, yozish yo'li (`decide()`), CSP (`'unsafe-inline'` yo'q), offline ishlash, matnlar `strings.ts` da.
* **Materiallar faqat CSS gradient** (rasm fayli yo'q); shriftlar `@fontsource` (offline): Playfair Display, Inter, Caveat, Courier Prime,
  VT323 — latin + latin-ext (o'zbekcha ʻ/ʼ), Inter greek-400 faqat σ uchun. JetBrains Mono va Space Grotesk olib tashlandi.
* **Bitta siferblatda uchala detektor** (server sahifasi): strelka — oxirgi qiymat; yashil yoy — adaptiv kutilgan oraliq (joriy baza);
  uchburchak — kutilgan qiymat; sariq/qizil yoy — statik qoida chegaralari. Statik chegaralar UI'da qattiq yozilmaydi:
  `/servers/{h}/series` endi `thresholds[]` ni qaytaradi (backend `RULES_FILE` ni o'qiydi — analyzer bilan bir xil fayl).
* **Yopishqoq eslatmalar faqat haqiqiy holatdan** (`src/lib/notes.ts`, sof funksiya, testlangan): kutilayotgan tasdiq (qolgan vaqt
  `approval_expires_at` dan), qualifying disk prognozi, eng katta |σ| ochiq anomaliya, bugungi avto-amallar xulosasi; hech biri bo'lmasa —
  bitta tinch eslatma. Ixtiro qilingan raqam yo'q.
* **Xavfli tugmalar qopqoq ostida:** L3 "Tasdiqlash" (`GuardedButton`) va kill switch richagi — avval qopqoq ochiladi (klaviatura:
  Tab → Enter → Tab → Enter; qopqoq yopiq paytda tugma `disabled`). Kill switch faqat admin'ga; env majburan o'chirgan bo'lsa —
  qulf plitasi va sababi.
* **Sayqal:** σ ±10 dan katta bo'lsa ">10σ"; hodisa sarlavhasi qisqa ("CPU odatdagidan yuqori"), raqamlar pastki satrda;
  takrorlangan "cooldown/limit" o'tkazishlari xronologiyada bitta qatorga yig'iladi (×N, vaqt oralig'i); desktopda Telegram matni
  ko'rsatilmaydi; disk prognozida "O'SISH YO'Q" holati; server rollari odamcha ("Veb-server", "Ma'lumotlar bazasi", "Fayl serveri").
* **API'da yo'q, shuning uchun qo'shilmadi** (soxta raqam yo'q): qidiruv / Ctrl K, alohida "Audit jurnali" sahifasi, yon paneldagi
  "AVTOTUZATISH 25/25" kartasi, KPI sparkline'lari, jarayonlar jadvalidagi "15 daq" o'zgarish ustuni, detektorlar holati paneli,
  tajriba daftaridagi McNemar/holdout xulosa eslatmalari (natijalar `summary.md` dan o'qiladi), server sahifasidagi diagnostika.
  Qo'ng'iroq belgisi o'rniga — kutilayotgan tasdiqlar soni bilan latun tugma (birinchisiga havola).

## 11. Rad etilgan / keyinga qoldirilgan
* OAuth/SSO, 2FA, parol tiklash — bitta-foydalanuvchili diplom tizimi uchun ortiqcha (Suggestions).
* Cookie'siz `Authorization: Bearer` brauzer uchun — XSS'da token o'g'irlanadi; httpOnly cookie xavfsizroq.
* Foydalanuvchi boshqaruvini API orqali — faqat CLI (admin serverga kirishi kerak).
* Frontend kodi — 10b.

## 12. Xavflar
Sessiya cookie'si o'g'irlansa (mashinaga kirish) — operator huquqlari bilan tasdiqlash mumkin; yengillashtirish:
12 soatlik mutlaq muddat, `HttpOnly`, audit. L3 amalning o'zi baribir dry-run → tasdiq → post-check zanjiridan o'tadi
va `process.kill_top` nishoni dry-run'da muzlatilgan. Rate limit audit jadvalini o'qiydi: juda ko'p muvaffaqiyatsiz
urinish jadvalni kattalashtiradi (qator ~200 bayt; indeks `(action, ts)` qo'shildi).

## 13. Ko'rib chiqish (reviewer) natijalari va ataylab qabul qilingan cheklovlar
Tuzatildi (testlar bilan): login throttle parallel so'rovlarda aylanib o'tilardi — endi foydalanuvchi nomi bo'yicha
`pg_advisory_xact_lock` (30 parallel urinishdan faqat 5 tasi baholanadi); argon2 `asyncio.to_thread` da (event loop, SSE
to'xtamaydi); ochiq SSE oqimi har pollda sessiyani qayta tekshiradi (`users disable`/logout/muddat oqimni tugatadi);
noto'g'ri `Last-Event-ID` 500 emas; kechikib commit bo'lgan qator uchun qayta o'qish oynasi 2 s → 10 s va `seen` butunlay
tozalanmaydi, yoshi bo'yicha chiqariladi; muddati o'tgan sessiyalar loginda o'chiriladi; "watch only" faqat amalning o'z
insidentiga (bir serverda bitta ochiq insident bor — `uq_incidents_one_open_per_server`) qo'llanadi va har o'zgargan qator audit'ga yoziladi.
Qabul qilingan / hujjatlangan:
* **Proksi ortida IP.** `X-Forwarded-For` ishonchsiz bo'lgani uchun o'qilmaydi; TLS-proksi ortida hamma foydalanuvchi proksi IP'si
  bilan ko'rinadi — IP limiti (20/5 daq) hammani birga bloklashi mumkin va `source_ip` foydasiz. Proksi bilan joylashtirishda
  `TRUSTED_PROXIES` kerak bo'ladi (Stage 12, HTTPS bilan birga); hozir localhost/SSH-tunnel uchun mo'ljallangan. Foydalanuvchi bo'yicha
  blok bilan hujumchi ma'lum nomni doimiy qulflab turishi mumkin (mavjudlik evaziga xavfsizlik).
* **Kill switch env'i.** API "yoqishni rad etish" qarorini *backend konteyneri* env'idan oladi (`AUTOREMEDIATION_ENABLED`
  compose'da ikkala servisga ham beriladi). Env'ni o'zgartirganda `backend` va `responder` ni birga qayta ishga tushiring; faqat
  responder qayta ishga tushsa ham xavfsiz qoladi (responder o'z env'ini baribir `AND` qiladi), lekin `/protections` noto'g'ri `true` ko'rsatadi.
* **SSE kafolati.** Trigger har UPDATE'da `updated_at` ni suradi, lekin analyzer o'z sikl vaqtini qo'yadi; 10 s dan uzoq davom
  etgan tranzaksiya commit'i oqimda ko'rinmasligi mumkin (mijoz qayta ulanganda ro'yxatni baribir qayta o'qiydi). "Har bir yozuvchini ko'radi"
  — 10 s oyna ichida.
* **Watch only** kuchga kirganda shu serverning *allaqachon tasdiqlangan, ishlayotgan* amali keyingi qadamdan oldin to'xtaydi
  (`blocked_reason` fail-closed) — bu ataylab: "30 daqiqa avtomatik amal qilinmaydi".
* **Viewer** amalning `steps`, `output`, `error` maydonlarini ko'radi (jarayon nomlari, diagnostika). Ataylab: dashboard shu
  ma'lumot uchun; sezgir deb hisoblansa, `viewer` dan yashirish 10b dan oldin alohida qaror.
