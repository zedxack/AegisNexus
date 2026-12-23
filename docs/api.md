# Dashboard API (`/api/v1`, Stage 10a)

Qaror va asoslar: `docs/decisions/0010-auth-and-dashboard-api.md`. Vizual spetsifikatsiya: `docs/design/`.
Brauzer va agentlar uchun kirish — **HTTPS proksi** (`https://localhost:8443`, Caddy; sertifikat: `make certs`; docs/security.md). Backend'ning
o'zi `127.0.0.1:${BACKEND_PORT:-8000}` da qoladi (CLI, healthcheck, tashxis) va hech qachon tashqariga ochilmaydi. Cookie `Secure`
(`SESSION_COOKIE_SECURE=true` — compose standarti). Audit yozuvlaridagi IP — TCP peer; `X-Forwarded-For` o'qilmaydi
(`127.0.0.1:8000` har bir lokal foydalanuvchiga ochiq, ishonilsa soxtalashtiriladi). Docker port-publish tufayli bu mashinada mijoz
bridge shlyuzi (`172.18.0.1`) bo'lib ko'rinadi — o'lchangan, 12a dan oldingi xatti-harakat bilan bir xil.

## Foydalanuvchilar (CLI)
```
docker compose ... run --rm cli users add --username ali --role admin   # parol so'raladi (2 marta, yashirin)
echo "$PAROL" | docker compose ... run --rm -T cli users add --username ali --role viewer --password-stdin
python -m app.cli users list | set-role --username U --role R | disable --username U
```
Parol ≥ 12 belgi, argon2id. `disable` foydalanuvchining barcha sessiyalarini tugatadi; rol o'zgarishi keyingi so'rovdayoq kuchga kiradi.
Birinchi admin faqat CLI orqali yaratiladi (ro'yxatdan o'tish endpointi yo'q).

## Auth
| So'rov | Rol | Izoh |
|---|---|---|
| `POST /auth/login` `{username,password}` | — | `Set-Cookie: aegis_session` (HttpOnly, SameSite=Strict); javob `{username, role, csrf_token}`. 401 — noto'g'ri; **429 + `Retry-After`** — 5 ta xato/5 daq (foydalanuvchi) yoki 20 ta (IP) |
| `POST /auth/logout` | har kim | sessiyani o'chiradi (CSRF kerak) |
| `GET /auth/me` | viewer+ | `{username, role, csrf_token}` |

Holatni o'zgartiruvchi har so'rovda: cookie **va** `X-CSRF-Token: <csrf_token>` sarlavhasi; `Origin` bo'lsa `Host` bilan mos bo'lishi shart.

## O'qish (viewer+)
| So'rov | Nima qaytaradi |
|---|---|
| `GET /overview` | `fleet` (healthy/warning/critical/offline/…), `active_incidents`, `pending_approvals`, `autoremediation`, `last_data_age_s`, `kpis` (qotirilgan Stage 7 statik baseline: `baseline-detection-01a22a70`, `baseline-full-01a22d68`; "eng oxirgi" emas — keyingi qayta yugurishlar, masalan `*-wsl2`, KPI'ga tushmaydi; `source` = run nomi) |
| `GET /servers` | har server: `health`, `note` (eng og'ir firing alert), `metrics.{cpu,mem,disk,net}` = `{value, spark[≤30]}` (oxirgi 15 daq) |
| `GET /servers/{hostname}` | server, oxirgi qiymatlar, firing alertlar, ochiq insident, circuit breaker |
| `GET /servers/{hostname}/series?metric=&label=&range=15m\|1h\|6h\|24h` | `points[{ts,value,band{expected,sigma,lo,hi}}]` (oraliq = hozirgi baseline, `band.kind="current_baseline"`), `alerts`, `forecast` (faqat `disk.used_percent`: Theil–Sen `eta_seconds`/`eta_at`, `qualifies=false` — tekis/sekin/past/monoton emas), `thresholds[{rule_key,op,threshold,severity}]` (shu seriyani kuzatadigan statik qoidalar, `RULES_FILE` dan, fayl versiyasi (mtime) bo'yicha keshlanadi; fayl yo'q/yaroqsiz bo'lsa `[]` va bitta ogohlantirish logi. Analyzer faylni ishga tushganda o'qiydi: `static.yml` tahrirlangandan keyin analyzer qayta ishga tushirilmaguncha siferblat yangi, lekin hali qo'llanmayotgan chegarani ko'rsatadi) |
| `GET /incidents?status=&hostname=&limit=` · `GET /incidents/{id}` | ro'yxat; detalda `alerts`, `actions`, `timeline` (audit_logs: insident+alert+amal), `signal` (kuzatilgan / kutilgan / σ chetlanish), `protections` |
| `GET /actions?status=&hostname=&limit=` · `GET /actions/{id}` | amallar; detalda `plan` (dry-run natijasi, JSON), `post_check`, `output(_json)`, `approval_text` |
| `GET /playbooks` | registr + oxirgi 24 s ishga tushirishlar |
| `GET /protections` | kill switch (`env_enabled`, `db_enabled`, `effective`), har server: breaker, cooldown qoldig'i; `backend_command_types` |
| `GET /experiments` · `GET /experiments/{name}` | `experiments/results/*` xulosalari / `summary.md` matni |
| `GET /stream` | SSE: `alert` / `incident` / `action` hodisalari `{id,status,hostname,extra,phase}` (`phase` — faqat action: `dry_run→approval` o'tishi ham keladi); `Last-Event-ID`; 15 s da `: ping` |

## Yozish
| So'rov | Rol | Izoh |
|---|---|---|
| `POST /actions/{id}/approve` · `/reject` | operator+ | Telegram/CLI bilan **bir xil** `decide()`; 409 — allaqachon hal qilingan / muddati o'tgan / kill switch / maintenance |
| `POST /actions/{id}/watch` | operator+ | rad etish + shu serverning ochiq insidentiga `watch_until = +30 daq` (responder shu vaqt yangi avto-amal yaratmaydi: `skipped: watch_only`) |
| `PUT /autoremediation` `{enabled}` | **admin** | runtime kill switch (DB). Samarali = `env AND db`. O'chirish har doim mumkin; env `false` bo'lsa yoqish **409** (`autoremediation.set_refused` audit'ga yoziladi, hech narsa o'zgarmaydi) |

Har kirish, chiqish va har yozish `audit_logs` ga (`actor_type='user'`, IP bilan): `auth.login_ok|login_failed|login_blocked|logout`,
`action.approved|rejected` (umumiy), `api.action_decision`, `incident.watch_only`, `autoremediation.set|set_refused`, `user.created|role_changed|disabled` (CLI).

## Sozlamalar (env)
`SESSION_TTL_SECONDS` (43200), `SESSION_COOKIE_SECURE` (false), `LOGIN_MAX_FAILURES_PER_USER` (5), `LOGIN_MAX_FAILURES_PER_IP` (20),
`LOGIN_WINDOW_SECONDS` (300), `MIN_PASSWORD_LENGTH` (12), `ALLOWED_ORIGINS` (bo'sh), `SSE_POLL_SECONDS` (2), `WATCH_ONLY_SECONDS` (1800).

## Dashboard (Stage 10b)
Backend imiji ichida (`backend/Dockerfile`, multi-stage: `node:24-alpine` da `npm ci && vite build`, natija `/app/static`).
FastAPI uni `/` da beradi (`app/web.py`): mijoz yo'llari (`/incidents/...`) uchun `index.html` (`Cache-Control: no-cache`),
`/assets/*` (xesh nomli, `immutable`), yo'q fayl va noma'lum `/api/...` — 404 (SPA emas). Har javobda qat'iy CSP
(`default-src 'self'`, `'unsafe-inline'` yo'q, `frame-ancestors 'none'`), `nosniff`, `no-referrer`. Shriftlar `@fontsource`
(woff2 `dist` ichida) — internetsiz ishlaydi. Build bo'lmasa (dev/test) faqat `/api/v1` ishlaydi.

Frontend faqat shu API'dan foydalanadi: sessiya cookie (sahifa uni ko'rmaydi), CSRF token xotirada (`/auth/me` yoki login
javobidan), har POST/PUT da `X-CSRF-Token`. Jonli yangilanish: `EventSource('/api/v1/stream')` → TanStack Query
invalidatsiyasi (ma'lumot har doim oddiy o'qish API'sidan qayta olinadi); metrikalar 15 s da so'raladi. Tasdiq/rad/kuzatish
tugmalari faqat `operator+` ga ko'rsatiladi, kill switch faqat `admin` ga (env `false` bo'lsa — qulflangan, sababi yoziladi);
server baribir 403/409 bilan tekshiradi. Dev: `make frontend-dev` (Vite `/api` ni `127.0.0.1:8000` ga proksi qiladi, bitta origin).

## Yordamchi (Stage 11a-2, ADR 0011): `/api/v1/assistant`
Standart holatda **o'chiq**: `ASSISTANT_ENABLED=false` (faqat env; veb uni yoqa olmaydi) → barcha endpoint'lar **404**.
`experiment_runs` da `running` yozuv bo'lsa → **503** (runner model konteynerlarini to'xtatadi). Yordamchi nomi
`ASSISTANT_NAME` dan (standart "Jarvis"). Model konteynerlari: `make assistant-up` / `make assistant-down`.

| Metod va yo'l | Rol | Tavsif |
|---|---|---|
| `POST /assistant/ask` `{question, session_id?}` | viewer+ (CSRF) | SSE oqimi (quyida). Yangi sessiya yoki o'zingizniki. |
| `GET /assistant/sessions` | viewer+ | O'z sessiyalaringiz (admin ham faqat o'zinikini ko'radi), yangisi birinchi, 30 tagacha: `title` = birinchi savol, `questions` soni. |
| `GET /assistant/sessions/{id}` | egasi yoki admin | Xabarlar (qadamlar va data blok matni `text`, iqtiboslar, belgilar, o'lchovlar, o'z bahoingiz `feedback`) va takliflar. |
| `DELETE /assistant/sessions/{id}` | faqat egasi (CSRF) | `204`. Suhbatning xabarlari, takliflari va baholari o'chadi (`ON DELETE CASCADE`); boshqa birovniki (admin ham) `404`; egasining savoli yugurib turgan bo'lsa `409`. Yordamchi o'chiq bo'lsa ham ishlaydi. Audit: `assistant.session_deleted` + sessiya id, matnsiz. Bajarilgan amallar (`actions`) va Telegram bog'lanishi (akkaunt darajasida) qoladi. |
| `GET /assistant-status` | viewer+ | `{name, enabled, state: off\|ready\|paused\|not_ready, model_up, busy, voice}` (`voice` — ovoz xizmati yoqilgan va javob beryapti). `/assistant/*` dan tashqarida: yordamchi o'chiq bo'lsa ham javob beradi (dashboard nomni va holatni shundan oladi). |
| `POST /assistant/feedback` `{message_id, rating: up\|down, correction? ≤2000}` | viewer+ (CSRF) | Faqat o'z javobingizga; qayta yuborish yangilaydi. `down` + `correction` (3–800 belgi) bilim **qoralamasi** yaratadi (har bir (foydalanuvchi, javob) uchun bitta; qayta yuborish uni yangilaydi). Javobda `knowledge`: `created\|updated\|too_long\|limit\|skipped\|null`. |
| `POST /assistant/proposals/{id}/accept` | operator+ (CSRF) | Responder'ning o'sha yo'li: mos yonib turgan alert + `_skip_reason` + `_create_action`; L3 → `pending_approval`, tasdiq faqat `/actions/{id}/approve` (ya'ni `decide()`). Javob: `outcome` (`created` / `already_exists` / skip sababi), `action_id`, `action_status`, `risk_level` (amal bo'lsa — amalning o'z darajasi; `already_exists` da responder oldinroq yaratgan **mavjud** amal), `note` (`pending_approval` bo'lsa: tasdiq faqat `decide()` yo'li — Telegram, `/actions/{id}/approve` yoki CLI; taklifni qabul qilish tasdiq emas). |
| `POST /assistant/proposals/{id}/reject` | operator+ (CSRF) | |
| `GET /assistant/knowledge?state=` | viewer+ | Tasdiqlangan bilimlar (viewer faqat `approved`; operator+ hamma holat: `draft\|approved\|retired`). Qator: `id, title, body, source (feedback\|postmortem\|manual), status, created_by, created_at, approved_by/at, retired_by/at, indexed`. |
| `POST /assistant/knowledge` `{title ≤120, body 3–800, from_message_id?}` | operator+ (CSRF) | **Qoralama** yaratadi (`201`). `from_message_id` = o'z postmortem javobingiz (manba `postmortem`), aks holda `manual`. Ko'rib chiqilmagan 20 tadan ortiq qoralama → `429`. |
| `POST /assistant/knowledge/{id}/approve` · `/retire` | **faqat admin** (CSRF) | `draft→approved`; `draft\|approved→retired`; boshqa o'tish `409`. Tasdiqlashda embedding hisoblanadi: `indexed:false` bo'lsa (embedding xizmati o'chiq) `python -m app.assistant index` yakunlaydi. Tasdiqlangan matn tahrirlanmaydi. |
| `DELETE /assistant/knowledge/{id}` | muallif yoki admin (CSRF) | Faqat **qoralama** (`204`); boshqasi `404`. |
| `POST /assistant/transcribe` (tana: `audio/wav`, 16 kHz mono 16-bit, 0,3–30 s) | viewer+ (CSRF) | Nutqni matnga aylantiradi: `{text, audio_s, took_s}`. Bu hali savol emas: matn savol maydoniga tushadi, foydalanuvchi tekshirib o'zi yuboradi. Boshqa tur `415`, noto'g'ri yozuv `422`, xizmat band yoki to'xtagan `503`. |
| `POST /assistant/messages/{id}/speech` | faqat egasi (CSRF) | Saqlangan javobni o'qib beradi: `audio/pcm;rate=24000` (16-bit mono, sarlavhasiz), tayyor bo'lgan sari oqadi; ulanish uzilsa, model ham to'xtaydi. Brauzer matn yubormaydi; 1500 belgidan uzun javob gap chegarasida kesiladi va "Davomi ekranda." qo'shiladi. |
| `POST /assistant/listen?named=true\|false` (tana: yuqoridagidek WAV) | viewer+ (CSRF) | Suhbat rejimining bitta bo'lagi: `{event, text}`. `nothing` — gap yordamchiga aytilmagan (matn qaytarilmaydi, log va auditga ham tushmaydi), `called` — faqat ismi, `stop` — "to'xta", "rahmat", `question` — savol matni. `named=true` da ism shart, `false` (javobdan keyingi 8 s) da shart emas. Bir foydalanuvchiga daqiqasiga 60 bo'lak. |
| `POST /assistant/phrases/{key}/speech` | viewer+ (CSRF) | Suhbatning tayyor iborasi (`hello, listening, checking, unclear, failed, bye`), `audio/pcm;rate=24000`. |

**Ovoz (ADR 0012)**: standart holatda o'chiq (`ASSISTANT_VOICE_ENABLED=false` → to'rttala endpoint `404`, sahifada tugmalar yo'q).
Yoqish: `make voice-models` (bir marta, internet), `make voice-up`, `.env` da `ASSISTANT_VOICE_ENABLED=true`, `make up`. Har
yo'nalishda foydalanuvchiga 10 daqiqada 30 ta so'rov. Audio saqlanmaydi. Audit: `assistant.voice_heard`
(`audio_s, took_s, chars`) va `assistant.voice_spoken` (javob id, `chars`), matnsiz.

**SSE hodisalari** (`text/event-stream`): `status` (`{state: queued|started, label}`), `step` (`{n, tool, label, args,
duplicate, auto?}` — masalan `label: "alertlar o'qilyapti"`; `auto: true` — orkestrator o'zi qo'shgan qadam, pastga
qarang), `token` (`{text, provisional: true}` — javob matni generatsiya paytida; **vaqtinchalik**: post-tekshiruv uni rad
etishi yoki to'ldirishi mumkin, UI yakuniy matnni faqat `done.answer` dan oladi), oxirida `done`
(`{message_id, session_id, status: ok|refused|timeout|error, answer, citations[], flags[], insufficient_data, hypotheses?,
missing_data?, blocks{dN: matn}, steps[{n, tool, args, outcome, note, block, rows, tokens}], metrics{ttft_s, first_step_s, total_s,
queue_wait_s, model_steps, tool_calls, tool_tokens, prompt_version, prompt_sha256}, proposals[]}`). `hypotheses[]` =
`{cause_class, confidence, evidence[{block, fact}]}`: har gipotezada kamida bitta dalil va u **shu savolda** qaytgan
blokka ishora qilishi shart; dalilsiz gipoteza olib tashlanadi, `missing_data` ga "dalil yetarli emas (…)" qo'shiladi,
hech biri qolmasa `insufficient_data: true` (Stage 11a-3 A2). `flags`: `unknown_citation`, `unverified_number` ("tekshirilmagan son"), `truncated`, `prompt_leak`,
`llm_unavailable`, `queue_timeout`, `aborted`, `invalid_step`, `invalid_final`, `internal_error`,
`hypothesis_without_evidence`, `unasked_filter_retry` (Stage 11a-3 A1: `list_alerts`/`list_incidents` dagi
`state`/`status` filtri savolda asossiz bo'lsa — kodda qotirilgan kalit so'zlar ro'yxati — va 0 qator bersa, orkestrator
xuddi shu chaqiruvni filtrsiz qayta bajaradi; ikkala qadam ham `step` hodisasi va auditda, javob oxirida qaysi filtr
ishlatilgani yoziladi). Javobdagi son savolda yozilgan bo'lsa, "tekshirilmagan" hisoblanmaydi. Iqtibos sifatida faqat
**shu savolda** qaytgan bloklar (`dN`) qabul qilinadi; sana/vaqt butun birlik sifatida tekshiriladi (`06:08:05` dan 6, 8,
5 sonlari "ma'lum" bo'lib qolmaydi).

**Tool'lar (ADR 0011 + T1)**: `get_server_status`, `list_alerts` / `list_incidents` (`since_hours` **yoki**
`from_date`/`to_date` — UTC kunlar, ikkalasi ham kiradi, ≤ 31 kun), `list_actions(hostname?, playbook_key?, status?,
from_date?, to_date?)` (sana berilmasa oxirgi 7 kun), `get_incident`, `get_metric_summary`, `find_similar_incidents`,
`propose_action`, `cannot_do`. Har ro'yxat sarlavhasida `qatorlar` = **jami** mos qatorlar (qisqartirilgan bo'lsa ham).

**Prompt keshi**: backend model konteynerining `/health` holatini kuzatadi va har qayta ishga tushishdan keyin tizim
promptini isitadi (`INFO: aegisnexus.assistant.warm: assistant warm-up after (re)start …`); eksperiment runner'i
tiklagandan keyin ham isitadi. `ASSISTANT_WARM_WATCH=false` — o'chirish.

**Cheklovlar**: foydalanuvchiga bir vaqtda 1 savol (aks holda 429), 10 savol / 10 daqiqa (429), global navbat 1 (model
band bo'lsa `queued` hodisasi, 120 s dan keyin `queue_timeout`). Butun savolga 180 s; tool natijalari jami ≤ 600 token.

**Audit** (`audit_logs`): `assistant.ask`, har qadam `assistant.step` (tool, argumentlar, natija, blok, token), `assistant.answer`,
`assistant.feedback`, `assistant.proposal.created|accepted|rejected|expired`. `assistant.answer` javob matnining
`answer_sha256` xeshini saqlaydi. Taklif 30 daqiqadan keyin `expired` bo'ladi (har savol va sessiyani o'qishdan oldin
tekshiriladi); taklif o'zi tayangan bloklarni `citations` da saqlaydi.

**Bilim (ADR 0011 T5):** Jarvis modeli o'qitilmaydi; operatorlar yozgan va admin tasdiqlagan matnlar `search_knowledge` tool'i
orqali o'qiladi (`ASSISTANT_KNOWLEDGE_ENABLED=false` bo'lsa tool yo'q). `aegis_assistant` roli `assistant_knowledge`
jadvaliga **kirmaydi**, faqat `assistant_knowledge_approved` view'iga (faqat `approved`). Natija `kN` data bloki (600 token
umumiy byudjetda); bilim bloki ko'ringan savolda `propose_action` rad etiladi; javob oxiriga "operatorlar tasdiqlagan
bilimga asoslangan" izohi (`knowledge_used`) kodda qo'shiladi. Audit: `assistant.knowledge_created|updated|approved|retired|
deleted` — faqat id, manba va `text_sha256`. **Qo'pol so'z:** `deploy/rules/profanity.yml` bo'yicha oldindan tekshiruv
topsa, model ham, tool ham chaqirilmaydi: javob betaraf shablon (`status: refused`, bayroq `abusive`), so'z hech qayerga
yozilmaydi. Telegram'da "Noto'g'ri" faqat bahoni saqlaydi va veb havolasini yuboradi (tuzatish matni Telegram orqali qabul qilinmaydi).

**CLI**: `python -m app.cli assistant ask "SAVOL" [--as USER] [--session ID] [--json]`, `assistant proposals list
[--status S]`, `assistant proposals accept|reject ID [--as USER]`, `assistant warmup`, `assistant db-role` (parolni
`ASSISTANT_DB_PASSWORD` dan rolga qayta qo'llaydi; SQL'ga faqat SCRAM-SHA-256 verifikatori yoziladi, parolning o'zi
hech qachon — migratsiya ham shunday; parol berilmasa mavjud rol o'zgartirilmaydi). Indeks: `python -m app.assistant index`. Baholash: `make assistant-eval
SPLIT=dev|test [OUT=…]` (`python -m app.assistant eval run|score|human`, docs/assistant/eval). `--as`siz CLI host operatori
(`cli`, admin) sifatida ishlaydi.

**Sozlamalar (env)**: `ASSISTANT_ENABLED` (false), `ASSISTANT_NAME` (Jarvis), `ASSISTANT_DB_PASSWORD` (majburiy; o'qish
uchun `aegis_assistant` roli), `ASSISTANT_LLM_URL` / `ASSISTANT_EMBED_URL` (compose ichidagi nomlar),
`ASSISTANT_TIMEOUT_SECONDS` (180), `ASSISTANT_QUEUE_WAIT_SECONDS` (120), `ASSISTANT_RATE_LIMIT_COUNT` (10) /
`_WINDOW_SECONDS` (600), `ASSISTANT_PROPOSAL_TTL_SECONDS` (1800), `ASSISTANT_TOOL_TOKEN_BUDGET` (600),
`ASSISTANT_MAX_STEPS` (4).

## Telegram bog'lash (Stage 11b, ADR 0011 T4): `/api/v1/telegram-link`

Har kim faqat **o'z** akkauntini boshqaradi. Yordamchi o'chiq bo'lsa ham ishlaydi.

| Yo'l | Ruxsat | Mazmun |
|---|---|---|
| `GET /telegram-link` | viewer+ | `{linked, telegram_username, linked_at, command, available, reason}` (`command` — botdagi savol buyrug'i, `ASSISTANT_NAME` dan; `available=false` — Telegram kanali yo'q: `reason` `not_configured` yoki `unknown`). Holatni `responder` ishga tushganda `runtime_settings` ga yozadi (bot tokeni faqat unda). |
| `POST /telegram-link/code` | viewer+ (CSRF) | kanal yo'q bo'lsa `409`; aks holda `{code, expires_at}`: bir martalik, 10 daqiqa; faqat shu javobda ko'rinadi (bazada xesh); yangi kod eskisini bekor qiladi. |
| `DELETE /telegram-link` | viewer+ (CSRF) | Bog'lanish va ochiq kodni o'chiradi: `{linked: false, revoked}`. |

Bot buyruqlari (faqat `TELEGRAM_CHAT_ID` chatida; `responder` jarayoni; `/buyruq@boshqabot` bajarilmaydi, nomsiz yoki o'z botimiz nomi bilan ishlaydi): `/link KOD`, `/unlink`, `/help`,
`/jarvis savol`; shaxsiy chatda oddiy matn ham savol. Baholash tugmalari `ASSISTANT_TELEGRAM_KEY` bilan imzolanadi.
Takliflarni Telegram'dan qabul qilib bo'lmaydi; L3 tasdiq o'zgarmagan.

Sozlamalar (`responder`): `ASSISTANT_ENABLED`, `ASSISTANT_NAME`, `ASSISTANT_DB_PASSWORD`, `ASSISTANT_TELEGRAM_KEY`,
`DASHBOARD_URL` (xabarlardagi havola; bo'sh — havolasiz).
