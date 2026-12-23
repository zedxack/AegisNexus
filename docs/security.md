# Xavfsizlik: tahdid modeli, holat va bo'shliqlar (Stage 12a)

Bu hujjat **o'lchangan** holatni yozadi (`docker inspect`, `ss -tlnp`, `trivy`, `openssl`), taxmin emas. "Oldin" ustunlari 12a boshlanishidan
(2026-12-10, `main` = `v0.11.0`) olingan, "keyin" ustunlari shu bosqich oxirida. Tuzatilmagan narsa ochiq yozilgan (§5).

## 1. Aktivlar va chegaralar
| Aktiv | Nega muhim |
|---|---|
| Ma'lumotlar bazasi | metrikalar, insidentlar, audit, foydalanuvchi parol xeshlari (argon2id), agent token xeshlari (SHA-256), yordamchi suhbatlari |
| Server tokenlari (agent) | ma'lumot yuborish va buyruq olish huquqi (bitta serverga) |
| Operator seansi / tasdiqlash huquqi | L3 amalni tasdiqlash = serverda amal bajarish |
| Telegram bot tokeni, `RESPONDER_HMAC_KEY`, `ASSISTANT_TELEGRAM_KEY`, DB parollari | `.env` da |
| Lokal LLM va uning bilimi | model matni ko'rsatma emas, ma'lumot (ADR 0011) |

| Chegara | Kim → nima | Himoya |
|---|---|---|
| Brauzer → proksi | operator → panel/API | TLS (mahalliy CA), HSTS, CSP, Secure+HttpOnly+SameSite=Strict cookie, CSRF tokeni, rollar (viewer/operator/admin) |
| Agent → proksi → backend | server → ingest/komandalar | TLS + sertifikat tekshiruvi (CA), server tokeni (xesh), agentning o'z allowlist'i (default-deny) |
| Backend/analyzer/responder → DB | ilova → PostgreSQL | ichki Docker tarmog'i, `127.0.0.1` dan boshqa portga chiqmaydi |
| Yordamchi → DB | LLM tool'lari → faqat o'qish | `aegis_assistant` roli (SELECT, sirli ustunlarsiz; bilimlar faqat tasdiqlangan view) |
| Yordamchi → model | backend → llama | `internal` tarmoq (tashqariga yo'l yo'q), model konteynerlari root'siz, read-only |
| Mikrofon → panel → `assistant-voice` | foydalanuvchi → nutq modeli | brauzer ruxsati + `Permissions-Policy microphone=(self)`; WAV ≤ 30 s, faqat backend orqali: xizmat o'zining `internal` tarmog'ida; audio saqlanmaydi, matn log/auditga yozilmaydi; suhbat rejimini foydalanuvchi o'zi yoqadi, yordamchi ismisiz aytilgan gap serverda tashlanadi va sahifaga ham qaytmaydi; ovoz faqat savol beradi, amalni qabul qilish yoki tasdiqlash qo'lda |
| Telegram → responder | bot yangilanishlari | faqat sozlangan chat, imzolangan tugmalar, havola bog'lash bir martalik kod |

**Aktorlar.** (a) tarmoqdagi begona (LAN); (b) buzilgan yoki soxta agent (bitta server tokeni); (c) past huquqli foydalanuvchi (viewer/operator),
(d) foydalanuvchi ma'lumotiga/LLM matniga yashiringan ko'rsatma (prompt injection, bilim matni); (e) ta'minot zanjiri (rasmlar, paketlar);
(f) host'dagi boshqa lokal foydalanuvchi; (g) operatorning o'z xatosi (tasodifiy amal). Doiradan tashqari: host OS yoki Docker daemon'ning o'zi buzilgan,
jismoniy kirish, DoS katta hajmda.

## 2. Komponentlarning holati (o'lchangan)
Konteynerlar (`docker inspect`; "oldin" 12a boshida, "keyin" oxirida):

| Konteyner | UID oldin → keyin | rootfs | cap_drop | no-new-priv | Xotira / CPU / pids | healthcheck | Host port |
|---|---|---|---|---|---|---|---|
| backend | root → 10001 | rw → **ro** | yo'q → ALL | yo'q → ha | cheksiz → 1 GiB / 2 / 256 | bor | 127.0.0.1:8000 |
| analyzer | root → 10001 | rw → ro | yo'q → ALL | yo'q → ha | cheksiz → 768 MiB / 1 / 256 | **yo'q → bor** (`app.lockprobe`) | — |
| responder | root → 10001 | rw → ro | yo'q → ALL | yo'q → ha | cheksiz → 512 MiB / 1 / 256 | **yo'q → bor** | — |
| migrate (bir martalik) | root → 10001 | rw → ro | yo'q → ALL | yo'q → ha | cheksiz → 256 MiB / 1 / 256 | yo'q (chiqish kodi) | — |
| db (postgres:18) | root→gosu→postgres → **999 dan boshlanadi** | rw → ro | yo'q → ALL | yo'q → ha | cheksiz → 2 GiB / 2 / 512 | bor | 127.0.0.1:5432 |
| assistant-llm | root → 10001 | ro | ALL | ha | 6 GiB / 4 / yo'q → 256 | bor | — (internal) |
| assistant-embed | root → 10001 | ro | ALL | ha | 1.5 GiB / 2 / yo'q → 256 | bor | — (internal) |
| assistant-voice (12c, ixtiyoriy) | 10001 | ro | ALL | ha | 1.5 GiB / 4 / 256 | bor | — (internal) |
| **proxy (yangi, Caddy)** | 1000 (operator uid) | ro | ALL | ha | 128 MiB / 1 / 256 | bor | 127.0.0.1:8443 (HTTPS), 127.0.0.1:8080 (→HTTPS yo'naltirish) |
| testbed web/db/file-01 | root | rw | — | — | 256 MiB / 0.5 | yo'q | — |
| testbed loadgen | 10001 | rw | — | — | 64 MiB / 0.25 | yo'q | — |

`assistant-voice` 2026-12-23 da ishlab turgan konteynerda tekshirildi. Uning yagona tarmog'ida (`voice`, `internal`) o'zidan boshqa faqat backend bor, standart yo'nalish
(default route) yo'q: internet, baza, til modeli va proksiga TCP ulanish "Network is unreachable" yoki nom topilmasligi bilan tugadi. Backend'ning HTTP API'siga esa, autentifikatsiyasiz mijoz kabi, yeta oladi.

Host'da tinglovchi portlar (`ss -tlnp`): faqat `127.0.0.1:{5432, 8000, 8080, 8443}`; `0.0.0.0` da ilova porti yo'q. LAN uchun `PROXY_BIND=0.0.0.0`
(faqat proksi) — standart emas. Hech bir konteynerda `docker.sock`, `privileged`, `host` tarmog'i yoki PID yo'q.

**Sirlar** (barchasi `.env`, `testbed/.env`; repoga hech qachon): `POSTGRES_PASSWORD`, `BACKEND_DB_PASSWORD`, `ANALYZER_DB_PASSWORD`,
`RESPONDER_DB_PASSWORD`, `ASSISTANT_DB_PASSWORD`, `TELEGRAM_BOT_TOKEN`,
`RESPONDER_HMAC_KEY`, `ASSISTANT_TELEGRAM_KEY`, server tokenlari (`testbed/.env`; bazada faqat SHA-256), CA kaliti `deploy/certs/ca/ca.key`
(`600`, konteynerga ulanmaydi), `deploy/certs/server.key` (`600`). Pre-commit "Detect hardcoded secrets" va CI `security` ishi bor.

## 3. HTTPS (reverse proxy)
```
brauzer ──https──▶ proxy (Caddy, 8443) ──http, ichki tarmoq──▶ backend:8000
agent   ──https──▶ proxy (proxy:8443, CA bilan tekshiriladi) ─┘
                   proxy :8080 ──308──▶ https  (HSTS yuborilmaydi: HTTP'da befoyda)
```
* Rasm `caddy@sha256:003a9780…` (v2.11.9) bilan qadalgan; `admin off`, `auto_https off` (tashqariga sertifikat so'rovi yo'q).
* Sertifikat: `make certs` (`scripts/gen-certs.sh`) — mahalliy CA (EC P-256, 10 yil) va server sertifikati (397 kun; SAN: `localhost`, `proxy`, `127.0.0.1`,
  `::1`, host nomi + `CERT_HOSTS`). Yangilash: `make certs RENEW=1`. Brauzerga `deploy/certs/ca.pem` ni bir marta ishonchli qiling.
  LAN: `CERT_HOSTS="aegis.lan,192.168.1.20" make certs RENEW=1`, `.env` da `PROXY_BIND=0.0.0.0`, `PROXY_PUBLIC_HOST`, `DASHBOARD_URL`.
* Sarlavhalar (proksi, `defer` — backend'nikidan ustun): `Strict-Transport-Security` (faqat HTTPS), `Content-Security-Policy`, `X-Frame-Options: DENY`,
  `X-Content-Type-Options`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`; `Server` olib tashlangan. API javoblari
  ham oladi (oldin CSP faqat statik fayllarda edi).
* Cookie `Secure` (compose standarti `SESSION_COOKIE_SECURE=true`); kod standarti `false` (testlar, oddiy HTTP dev). Brauzerlar `http://localhost` da ham
  Secure cookie'ni qabul qiladi, shuning uchun to'g'ridan-to'g'ri `127.0.0.1:8000` ham ishlaydi.
* Agent: `tls_ca_path` bilan tekshiradi; **tekshiruv o'chirilmagan**. Sinov: web-01 ichidan tizim ishonch ombori bilan → `CERTIFICATE_VERIFY_FAILED`,
  mahalliy CA bilan → `HTTP 200`.
* `X-Forwarded-*` **ishonilmaydi** (uvicorn standarti): `127.0.0.1:8000` har bir lokal foydalanuvchiga ochiq, ishonchli bo'lsa audit/limit IP'sini soxtalashtirish mumkin edi
  (reviewer topilmasi). Audit IP — TCP peer (proksi orqali: Docker NAT sabab bridge shlyuzi, o'lchangan `172.18.0.1`).

## 4. Tahdidlar bo'yicha holat
| Tahdid | Nazorat | Holat |
|---|---|---|
| LAN'da trafikni tinglash/o'zgartirish | TLS + HSTS; ilova portlari 127.0.0.1 | yopildi (12a) |
| Soxta backend'ga agent ulanishi (MITM) | agent sertifikatni CA bilan tekshiradi | yopildi (12a) |
| Buzilgan agent boshqa serverga yozishi | token → bitta server; buyruqlar agentning o'z allowlist'ida | oldin ham bor |
| Konteyner buzilsa host'ga chiqish | root'siz, ro rootfs, cap yo'q, no-new-privileges, limitlar, docker.sock yo'q | yopildi (12a), testbed istisno §5 |
| LLM/bilim matni orqali amal | taklif faqat; bilim bor kontekstda taklif yo'q; tasdiqlash — odam | oldin ham bor (11) |
| Ma'lumot yo'qolishi | `make backup`, `make restore-test` (docs/backup.md) | yopildi (12a), cheklovlar bilan |
| Zaif rasmlar | trivy; apt yangilash | qisman (§5) |

## 5. Topilgan bo'shliqlar
| # | Topilma | Xavf | Holat |
|---|---|---|---|
| G1 | backend, analyzer, responder, migrate, assistant-* root sifatida ishlardi; db root bilan boshlanib gosu orqali tushardi | yuqori | **tuzatildi**: uid 10001 (db: 999) |
| G2 | rootfs yozish mumkin, cap_drop/no-new-privileges yo'q (assistant-* dan tashqari) | yuqori | **tuzatildi** |
| G3 | xotira/CPU/pids chegarasi yo'q (backend, analyzer, responder, db) | o'rta | **tuzatildi** |
| G4 | analyzer/responder'da healthcheck yo'q | past | **tuzatildi** (advisory-lock probe) |
| G5 | TLS yo'q; agent→backend oddiy HTTP | yuqori (LAN'ga ochilsa) | **tuzatildi** (proksi + CA) |
| G6 | cookie `Secure` emas; HSTS/Permissions-Policy yo'q; CSP API javoblarida yo'q | o'rta | **tuzatildi** |
| G7 | `.env` rejimi 664 (guruh o'qiy oladi) | o'rta | **tuzatildi** → 600 |
| G8 | zaxira yo'q | yuqori | **tuzatildi** (cheklovlar docs/backup.md) |
| G9 | backend rasmida tuzatilishi mumkin HIGH CVE (openssl, glibc, zstd: 9 ta) | o'rta | **tuzatildi** (`apt upgrade`: 56 → 47 HIGH, tuzatilgani 0) |
| G10 | backend, analyzer, responder DB'ga **superuser** `aegis` bilan ulanardi | yuqori | **yopildi** (12b): har servis o'z roli bilan (`aegis_backend/analyzer/responder`, superuser emas), egasi faqat `migrate`/`cli`/host vositalari; §7 |
| G11 | backend→DB ulanishi shifrlanmagan (`ssl=off`) | past (ichki tarmoq, port tashqariga chiqmaydi) | qabul qilingan |
| G12 | rasmlardagi tuzatilmagan CVE: backend 47 HIGH (Debian'da tuzatma yo'q), postgres:18 102 HIGH + 2 CRITICAL (libxml2 — tuzatma yo'q; Go stdlib `gosu` — endi ishga tushmaydi, chunki `user:` berilgan), caddy 9 HIGH (libssl/busybox; Caddy o'z Go TLS'ini ishlatadi, busybox faqat healthcheck), llama.cpp 10 HIGH (digest qadalgan: yangilash baholash bazasini o'zgartiradi) | o'rta | qabul qilingan, har bosqichda qayta skan |
| G13 | testbed node'lari root (`nginx`/`postgres` ni ishga tushirish va `service.restart` uchun), rootfs yozish mumkin, `db-01` da `trust` auth | testbed (sinov obyekti) | istisno: bu *o'lchanayotgan tizim*; konteynerni qattiqlashtirish MTTD/MTTR ni o'zgartirishi mumkin. Izolyatsiyalangan tarmoq, 127.0.0.1 ga port yo'q |
| G14 | e2e da brauzer `ignoreHTTPSErrors` bilan ishlaydi (Playwright rasmida CA import vositasi yo'q) | past | qabul qilingan: skript avval `curl --cacert` bilan zanjirni va HSTS/redirect ni tekshiradi |
| G15 | CA kaliti va zaxiralar shu mashinaning o'zida; server sertifikati qo'lda yangilanadi (397 kun) | o'rta | qabul qilingan; docs/backup.md, `make certs RENEW=1` |
| G16 | `docker` guruhidagi foydalanuvchi = host root | — | doiradan tashqari |
| G17 | to'g'ridan-to'g'ri `127.0.0.1:8000` (oddiy HTTP) CLI/healthcheck uchun ochiq qoladi: lokal foydalanuvchi proksini chetlab o'tishi mumkin (HSTS/CSP'siz, lekin backend'ning o'z sarlavhalari va autentifikatsiyasi bilan) | past | qabul qilingan; XFF ishonchi o'chirilgan |
| G18 | backend rasmi `apt upgrade` bilan quriladi, asos rasm digest bilan qadalmagan: qurilish takrorlanmaydi, G9 raqamlari bitta sanaga tegishli | past | qabul qilingan |

## 6. Qayta tekshirish buyruqlari
```
docker ps -a --format '{{.Names}}' | xargs docker inspect | jq '.[] | {n:.Name,u:.Config.User,ro:.HostConfig.ReadonlyRootfs,cap:.HostConfig.CapDrop,sec:.HostConfig.SecurityOpt}'
ss -tlnp | grep -E ':(5432|8000|8080|8443) '
curl -sSI --cacert deploy/certs/ca.pem https://localhost:8443/ | grep -iE 'strict|content-security|x-frame'
curl -sSI http://localhost:8080/ | grep -i '^location'
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy image --severity HIGH,CRITICAL aegisnexus-backend:latest
```

## 7. DB rollari (Stage 12b, G10)
Migratsiya `0014` har uzoq ishlaydigan servis uchun alohida login roli yaratadi; huquqlar har jarayonning SQL'idan bayonotma-bayonot chiqarilgan
(`GRANTS` — `backend/alembic/versions/0014_service_roles.py`). Parollar `.env` dagi `BACKEND_/ANALYZER_/RESPONDER_DB_PASSWORD`, `migrate` har `make up` da
qo'llaydi (`python -m app.db.roles sync`). Egasi `aegis` faqat bir martalik `migrate`, `cli` (`make cli ARGS="..."`) va host vositalari (testlar, eksperimentlar, zaxira).

O'lchangan (WSL2, 2026-12-16): `pg_stat_activity` — backend `aegis_backend`, analyzer `aegis_analyzer`, responder `aegis_responder`;
uchala rol `rolsuper/createrole/createdb/bypassrls = f`. Jadval huquqlari (`GRANTS`, faqat ustun darajasidagilar bilan): backend 21, responder 18, analyzer 7 jadval (ustun darajasida
cheklangan: analyzer foydalanuvchilar/sessiya/token xeshlarini ko'rmaydi; responder parol va agent-token xeshlarini ko'rmaydi).
Partitsiya DDL egalikni talab qiladi: backend ikki `SECURITY DEFINER` funksiyani qat'iy chegaralar bilan chaqiradi.
Har yangi jadval migratsiyada aniq grant oladi (default privileges yo'q): `tests/test_db_roles.py` katalogni `GRANTS` bilan solishtiradi;
`make test-roles` API test modullarini `aegis_backend` sifatida qayta yurgizadi.
Tekshiruv (2026-12-16): `make test` backend 815 passed / 7 skipped; `make test-roles` 175 passed / 2 skipped; HTTPS API smoke (vaqtinchalik admin:
11 ta GET 200, `PUT /autoremediation` 200, logout 204, keyin 401); real CPU fault — analyzer alert/insident, responder L1 amal (bajarildi) va L3 tasdiq
so'rovi yaratdi; uchala servis logida `permission denied` 0.

**Review topilmasi (2026-12-17, tuzatildi — migratsiya `0015`).** 0014 dagi ikki `SECURITY DEFINER` funksiyaning `search_path`'ida
`pg_temp` yo'q edi: PostgreSQL chaqiruvchining vaqtinchalik sxemasini birinchi qidirardi va `aegis_backend` rolida kod bajarishga erishgan
hujumchi `date` nomli vaqtinchalik domen orqali egasi (superuser) huquqiga ko'tarila olardi (testda takrorlandi: "shadow type ran as aegis").
Ya'ni yuqoridagi G10 "yopildi" bahosi 0015 gacha to'liq emas edi. Tuzatish: `search_path = pg_catalog, public, pg_temp` va `PUBLIC` dan
`TEMPORARY` olib tashlandi. Yana: `make test-roles` dagi `SET ROLE` commit qilinmagani uchun rollback'dan keyin bekor bo'lardi (testlar
egasi sifatida yurishi mumkin edi); tuzatildi va qayta yurgizildi (175 passed). `pg_restore` yangi bazaga database darajasidagi `REVOKE` ni
ko'chirmaydi — u yerda faqat funksiya sozlamasi himoya qiladi.

**Qolgan ishonch chegarasi (halol).** Rollar eng kam huquqni beradi, lekin `aegis_backend` `actions`, `commands` va `users.password_hash`
ga yoza oladi (dashboard shularni bajaradi): "tasdiq faqat `decide()` orqali" qoidasi DB grantlari bilan emas, KOD bilan ta'minlanadi.

