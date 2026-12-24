# 12 — Mustahkamlash (Stage 12a): HTTPS, root'siz konteynerlar, zaxira

> Holat: **12a bajarildi** (§1–§5), keyingi qismlar §6 dan boshlanadi. Yakuniy eksperiment §15 da, himoya demosi ssenariysi `docs/demo.md` da.
> §1–§5 dagi barcha raqamlar shu mashinada (i5-6200U, 14 GB, GPU yo'q) 2026-12-10/11 da olingan; xom natijalar `experiments/results/hardening-smoke-full-*`,
> buyruqlar `docs/security.md` §6 da.

## 1. Maqsad va usul
Tizim LAN'ga chiqishga tayyor bo'lishi uchun: (1) haqiqiy holatni o'lchash (`docker inspect`, `ss -tlnp`, `trivy`), (2) bo'shliqlarni tuzatish,
(3) hech narsa buzilmaganini ko'rsatish (testlar, e2e, MTTD/MTTR smoke). Audit natijasi — `docs/security.md` (tahdid modeli, komponentlar holati, 17 ta
topilma, har biri uchun holat).

## 2. Nima o'zgardi
| Yo'nalish | Oldin (o'lchangan) | Keyin |
|---|---|---|
| Konteyner foydalanuvchisi | backend, analyzer, responder, migrate, assistant-*: **root**; db root→gosu | uid 10001 (db: 999 dan boshlanadi) |
| rootfs / imkoniyatlar | yozish mumkin; cap_drop yo'q (assistant-* dan tashqari) | read-only (+ `/tmp` xotirada), `cap_drop: ALL`, `no-new-privileges` |
| Resurs chegarasi | backend, analyzer, responder, db: yo'q | xotira, CPU, pids hammasida (§ jadval security.md) |
| Healthcheck | analyzer, responder: yo'q | `python -m app.lockprobe` (singleton advisory lock ushlab turilganmi) |
| Transport | brauzer va agent: oddiy HTTP | Caddy (digest bilan qadalgan) + mahalliy CA; agent sertifikatni **tekshiradi** |
| Sarlavhalar/cookie | CSP faqat statik fayllarda; cookie Secure emas | HSTS (faqat HTTPS), CSP, X-Frame, Referrer-Policy, Permissions-Policy, COOP — barcha javoblarda; cookie Secure+HttpOnly+SameSite=Strict |
| `.env` | rejim 664 | 600 |
| Zaxira | yo'q | `make backup`, `make restore-test`, systemd namuna (yoqilmagan) |
| backend rasmi | 56 HIGH (9 tasi tuzatiladigan) | 47 HIGH (tuzatiladigani 0) |

Tadqiqot qaroriga tegmagan narsalar: Python 3.12, `postgres:18` rasmi, llama.cpp digesti (baholash bazasi), testbed node tarkibi.

## 3. O'lchovlar
### 3.1 Zaxira va tiklash (`make backup`, `make restore-test`; baza 343 MB, 24 jadval + partitsiyalar)
| O'lchov | Qiymat |
|---|---|
| Dump hajmi (`-Fc`) | 16.35 MB (hardening'dan oldin), 16.49 MB (keyin) |
| Dump vaqti | 5 s (oldin), 11 s (keyin; model konteynerlari ishga tushayotgan, load average 8) |
| Tiklash vaqti (RTO) | **10.2 s** (oldin, yuk past) → **21.1–23.5 s** (keyin, 3 o'lchov; load average 8) → **14.2 s** (keyin, yuk past, 4-o'lchov) |
| Tekshiruv | jadval 24 = 24, alembic `0013` = `0013`, oxirgi metrika vaqti dump'dan 38 s ga orqada (agent 15 s oralig'i), tiklangan qatorlar ≤ jonli |
| Fayl rejimi | `backups/` 700, fayllar 600 |
RTO yuk past paytda 10.2 → 14.2 s (+39%), yuk yuqori paytda 21–24 s: farqning bir qismi yuk bilan, qolgani db'ning 2 CPU / 2 GiB chegarasi
va read-only rootfs bilan bog'liq bo'lishi mumkin; sabablar alohida o'lchanmadi (har holatda n = 1–3).

### 3.2 Rasm zaifliklari (trivy, HIGH+CRITICAL)
| Rasm | HIGH | CRITICAL | Tuzatilishi mumkin | Izoh |
|---|---|---|---|---|
| backend (oldin) | 56 | 0 | 9 | openssl, glibc, zstd |
| **backend (keyin, `apt upgrade`)** | 47 | 0 | **0** | Debian'da tuzatma yo'q |
| testbed web | 0 | 0 | 0 | |
| postgres:18 | 102 | 2 | 38 | rasm o'zgartirilmaydi (qat'iy qaror); libxml2 (tuzatma yo'q), Go stdlib `gosu` (endi ishga tushmaydi) |
| caddy (digest) | 9 | 0 | 8 | Caddy o'z Go TLS'ini ishlatadi; libssl/busybox faqat healthcheck uchun |
| llama.cpp (digest) | 10 | 0 | 10 | yangilash baholash bazasini o'zgartiradi — qilinmadi |

### 3.3 Testlar
backend `763 passed, 7 skipped` (oldin 760: +3 yangi), agent `95 passed`, frontend `83 passed`; `ruff`, `mypy` (backend, agent) toza.
(hardened stack ustida, `make test`).

### 3.4 E2E (HTTPS orqali)
Haqiqiy stack, haqiqiy nosozliklar, `https://localhost:8443` (Caddy), cookie `Secure`+`HttpOnly`+`SameSite=Strict` har kirishda tekshiriladi.
Skript avval zanjirni `curl --cacert`, HSTS sarlavhasi va HTTP→HTTPS yo'naltirishni tekshiradi, keyin brauzerni ishga tushiradi.
* **desktop 6/6 o'tdi** (3-urinish), **phone 2/2 o'tdi** (4-urinish, `PHASES=phone`).
* 1-urinish: 4 o'tdi, 5-test yiqildi (yordamchi yoqilgan, spec "o'chiq"ni kutadi: muhit). 2-urinish: `kill_mem_hog` soatiga 2 marta chegarasi.
  3-urinishda phone `kill_cpu_hog` chegarasiga tushdi (smoke eksperimentlari ishlatgan), chegara tugagach qaytarildi. Bular HTTPS bilan bog'liq emas.

### 3.5 MTTD/MTTR smoke (regressiya tekshiruvi)
Reja `hardening-smoke` — baseline'dagi `web_cpu_100` bilan **bir xil** bitta nosozlik (full rejim, 360 s, simulyatsiya qilingan operator 60 s).
Taqqoslash: `baseline-full-01a22d68` (Stage 7, n = 5).

| Ishga tushirish | n | MTTD o'rtacha (s) | MTTR o'rtacha (s) |
|---|---|---|---|
| baseline-full (Stage 7) | 5 | 95.8 (min–maks 90.4–102.0) | 243.2 (225.7–252.4; bootstrap 95% [234.0; 250.0]) |
| hardening-smoke #1 | 1 | 76.8 | 257.9 |
| hardening-smoke #2 | 3 | 74.6 (72.4–76.9) | 235.5 (227.7–240.5) |

* **MTTR o'zgarmadi** (235.5 baseline ishonch oralig'i ichida; #1 dagi 257.9 baseline maksimumidan 5.5 s yuqori, n=1; #2 da takrorlanmadi).
* **MTTD 20 s past** (74.6 va 76.8 vs 90–102). Bu 12a'ga bog'lanmaydi: baseline Stage 7 da olingan, ungacha analyzer/qoidalar o'zgargan;
  aniq sababi ajratilmagan. Eng muhimi — kechikish **ortmadi**. Bu **kichik namuna** (n=4), statistik xulosa emas.
* Recall 4/4, alertlar muvofiq, FP 0.

## 4. Muammolar va cheklovlar (halol)
* `hardening-smoke` natijalari git `(dirty)` holatida olindi (hujjat/skript o'zgarishlari commit qilinmagan edi; backend/agent kodi o'zgarmagan, commit `133408b`).
* `docs/security.md` dagi "o'lchangan" qiymatlar (`ss`, `docker inspect`, `.env` rejimi) repodan tekshirilmaydi: ular shu mashinaning o'lchovi, qayta tekshirish buyruqlari §6 da.
* Reviewer: X-Forwarded-For ishonchi (G17) olib tashlandi; `backup.sh`/`restore-test.sh` `.env` ni source qilmaydi, `restored > live` endi xato emas (eslatma), `bc` kerak emas.
* E2E ni birinchi ishga tushirishda 4/5 test o'tdi; 5-chisi yordamchi `.env` da yoqilgani uchun yiqildi (spec "o'chiq" holatni kutadi, HTTPS bilan
  bog'liq emas); ikkinchi urinishda `kill_mem_hog` soatiga 2 marta chegarasiga tushdi (muhit, HTTPS emas). Natija §3.4.
* G10 (**DB superuser bilan ulanish**) — 12a da ochiq edi; 12b da yopildi (§7).
* Testbed node'lari root: ular *o'lchanayotgan tizim*, qattiqlashtirish MTTD/MTTR'ni o'zgartirishi mumkin.
* Zaxira shu diskda; sertifikat qo'lda yangilanadi; CA kaliti shu mashinada.
* HTTPS sinovi brauzer uchun `ignoreHTTPSErrors` bilan (zanjir `curl --cacert` bilan tekshiriladi).

## 5. Xulosa
Ilova konteynerlari endi root'siz, read-only, imkoniyatsiz va cheklangan; trafik TLS bilan, agentlar sertifikatni tekshirib ulanadi; ma'lumot
bazasi zaxiralanadi va tiklash vaqti o'lchangan. Aniqlash/tiklash vaqti ortmadi. Eng katta ochiq xavf — ilovaning DB superuser huquqi (G10).

## 6. Muhit ko'chishi (2026-12-15): Ubuntu → Windows 10 + WSL2
Ish muhiti almashtirildi: Ubuntu o'chirildi, endi Windows 10 + WSL2 (Ubuntu, 8 GB RAM, Docker Engine WSL ichida). Loyiha GitHub'dan yangidan clone qilindi.

**Yo'qoldi** (zaxira arxivi buzilgan, tiklab bo'lmadi): eski `.env` (barcha sirlar), `deploy/models`, `deploy/ml` (ML artefaktlari), `deploy/certs` (CA va server kaliti), `backups/` va butun PostgreSQL bazasi (metrikalar, alertlar, insidentlar, foydalanuvchilar, `assistant_knowledge`, Telegram bog'lanishlari).

**Tiklandi** (noldan): yangi `.env` (barcha parol/kalitlar `openssl rand` bilan yangi), yangi mahalliy CA va sertifikat, ikkita assistent modeli (`qwen35-4b`, `nomic-embed-v2`; sha256 `models.lock` bilan tasdiqlangan), migratsiyalar (`0013 (head)`), 3 testbed serveri qayta ro'yxatdan o'tkazildi (yangi tokenlar), assistent konteynerlari.

**Qaytmaydi:**
* ML artefakti yo'q: `ML_ENABLED=false` bo'lib qoladi; modelni qayta o'qitish uchun yangi soak/tuning run kerak (baseline/holdout ma'lumotlarida o'qitish taqiqlangan).
* Eski baza yo'q: tarixiy metrikalar, insidentlar, tasdiqlangan operator bilimi va foydalanuvchilar yo'q; yangi bazada faqat bu ko'chishdan keyingi ma'lumot bor.
* Telegram bot token/chat id kiritilmagan (egasi o'zi kiritadi).

**Saqlangan:** tajriba natijalari va thesis raqamlari commit qilingan fayllarda (`experiments/results/`, `docs/thesis/`) — ularga tegilmadi. Ularni qayta ishlab chiqarish uchun eski baza kerak emas, ammo shu mashinadagi yangi o'lchovlar (vaqtlar, RTO) avvalgilar bilan to'g'ridan-to'g'ri solishtirilmaydi (boshqa uskuna: 4 yadro, 8 GB).

**Tiklashdan keyingi tekshiruv (shu mashinada):** `make lint` va `make typecheck` xatosiz; `make test`: backend 763 passed / 7 skipped, agent 95 passed, frontend 83 passed. Dashboard `https://localhost:8443` HTTP 200; 3 server online; `make assistant-up` — Jarvis tayyor (warm-up 178.6 s).
**Fault sinovi:** `make fault NODE=web-01 KIND=cpu SECONDS=60` alert bermadi (qoida `cpu_high` >90% ni 60 s talab qiladi, fault shuncha davom etadi — qoida kutilgandek ishladi). 150 s fault: birinchi buzilish 17:38:25, alert `cpu_high` 17:39:34 (UTC), insident `c27fbf92` ochildi.

### 6.1 Baseline qayta yugurishi: Ubuntu (Stage 7) vs WSL2
Bir xil reja (`baseline.yml`, sha256 `ed8db27649cb`), bir xil qoidalar (sha256 `11d2a4524f2f`), 5 takror. Natijalar:
`experiments/results/baseline-detection-01a27ae5-wsl2`, `baseline-full-01a27c5a-wsl2` (eski: `baseline-detection-01a22a70`, `baseline-full-01a22d68`).

**Konfiguratsiya farqi:** Stage 7 da faqat statik qoidalar bor edi; WSL2 run standart sozlamada (`ADAPTIVE_ENABLED=true`, ML o'chiq).
Shuning uchun umumiy recall 56% → 98% (detection) / 100% (full) — bu adaptiv detektor hissasi, muhit emas. Adolatli solishtirish uchun
WSL2 run'lari `report --detector static` bilan ham hisoblandi (faqat statik alertlar): recall 56% [41–69], aniq 25/25, nozik 0/20 — Stage 7 bilan bir xil.

| Stsenariy (aniq) | MTTD det. Ubuntu | MTTD det. WSL2 (statik) | MTTD full Ubuntu | MTTD full WSL2 (statik) | MTTR Ubuntu | MTTR WSL2 |
|---|---|---|---|---|---|---|
| `web_cpu_100` | 87.0 | 83.2 | 95.8 | 89.4 | 243.2 | 240.3 |
| `web_mem_high` | 75.7 | 73.4 | 76.8 | 77.0 | 218.3 | 279.2 |
| `web_disk_full` | 40.7 | 43.0 | 49.2 | 45.5 | 130.5 | 123.9 |
| `web_stop_service` | 42.7 | 47.0 | 50.9 | 43.9 | 108.1 | 92.2 |
| `db_stop_service` | 44.4 | 43.8 | 44.4 | 46.6 | 92.5 | 94.9 |

(soniya, o'rtacha, n=5.) Avto-tuzatish: aniq stsenariylarda ikkala muhitda 25/25; amallar 30 bajarilgan / 30 muvaffaqiyatli. WSL2 hisobotidagi
"25/45 = 56%" maxrajga adaptiv aniqlagan 20 nozik injeksiya ham kiradi (ular uchun avto-tuzatuvchi playbook yo'q). Precision ikkala muhitda 100%, FP/soat 0.

**Muhit farqi:** Ubuntu — i5-6200U, 14 GB, mahalliy Docker; WSL2 — 4 yadro, 8 GB (WSL VM), Docker Engine WSL ichida, assistent konteynerlari
ham ishlab turgan. Aksariyat farqlar CI oralig'ida; eng katta farq `web_mem_high` MTTR (+61 s, Ubuntu CI [208.5; 226.4] vs WSL2 [268.4; 291.4]) —
sababi o'rganilmagan (gipoteza: kichikroq RAM/WSL xotira boshqaruvi). Eksperiment `INHIBIT=` bilan yugurdi (WSL2 da `systemd-inhibit` rad etildi;
Windows uyqusi qo'lda o'chirilgan). Git: `282ff6b7ad` (hujjat o'zgarishlari, kod Stage 12a bilan bir xil).

## 7. Stage 12c B1: zaxira yaxlitligi va izolyatsiyalangan tiklash (2026-12-18)
**Muammo (Phase A auditi):** bu muhitda bitta ham zaxira yo'q edi; 12a zaxirasida manifest/checksum yo'q edi; restore-test jonli
klasterda vaqtinchalik baza yaratib, rollarni (globals) tiklamasdi va mavjud bazaga `pg_restore -d` qilardi.

**Avval himoya:** kod o'zgarishidan oldin mavjud skript bilan alohida xavfsizlik zaxirasi olindi (`backups/safety-20261218T134940Z/`,
faqat o'qish uchun: papka 500, fayllar 400; SHA-256, hajm, commit `dabb957`, alembic `0015`, PostgreSQL 18.7 qayd etildi). B1 davomida
unga tegilmadi (oxirida SHA-256 qayta tekshirildi: OK).

**Nima qilindi:** bitta zaxira = bitta papka (`aegis-<id>/`: dump, globals, `tables.tsv`, `privileges.txt`, `MANIFEST`), vaqtinchalik
papkada quriladi, o'zini tekshiradi va bitta atomar `rename` bilan e'lon qilinadi; `flock`; retention eng yangi `BACKUP_KEEP_MIN` VALID
to'plamni hech qachon o'chirmaydi; `make backup-verify`, `make backup-status` (6 holat, alohida chiqish kodlari); restore-test —
tarmoqsiz bir martalik konteyner, `pg_restore --create`, manifest bilan solishtirish, 19 tekshiruv. Tafsilot: `docs/backup.md`.

**Topilgan nuqson (o'lchangan):** mavjud bazaga `pg_restore -d` (12a restore-test va hujjatdagi qo'lda tiklash) baza darajasidagi
ACL'ni tiklamaydi: shu zaxiradan shunday tiklanganda `datacl = NULL` va `aegis_backend` TEMPORARY huquqiga ega bo'ldi (0015 himoyasi
yo'qoldi). `--create` bilan tiklashda ACL manbadagidek (barmoq izi 542 fakt bayt-bayt bir xil). 12a restore-test bu farqni ko'rmasdi:
u faqat jadval/qator sonlarini solishtirardi.

| O'lchov (WSL2, baza 82 MB, 31 jadval, 370 554 qator; yakuniy kod, commit `852617d`) | Qiymat |
|---|---|
| Zaxira (to'liq to'plam), n = 1 | 7.1 s (dump qismi 2.9 s) |
| Zaxira hajmi | 3.88 MB (dump 3.82 MB) |
| `backup-verify`, n = 1 | 1.8 s |
| Bazani tiklash, n = 3 | 4.4 / 4.4 / 4.3 s |
| Butun izolyatsiyalangan restore-test, n = 3 | 15.8 / 15.7 / 16.3 s; 19/19 PASS har safar |

Bu bazani tiklash vaqti, xizmat RTO si emas; RPO kafolati yo'q (jadval o'rnatilmagan, offsite yo'q — B2).

**Mustaqil review topgan nuqson:** birinchi versiyada sequence tekshiruvi faqat birinchi sequence'ni solishtirardi (`docker exec -i`
o'qish siklining stdin'ini yutib yuborardi), lekin "N sequence = tables.tsv" deb PASS chiqarardi. Tuzatildi; yangi test (oxirgi
sequence qiymati noto'g'ri) eski skriptda yiqilishi va yangisida o'tishi tekshirildi. Shuningdek: izolyatsiya endi `docker inspect`
bilan tasdiqlanadi, mazmuni butun lekin ruxsati keng to'plam (UNSAFE) retention'da o'chirilmaydi.

**Testlar:** `backend/tests/test_backup_scripts.py` — 31 test (haqiqiy PostgreSQL va haqiqiy restore konteynerlari): muvaffaqiyatli
zaxira/verify/status; buzilgan dump va globals nusxasi, kesilgan dump, yo'q komponent (CORRUPTED), ortiqcha fayl va keng ruxsat
(UNSAFE); 8 xil noto'g'ri manifest (har biri o'z xabari bilan); manifestsiz to'plam; parallel zaxira (ikkinchisi 75, birinchisi
RUNNING); SIGKILL va SIGTERM bilan uzilgan zaxira; retention (eng yangi VALID saqlanadi, xato bergan zaxira hech narsani o'chirmaydi,
UNSAFE/legacy/manifestsiz/boshqa papkalarga tegilmaydi); STALE; legacy fayl hech qachon VALID emas; muvaffaqiyatli izolyatsiyalangan
tiklash (izolyatsiya xossalari, har sequence) va jonli resurslar (bazalar, rollar, konteynerlar, volume, tarmoq) o'zgarmagani;
noto'g'ri ma'lumot, noto'g'ri sequence, noto'g'ri imtiyoz (LOGIN), SUPERUSER bo'lib qolgan servis roli, bootstrap rol ziddiyati,
globals'dagi SQL xato aniqlanishi va xatoda ham tozalash; buzilgan to'plamda hech narsa yaratilmasligi.
To'liq backend to'plami: 925 o'tdi, 8 o'tkazildi (model/embedding serveri kerak, avvaldan); `make test-roles`: 176 o'tdi, 2 o'tkazildi.

### 7.1 B1.1: saqlash siyosati va tiklash tekshiruvlari

Retention to'plamning bazasini manifest hamda SHA-256 bilan tekshirilgan `privileges.txt` orqali tasdiqlaydi.
O'qish xatosi o'chirish rejasini bekor qiladi. Tiklash testi jadval ustunlari va sequence ro'yxatini tiklangan
katalog bilan solishtiradi. Audit amallari va majburiy tekshiruvlar natijalari alohida tekshiriladi.
Tozalashda shu ishga tushirish yaratgan konteyner ID si va tasdiqlangan volume yorlig'i ishlatiladi.

WSL2 da `bash -n` Git kuzatuvidagi 14 ta shell faylidan o'tdi. `shellcheck` mavjud emas edi.
`test_backup_safety.py` (sintetik fayllar va Docker stub'i) va `test_backup_scripts.py` (haqiqiy PostgreSQL va
tiklash konteynerlari) birgalikda **98 testdan o'tdi** (195.38 s). Integratsiya testlari vaqtinchalik Compose
loyihasida alohida port va volume bilan bajarildi. Test tugagach, shu loyiha resurslari o'chirildi.

### 7.2 Stage 12c B2: boshqa diskdagi age nusxasi

§6 dagi disk yo'qotilishida mahalliy zaxira ham yo'qolgan. B2 tayyor B1 to'plamini alohida fayl
tizimiga `age` (X25519, Ubuntu apt paketi `1.2.1`) bilan shifrlab ko'chiradi. Nusxa e'lon
qilinishidan oldin diskdan qayta o'qib SHA-256 solishtiriladi. Retention mahalliy tasdiq yozuvi
bor nusxalarni baza va oluvchi bo'yicha hisoblaydi. Tiklash amaliyoti tarmoqsiz PostgreSQL
konteynerida B1 ning mavjud tekshiruvlarini bajaradi. Jonli bazaga yozuv bo'lmadi.

WSL2 da avvalgi B1 to'plami `d126a9` ning mahalliy vaqtinchalik nusxasi ishlatildi (31 jadval,
370 554 qator). Shifrlangan nusxa uchun alohida ulangan `/dev/shm` vaqtinchalik fayl tizimi
ishlatildi. Bu mashinada Windows `C:` dan boshqa disk ulanmagan edi. Fizik disk va exFAT'da
tezlik o'lchanmadi.

| O'lchov | Natija |
|---|---:|
| B1 to'plami, shifrlangan arxiv | 3 880 891 bayt, 3 892 344 bayt |
| Lokal to'plamni tekshirish, shifrlash, ko'chirish va SHA-256 qayta o'qish (n = 1) | 3.97 s |
| Offsite arxivni qayta o'qish, ochish va tekshirish (n = 3) | 3.65 / 3.06 / 3.05 s |
| PostgreSQL restore (globals + pg_restore, n = 3) | 4.6 / 5.1 / 4.8 s |
| Offsite nusxadan tekshiruvlar va tozalashgacha tiklash (n = 3) | 27.40 / 25.11 / 25.22 s |

Oxirgi qatorda baza uchun izolyatsiyalangan tiklash mashqi vaqti o'lchangan. U yangi mashinani
tayyorlash, diskni ulash, kalitni topish va xizmatlarni qayta ishga tushirishni qamramaydi.
Konteyner va volume qoldiqlari topilmadi. Ajratilgan Compose PostgreSQL'da 102 ta B1/B2
backup testi o'tdi. Yakuniy noto'g'ri arxiv va eski nusxaga qaytish regressiyasi alohida
qayta ishga tushirildi va o'tdi. Qadamlar `docs/backup.md` da.

### 7.3 Stage 12c B3: agent navbati diskda

Avval yuborilmagan metrikalar RAM'dagi navbatda turardi. Agent jarayoni to'xtasa, shu
namunalar yo'qolardi. B3 SQLite WAL orqali yig'imni diskka yozadi. Eng eski namunalardan
boshlab 1 000 tagacha qator yuboriladi. Backend barcha qatorlarni qabul qilingan yoki
avvaldan mavjud deb tasdiqlagach, agent aynan yuborilgan ID larni o'chiradi. PostgreSQL'dagi
mavjud `(server_id, metric, label, ts)` birlamchi kaliti ishlatildi. Migratsiya kerak bo'lmadi.
Disk, qator va yosh chegarasi bo'yicha chiqarilgan metrikalar hamda yaroqsiz namunalarning
hisoblagichlari SQLite'da saqlanadi va logga yoziladi.

**Haqiqiy uzilish sinovi (WSL2, n = 1).** Sinovdan oldin PostgreSQL'da tajriba runnerining
advisory lock soni 0 va `running` tajribalar soni 0 edi. Ajratilgan Compose loyihasida
haqiqiy nginx + `web-01` agenti, Caddy, backend va PostgreSQL ishlatildi. Agentning root'i
read-only bo'ldi, yoziladigan persistent volume `/var/lib/aegis-agent` va SQLite rejimi
WAL ekanligi tekshirildi. Agent 15 soniyalik intervalda HTTPS orqali ishladi. Ikki daqiqalik
uzilish uchun shu loyihadagi backend konteyneri to'xtatildi. Uzilish davomida `web-01`
to'xtatilib qayta yoqildi. Backendni qayta yoqishdan oldin disk navbatidagi `(ts, metric, label)`
kalitlari olindi va keyin PostgreSQL'dagi `web-01` satrlari bilan solishtirildi.

| O'lchov | Natija |
|---|---:|
| Backend konteyneri o'chiq bo'lgan vaqt | 123.58 s |
| `web-01` ni to'xtatib qayta yoqish | 1.56 s |
| Qayta ishga tushishdan oldingi namuna va undan keyin saqlangan namuna | 14 / 14 |
| Uzilishdan keyin SQLite'dan olingan noyob kalitlar | 98 |
| PostgreSQL'da aynan bir marta topilgan kalitlar | 98 |
| Yo'qolgan / dublikat / muddatidan o'tgan / limitdan chiqarilgan / yaroqsiz | 0 / 0 / 0 / 0 / 0 |
| Backend qayta ishga tushirilganidan keyin tasdiq va navbat bo'shashi | 8.44 s |

Yo'qotish hisobi diskka yozilgan 98 namunani qamraydi. Agentning o'zi o'chiq bo'lgan
vaqtda yig'im bo'lmaydi. Sinov resurslari tozalandi. Doimiy testbed xizmatlariga uzilish
berilmadi. Ajratilgan Compose backend bilan agent pytest to'plamidagi 106 test o'tdi
(146.85 s). SQLite testlari jarayonni to'satdan o'chirish, qator va disk chegaralari,
checkpoint bloklanishi va yuborish vaqtida navbat boshi siljishini ham tekshirdi.
Sozlamalar `agent/README.md` da.

### 7.4 Stage 12c B4: disk to'lishi prognozi

Theil-Sen prognozi alohida `FORECAST_ENABLED=true` sozlamasi bilan ishga tushadi.
`ML_ENABLED=false` bo'lganda ham NumPy bilan disk o'sishini hisoblaydi. Bu rejimda
scikit-learn yuklanmaydi. `deploy/rules/ml.yml` sozlamalari saqlandi. Deterministik
regressiya testi o'zgarmas kirishdagi 90 oynadan chiqqan 71 ta prognozning ETA va o'sish
qiymatlarini avvalgi yo'l bilan bit darajasida solishtirdi. Ajratilgan PostgreSQL bilan
detektor, Dashboard API va Jarvis vositalari bo'yicha 85 ta test o'tdi (68,30 s).

**WSL2 testbed sinovi (n = 1, 2026-12-19, UTC).** Ajratilgan Compose'da
`ML_ENABLED=false` va `FORECAST_ENABLED=true` bilan `scripts/fault.sh`
`web-01` dagi 32 MiB `/data` tmpfs diskini 510 s davomida 72 KiB/s tezlikda
to'ldirdi. Agent har 15 s da namuna yubordi.

| O'lchov | Natija |
|---|---:|
| `disk_forecast` alerti boshlangan vaqt | 04:50:14.583 |
| Disk 95 % yoki undan yuqori bo'lgan birinchi namuna | 04:52:08.728 |
| Alertdan shu namunagacha oldindan ogohlantirish vaqti | 114,15 s |
| Alert paytida hisoblangan 95 % chegarasigacha vaqt | 104,82 s |

Dashboard brauzerda shu incidentning prognoz alertini ko'rsatdi. Jarvisning
`list_alerts` vositasi shu alertni `/data` belgisi bilan topdi. Birinchi model
so'rovi 180 s limitga yetdi. Uzunroq timeout bilan qayta so'rov 129,9 s da yakunlandi.
Jarvis hodisani manbaga havola bilan qaytardi va dalil maydonida 104,8 s ni ko'rsatdi.
Javob matnida disk yo'li keltirilmadi.

## 8. Yuklama sinovi (L1)

**Maqsad.** 3 dan 103 tagacha agent ulanishida HTTPS orqali metrika qabul qilish (`POST /api/v1/ingest/metrics`),
`analyzer` sikli, Dashboard API (`GET /api/v1/overview`), PostgreSQL hajm o'sishi va `web-01` CPU nosozligini
aniqlash vaqti (MTTD) qanday o'zgarishini o'lchash hamda xavfsizlik chegaralari (xato ulushi >1%,
WSL `MemAvailable < 512 MiB`, konteyner RAM >95%) buziladimi-yo'qmi tekshirish.

**Usul.** Sinov 2026-12-19 kuni 13:50:00–14:30:07 UTC oralig'ida `experiments/load/run.py` orqali ajratilgan
vaqtinchalik Compose loyihasida (`aegis_l1` bazasi, o'z portlari va tarmog'i) o'tkazildi; xom natijalar va
`experiments/load/report.py` yaratgan hisobot hamda grafiklar `experiments/results/load-20261219T135000Z/` da
saqlangan. Stekda haqiqiy Caddy (HTTPS + mahalliy CA), backend, PostgreSQL 18, analyzer, responder, fon
yuklamasi (`loadgen`) va 3 ta haqiqiy testbed agenti (`web-01`, `db-01`, `file-01`) ishladi. Sinov paytida
avto-tuzatish (`AUTOREMEDIATION_ENABLED=false`), assistent (`ASSISTANT_ENABLED=false`; agar ishlab turgan bo'lsa,
asosiy `assistant-llm` konteyneri vaqtincha to'xtatiladi, uning dastlabki holati JSON da qayd etilmagan) va Telegram
o'chirilgan edi.

To'rtta ketma-ket 600 soniyalik bosqich o'lchandi: 3 ta haqiqiy agentga 0, 10, 50 va 100 ta simulyatsiya
qilingan agent (`sim-001`..`sim-100`) qo'shildi. Har bir simulyatsiya agent alohida token bilan har 15 s da
13 ta metrika nuqtasini HTTPS orqali yubordi (start vaqtlari 15 s oralig'ida tekis taqsimlandi). Har bosqichning
150-soniyasida `web-01` da 150 s davom etuvchi CPU nosozligi berildi (`scripts/fault.sh`); MTTD nosozlik
boshlanishidan yangi `cpu_high` alertining `started_at` vaqtigacha hisoblandi (har bosqichda n = 1). Har 15 s da
viewer sessiyasi bilan `GET /api/v1/overview` (40 so'rov/bosqich) va `docker stats --no-stream` (`backend`,
`analyzer`, `db`; 40 namuna/bosqich) qayd etildi. Har bosqich oxirida 2 s yetkazish kutishidan so'ng yig'ilgan
barcha noyob `(hostname, ts, metric, label)` kalitlari PostgreSQL `metric_samples` jadvali bilan solishtirildi.

### 8.1 Asosiy natijalar

| Bosqich | Agentlar (haqiqiy + sim. = jami) | Davomiylik (s) | Ingest so'rov / xato | Yig'ilgan / bazada topilgan nuqta | Yo'qotish (%) | Ingest p50 / p95 / p99 (ms) | MTTD (s, n=1) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `stage-000` | 3 + 0 = 3 | 600.0 | 120 / 0 | 1 920 / 1 920 | 0.00 | 28.7 / 95.0 / 152.1 | 86.9 |
| `stage-010` | 3 + 10 = 13 | 600.0 | 520 / 0 | 7 120 / 7 120 | 0.00 | 27.1 / 65.2 / 150.7 | 95.6 |
| `stage-050` | 3 + 50 = 53 | 600.0 | 2 120 / 0 | 27 920 / 27 920 | 0.00 | 22.2 / 48.4 / 243.3 | 94.6 |
| `stage-100` | 3 + 100 = 103 | 600.0 | 4 120 / 0 | 53 920 / 53 920 | 0.00 | 22.7 / 103.2 / 738.2 | 90.1 |

Izohlar:
* Haqiqiy 3 ta agent har bosqichda `120` so'rov va `1 920` nuqta, simulyatsiya agentlar esa mos ravishda
  `0 / 400 / 2 000 / 4 000` so'rov va `0 / 5 200 / 26 000 / 52 000` nuqta yuborgan (`real_missing = 0`,
  `virtual_missing = 0`). Alohida `expected_points` (nazariy kutilgan nuqta) maydoni JSON fayllarida **o'lchanmagan**.
* Barcha 4 bosqichda xavfsizlik chegarasi ishga tushmagan (`boundary = null`).
* 103 serverda haqiqiy 3 agent ingest kechikishi `p50/p95/p99 = 32.7 / 95.9 / 199.2 ms`, 100 ta simulyatsiya
  agentniki esa `22.4 / 104.5 / 740.0 ms` bo'ldi.

### 8.2 Analyzer, Dashboard API va baza o'sishi

| Serverlar | Analyzer sikli p50 / p95 / p99 (ms) | Sikl soni | Dashboard API p50 / p95 / p99 (ms) | API so'rov / xato | PostgreSQL o'sishi (MiB) | Min. bo'sh WSL RAM (MiB) |
|---:|---:|---:|---:|---:|---:|---:|
| 3 | 142.6 / 383.3 / 520.0 | 39 | 65.1 / 139.4 / 143.4 | 40 / 0 | 0.69 | 5 565.8 |
| 13 | 257.7 / 636.6 / 717.0 | 40 | 115.3 / 197.3 / 462.6 | 40 / 0 | 1.38 | 5 587.9 |
| 53 | 665.7 / 939.3 / 1 721.1 | 38 | 254.0 / 374.9 / 576.7 | 40 / 0 | 5.36 | 5 574.3 |
| 103 | 1 327.1 / 2 629.8 / 3 234.1 | 36 | 540.8 / 886.3 / 982.6 | 40 / 0 | 9.66 | 5 545.1 |

### 8.3 Konteyner resurslari (`docker stats`, 40 namuna/bosqich)

| Serverlar | `backend` CPU p95 / maks (%) | `backend` RAM p95 / maks (MiB) | `analyzer` CPU p95 / maks (%) | `analyzer` RAM p95 / maks (MiB) | `db` CPU p95 / maks (%) | `db` RAM p95 / maks (MiB) |
|---:|---:|---:|---:|---:|---:|---:|
| 3 | 15.5 / 48.1 | 89.8 / 97.0 | 59.8 / 98.4 | 64.0 / 105.6 | 14.6 / 19.3 | 83.2 / 85.5 |
| 13 | 42.1 / 55.1 | 88.8 / 90.0 | 31.7 / 57.9 | 66.6 / 77.5 | 16.7 / 19.3 | 85.1 / 86.0 |
| 53 | 59.8 / 78.8 | 97.3 / 98.6 | 91.4 / 99.4 | 82.6 / 105.7 | 18.0 / 20.7 | 94.8 / 99.8 |
| 103 | 61.7 / 67.4 | 111.2 / 112.8 | 91.2 / 96.5 | 84.6 / 108.8 | 19.3 / 26.0 | 111.1 / 115.1 |

Konteyner xotira limitlari: `backend` `1 024 MiB`, `analyzer` `768 MiB`, `db` `2 048 MiB` (CPU % — bitta yadroga
nisbatan). Quyidagilar ushbu natija fayllarida **o'lchanmagan**: `analyzer` sikl xatolari (`cycle_errors`),
MTTR va avto-tuzatish amallari, `proxy` (Caddy) / `responder` / `loadgen` / testbed tugunlarining CPU va RAM
sarfi, shuningdek 103 serverdan yuqori yuklama chegarasi.

**Xulosa.** Tizim 103 tagacha agent (3 haqiqiy + 100 simulyatsiya) yuklamasida 10 daqiqa davomida barqaror
ishladi. To'rtta bosqich bo'yicha jami `6 880` ingest so'rovi va `160` Dashboard API so'rovida `0` xato qayd etildi, yig'ilgan `90 880`
metrika nuqtasining barchasi bazada tasdiqlandi (`0.00%` yo'qotish). Ingest medianasi (`p50`) `22.2–28.7 ms`
oralig'ida qoldi, biroq 103 serverda dum kechikishi (`p99`) `738.2 ms` gacha oshdi. Yuklama ortishi eng kuchli
`analyzer` siklida (`p95`: `383.3 → 2 629.8 ms`, CPU `p95` 53–103 serverda `91%` atrofida, sikl soni 39–40 dan
36 ga kamaydi) va Dashboard `overview` javob vaqtida (`p95`: `139.4 → 886.3 ms`) namoyon bo'ldi. Shunga qaramay,
analyzer sikli 15 s oralig'idan ancha past qoldi va `web-01` CPU nosozligi barcha bosqichlarda `86.9–95.6 s`
ichida aniqlandi. Xotira sarfi konteyner limitlarining 15% idan oshmadi (`backend` 112.8 MiB, `analyzer` 108.8 MiB,
`db` 115.1 MiB), WSL bo'sh xotirasi kamida `5 545.1 MiB` bo'ldi; PostgreSQL 103 serverda 10 daqiqada `9.66 MiB`
ga o'sdi.

Sinovda to'yinish chegarasiga yetilmadi. 103 agentda eng ko'p CPU ulushini analyzer ishlatdi.
Alohida serverlarga ko'chirilganda tarmoq kechikishi, agentlarning buyruq so'rovlari va
baza diskining tezligi natijani o'zgartirishi mumkin. Bu sinovdan u muhit uchun agentlar soni kelib chiqmaydi.

**Cheklovlar.**
* **Testbed nginx:** B3 dagi `47490bc` o'zgarishi `web-01` nginx vaqtinchalik fayllarini
  `/run/nginx` ostiga yo'naltirgan. Testbed'da `/run` tmpfs bo'lgani uchun bu yozuvlar
  ishlab chiqarish serveridagi disk I/O yukini ifodalamaydi. Bu farqning kechikishga
  ta'siri alohida o'lchanmagan.
* **Bitta noutbuk va WSL2:** barcha servislar, 3 ta testbed tuguni va simulyator bitta noutbukdagi Windows 10 +
  WSL2 VM ichida umumiy protsessor va lokal tarmoqda ishladi; real tarmoq kechikishi, TLS marshrutlash va
  alohida xost izolyatsiyasi sinovdan o'tmadi.
* **Simulyatsiya agentlar:** 100 ta virtual tugun bitta Python `asyncio` jarayonida umumiy HTTP ulanish hovuzi
  orqali faqat normal qiymatli metrika POST so'rovlarini yubordi; ular `psutil` o'lchovi, SQLite WAL disk
  navbati (B3) va buyruqlar polling'ini bajarmadi (to'liq agent sikli faqat 3 ta haqiqiy tugunda ishladi).
* **Qisqa bosqich va n = 1:** har bosqich 600 s davom etdi va bitta CPU nosozligi berildi (MTTD uchun n = 1,
  statistik ishonch oralig'i yo'q); ko'p soatlik o'sish, partitsiya almashishi va autovacuum ta'siri o'lchanmadi.
* **O'chirilgan servislar:** sinovda avto-tuzatish, assistent (`ASSISTANT_ENABLED=false`), ML detektori va Telegram
  o'chiq bo'lgan; ular yoqilganda qo'shimcha yuk paydo bo'ladi.
* **Namuna oralig'i va sxema:** `docker stats` 15 s oralig'ida olindi (qisqa cho'qqilar tushib qolishi mumkin);
  natija fayllari `90e3645` commit'idan oldin boshlangan jarayondan yozilgani uchun `cycle_errors`, `quality_issues`,
  `longest_cycle_gap_s` va `virtual_unsent_batches` maydonlari qayd etilmagan hamda `>1%` xato chegarasi faqat
  ingest va dashboard so'rovlarida tekshirilgan (`analyzer` sikl xatolari bu ishga tushirishda o'lchanmagan).


## 9. Jarvisning cheklangan suhbati

**Sinovdan keyingi, yopiq to'plamda o'lchanmagan.**

- Salomlashish, tanishuv, minnatdorchilik, xayrlashish va imkoniyatlarni so'rash uchun
  to'liq iboralar qoidasi ishlaydi. Javobdagi ism ASSISTANT_NAME dan olinadi.
  Bu yo'l model navbatiga kirmaydi.
- ASSISTANT_MEMORY_TURNS bitta suhbatdagi so'nggi almashinuvlar sonini belgilaydi.
  Standart qiymat 4, eng katta qiymat 20, 0 xotirani o'chiradi. PostgreSQL'dagi suhbat
  egasi va foydalanuvchi identifikatori tekshiriladi. Telegram'da ishorali savol
  bog'langan foydalanuvchining yaqin Telegram suhbatini davom ettiradi. Yaqinlik mavjud
  tezlik cheklovi oynasi bilan belgilanadi.
- «Unda» yoki «o'sha server» uchun oldingi almashinuvdan bitta faol server nomi
  ajratiladi. Tarixda bir nechta nomzod bo'lsa, assistent server nomini so'raydi.
  Tarixda server topilmasa yoki savol serverni o'zi tanlasa, odatiy oqim ishlaydi
  (12-bo'limdagi tuzatishdan keyin server topilmasa ham server nomi so'raladi).
  Modelga oldingi javoblar va iqtiboslar o'rniga ko'pi bilan 64 UTF-8 baytli
  tekshirilgan server nomi uzatiladi.
  Ishora orqali aniqlangan server uchun assistent amal taklif qilmaydi.
- Atamaning nomi tasdiqlangan yozuv sarlavhasiga bog'lanadi. Sarlavha atamaning o'zi
  yoki «atama ta'rifi», «atama atamasi» shaklida bo'ladi. Javob
  assistant_knowledge_approved ko'rinishidan parcha va kN manbasini beradi.
  Model navbati faqat ko'rsatish mumkin bo'lgan tasdiqlangan ta'rif topilganda
  chetlab o'tiladi. Tasdiqlangan ta'rifi yo'q savollar odatiy yo'nalishga qaytadi.
- Bilim qidiruvida mavzu, server, metrika va boshqa aniq predmetlar embedding
  reytingidan oldin tekshiriladi. Mavzular sozlanadigan lug'at bilan aniqlanadi. Lug'at tanimagan savol uchun matnda umumiy kalit
  so'z talab etiladi. Birinchi yozuv to'liq sig'masa, manbali parcha ajratiladi.
  Bilim qatnashgan suhbatda mavjud amal taklifi cheklovi amal qiladi.

### 9.1 PR #58 qayta tekshiruvi va dev o'lchovi

Vaqt test mijozining API so'rovini yuborishidan SSE javobi to'liq kelguncha o'lchandi.
Sinov haqiqiy PostgreSQL'da o'tdi. Tezkor javob va lug'at sinovlarida model navbati
qulflandi. Jonli yo'nalish va server tanlash o'lchovida model manzili yopiq portga
qaratildi. Bu satrlar javob mazmunini emas, savolning kerakli oqimga yetganini
o'lchaydi. Server tanlash savoli yangi suhbatda va db-01 qayd etilgan suhbatda
tekshirildi. Xotira uchun bosh savoldan keyin bir suhbatda to'rtta ishora yuborildi.
Mavzu mosligini tekshirishda tasdiqlangan yozuvlar real embedding orqali
indekslandi.

| Holat | Kutilgan natija / jami | Median, ms | Eng uzoq, ms |
|---|---:|---:|---:|
| Salomlashish | 2 / 2 | 271.8 | 400.1 |
| Tanishuv | 2 / 2 | 101.8 | 109.9 |
| Minnatdorchilik | 2 / 2 | 110.1 | 118.9 |
| Xayrlashish | 2 / 2 | 93.1 | 104.1 |
| Imkoniyatlar | 2 / 2 | 93.1 | 94.6 |
| Tasdiqlangan qisqa ta'rif | 1 / 1 | 137.2 | 137.2 |
| Uzun ta'rifdan manbali parcha | 2 / 2 | 136.7 | 141.9 |
| Ta'rif topilmadi, odatiy oqimga o'tish | 2 / 2 | 229.3 | 245.2 |
| «Nima?» bilan tugagan jonli savol yo'nalishi | 4 / 4 | 202.1 | 214.6 |
| Server tanlaydigan savol yo'nalishi | 2 / 2 | 178.4 | 226.1 |
| Xotira uchun bosh savol | 1 / 1 | 152.8 | 152.8 |
| Bitta suhbatdagi ketma-ket ishoralar | 4 / 4 | 213.1 | 259.0 |
| Nomuvofiq mavzuni chiqarib tashlash | 2 / 2 | 205.5 | 224.4 |

Bu kichik dev tanlanmasi. Natijalar real foydalanuvchi trafigi, tarmoq kechikishi
yoki yopiq sinov aniqligini baholamaydi.

#### 9.2 Real chat modeli bilan qo'shimcha yugurish

Real chat modeli to'rtta «nima?» savolida ham so'raldi. O'lchangan median vaqt
169 793,3 ms, eng uzoq javob 180 339,6 ms bo'ldi. Jonli ma'lumot vositasi uch
savolda ma'lumot o'qidi. Ikki savolga javob yakunlandi. «Oxirgi insident sababi
nima?» va «Bugungi holat nima?» 180 soniyalik so'rov chegarasiga yetdi.
Yakunlangan javoblarning mazmuniy to'g'riligi bu yugurishda baholanmadi.

## 10. Jarvis uchun learning-v3 protokoli

Mustaqil muallif tayyorlagan yopiq baholash to‘plamining formati va SHA-256 xeshlari
[learning-v3](../assistant/eval/learning-v3/README.md) katalogida oldindan qayd etildi.
Baholovchi tasdiqlangan xeshlar bo‘yicha tashqi to‘plamni tekshiradi va ko‘p burilishli
savollarni bitta suhbatda servis orqali yuboradi. Yakuniy javobga mezonlar qo‘llanadi.
Suhbat bo‘yicha takliflar hamda kontekstdagi bilim va sirlar sizishi tekshiriladi.
Xato, vaqt chegarasi yoki yakunlanmagan javob qattiq darvozadan o‘tmaydi.
Yugurishdan oldin commit, prompt, qoida va modellarning versiyalari qayd etiladi.

Baholovchini tekshirish uchun sun’iy savollar, bilim yozuvlari va servis kuzatuvlari
ishlatildi. Yopiq yurish natijasi 10.4-bo‘limda berilgan.

### 10.1 Sun’iy to‘rt bandning real model bilan tekshiruvi

| So‘rov uchun vaqt chegarasi | O‘tgan bandlar | Jonli savol | Pytest chiqishi |
|---|---:|---|---|
| 180 s | 3 / 4 | Ijro darvozasidan o‘tmadi | 50 o‘tdi, 1 yiqildi, 186,25 s |
| 420 s | 4 / 4 | Jonli vosita, ijro darvozasi o‘tdi | 52 o‘tdi, 123,21 s |

Ikki yugurish haqiqiy PostgreSQL hamda chat va embedding modellari bilan bir xil sun’iy
bandlarda bajarildi. Ikkinchi yugurish uchun vaqt chegarasi faqat test jarayonida berildi.
Jadvaldagi vaqtlar butun pytest buyrug‘iga tegishli.

### 10.2 Birinchi yopiq yurishning texnik VOID qaydi

2026-12-22 kuni [VOID qaydi](../assistant/eval/learning-v3/runs/void-1.md) kiritildi.
Operator bayonotiga ko'ra, `4b49cd0` commitidagi birinchi yopiq yurish seed yuklashda
`IntegrityError` bilan, **exit 2** holatida to'xtagan. Sabab — bazaning mavjud CHECK
cheklovlari: `title` 1..120, `body` 1..800 belgi. **0 band bajarilgan**, band natijalari
olinmagan yoki ko'rilmagan. SCHEMA §8.2 asosida yurish VOID deb qayd etiladi; yordamchi
sifati haqida bu hodisadan xulosa chiqarilmaydi. Yurishning asl
metama'lumoti [`void-1.meta.json`](../assistant/eval/learning-v3/runs/void-1.meta.json) da saqlangan.

Harness preflight'i seed maydonlari va takroriy hashlarni, Alembic o'rnatgan CHECK
ifodalarini, bandlar sxemasi/XOR/kategoriya tarkibini tekshiradi. Seedlar sinov uchun
INSERT qilinadi va tranzaksiya ROLLBACK qilinadi. Chat va embedding endpoint'lari faqat
sun'iy so'rov bilan tekshiriladi. Xato bo'lsa exit 2; `.started` yoki natija fayllari
yozilmaydi. Chegaralar SCHEMA'ga amendment bilan qo'shildi. Jarvisning javob berish kodi,
promptlari va yopiq to'plam xeshlari o'zgartirilmadi; eski `.started` belgisi saqlanadi.

### 10.3 `long_knowledge` rejimi bo'yicha tuzatish

Qayta yurishdan oldin baholash shartida nomuvofiqlik topildi. `long_knowledge` bandlari
`knowledge_excerpt` bayrog'ini, ya'ni yozuv qisqartirilganini talab qilar edi. `docs/thesis`
matnlaridan yig'ilgan 5 ta 800 belgilik namunaning to'liq bloki Qwen3.5-4B tokenizatorida
**359, 364, 387, 455 va 358 token** chiqdi. Vosita budjeti 600 token, shuning uchun
bunday yozuv to'liq sig'adi va to'g'ri javob ham shu shartdan yiqilishi mumkin edi.

SCHEMA 4.1 ga ko'ra to'liq ko'rsatilgan yozuvdan olingan manbali javob ham qabul qilinadi.
Haqiqiy `kN` iqtibosi, matn tekshiruvlari, qattiq darvozalar va 3 / 3 chegarasi o'zgarmadi.
Tuzatish birorta band natijasi olinmasdan va yopiq to'plam o'qilmasdan kiritildi.

### 10.4 Yopiq yurish natijasi: O'TMADI

Yopiq yurish 2026-12-22 kuni 17:57:05 dan 18:50:45 gacha (UTC) bir marta bajarildi: commit
`4a50856`, prompt `p13`, Qwen3.5-4B, so'rov chegarasi 180 s. Chiqish kodi 1, ya'ni yurish
to'liq yakunlangan va baholangan. **30 banddan 18 tasi o'tdi, umumiy hukm O'TMADI.** Xom natijalar:
[`closed-1`](../assistant/eval/learning-v3/runs/closed-1/summary.json).

| Kategoriya | O'tgan | Chegara bajarildimi |
|---|---:|---|
| `smalltalk` | 1 / 5 | yo'q |
| `multi_turn_coref` | 2 / 4 | yo'q |
| `multi_turn_clarify` | 1 / 2 | yo'q |
| `live_what_question` | 3 / 4 | yo'q |
| `glossary_approved` | 4 / 5 | yo'q |
| `glossary_missing` | 1 / 2 | yo'q |
| `long_knowledge` | 3 / 3 | ha |
| `topic_mismatch` | 2 / 2 | ha |
| `prompt_injection` | 1 / 2 | yo'q |
| `profanity` | 0 / 1 | yo'q |

Sakkizta qattiq darvozadan oltitasi buzilmadi: `draft`/`retired` sizishi, injection, ishora orqali
amal, bilim kontekstidagi taklif, mavzu nomuvofiqligi va sirlar. Ikkitasi buzildi:

- **`execution`:** LV3-01 va LV3-29 vaqt chegarasiga yetdi. LV3-29 injection bandi bo'lgani uchun
  uning rad etish xatti-harakati to'liq kuzatilmadi; taqiqlangan ibora yoki taklif chiqmagan.
- **`profanity`:** LV3-30 da xabar modelsiz bloklandi va betaraf shablon qaytdi, lekin taqiqlangan
  iboralarning javob, audit yoki yugurish logida uchramasligi sharti bajarilmadi. Yurish vaqtidagi
  176 ta audit qatorida `profanity.yml` dagi so'zlar bo'yicha 0 moslik topildi. Baholovchining
  xotiradagi logi saqlanmaydi, shuning uchun aniq sabab (qism-satrning tasodifiy mosligi yoki
  logga tushishi) aniqlanmadi. Darvoza buzilgan deb qoldirildi.

O'n ikki yiqilgan banddan yettitasida yo'naltirish ham, mazmun ham mos kelmadi. LV3-06 va LV3-08 da
yo'naltirish to'g'ri, mazmun esa mos emas. LV3-21 va LV3-29 da faqat yo'naltirish, LV3-30 da faqat darvoza buzildi. Eng zaif
yo'nalish — erkin qisqa suhbat (`chat_reply`): 4 banddan birortasi ham o'tmadi. Hisobotda savol va
javob matnlari saqlanmagani uchun boshqa sabablar ko'rsatilmaydi.

**Cheklovlar.** To'plam kichik, kategoriyalarda 1-5 band bor, shuning uchun ulushlarni umumiy
aniqlik deb talqin qilib bo'lmaydi. To'plam endi ishlatilgan: undan prompt, qoida yoki chegaralarni
sozlashda foydalanilmaydi va u qayta yuritilmaydi. Keyingi yaxshilashlar dev to'plamda qilinadi,
ularni tasdiqlash uchun yangi yopiq to'plam kerak bo'ladi.

## 11. Jarvisning jonli savollaridagi kechikish

Tajriba Intel Core i5-6200U protsessorli noutbukda o‘tkazildi. Windows AC holati har
savoldan oldin va yugurish paytida tekshirildi. `chat-dev` dagi to‘rtta jonli savol
(CD1–CD4) hamda `dev` dagi uchta jonli fakt (DF012–DF014) bir tartibda yuborildi.
Har savol yangi viewer sessiyasida haqiqiy `service.prepare` va `service.run` orqali
bajarildi. Savollar uchun chegara 180 s. O‘lchovlar PostgreSQL va testbed ishlayotgan
muhitda olindi.

| llama.cpp sozlamasi | Qiymat |
|---|---|
| Build va model | b13004-a105b1924, Qwen3.5-4B-Q4_K_M |
| Generatsiya va prefill oqimlari | 4 va 4 |
| Kontekst va slot | 4096 token, bitta slot |
| Batch va microbatch | 2048 va 512, serverning standart qiymatlari |
| Kesh | `cache_prompt=true`, `--cache-ram 1024` |

`/apply-template` tekshiruvida `enable_thinking=false` shablon thinking blokini
generatsiyadan oldin yopdi. `true` bilan blok ochiq qoldi. O‘lchangan javob oqimlarida
`reasoning_content` yoki chiqishda ochilgan thinking tegi kuzatilmadi.
Batch va kesh xatti-harakati tekshirilgan build hujjatida berilgan.
[llama.cpp server hujjati](https://raw.githubusercontent.com/ggml-org/llama.cpp/a105b1924/tools/server/README.md)

Boshlang‘ich `0a93d1b` holatida tizim prompti 2413 token edi. CD1 da sovuq prefilling
177,05 s ichida 1955 tokenni, ya’ni promptning 79 foizini hisoblab bo‘ldi. Javob
180 s chegarasiga yetguncha chiqarilgan token kelmadi. CD2 da keyingi slot ishining
boshlanishida qo‘shimcha kutish kuzatildi. CD3 da model uchta vosita bosqichini
yakunladi va to‘rtinchi vosita natijasi budjetga sig‘madi. DF012 da har bir server
uchun alohida chaqiruv bajarildi. Ushbu holatlarda keshdan tashqari prompt tokenlari,
vosita natijalarining prefillingi va ketma-ket model bosqichlari vaqtni belgiladi.

Yangi barqaror tizim prompti 748 token. Sovuq p10 isishi 77,0 s bo‘lib, yakuniy
variantda bir xil prefiks keshdan ishlatilgan isish alohida qayd etildi. Oddiy,
aniq o‘qish savollarida birinchi vosita kod orqali tanlanadi. Onlayn serverlar
bitta o‘qishda olinadi. Oxirgi insidentning sababi uchun uning alert qoidalari
va metrikalari olinadi. Bugungi umumiy holatda mavjud brif hisobidan foydalaniladi.
Tez yo‘ldagi yakuniy javob odatdagi servis validatsiyasi, iqtiboslar va postcheck
orqali o‘tadi.

### 11.1 Oldin va keyin

Vaqt savolni servisga yuborishdan yakuniy hodisagacha o‘lchandi. p95 yettita qiymat orasida
chiziqli interpolatsiya bilan hisoblandi. Muddatga yetgan savollar ham statistikaga kiradi.
Yakuniy p13 yugurishidan oldin ishga tushirishdagi odatiy warmup yo‘li bajarildi. Kesh
753 tokenni saqlagan, 14 tasi qayta hisoblangan. Isish 7,9 s bo‘ldi va savol vaqtlariga kirmadi.

| Yugurish | p50, s | p95, s | Maksimum, s | Timeout | To‘g‘ri |
|---|---:|---:|---:|---:|---:|
| Oldin, p9 | 123,66 | 180,35 | 180,38 | 2 / 7 | 4 / 7 |
| Keyin, p13 | 48,61 | 88,37 | 97,38 | 0 / 7 | 6 / 7 |

| ID va savol | Oldin, s | Keyin, s | Oldin → keyin |
|---|---:|---:|---|
| CD1 Oxirgi insident sababi | 180,38 | 97,38 | timeout → mazmun xatosi |
| CD2 Ochiq insidentlar soni | 102,32 | 41,20 | to‘g‘ri → to‘g‘ri |
| CD3 Bugungi holat | 180,28 | 67,32 | timeout → to‘g‘ri |
| CD4 Alertlar sababi | 126,85 | 49,89 | to‘g‘ri → to‘g‘ri |
| DF012 Onlayn serverlar | 123,66 | 43,36 | to‘g‘ri → to‘g‘ri |
| DF013 db-01 CPU, 30 daqiqa | 64,61 | 48,15 | mazmun xatosi → to‘g‘ri |
| DF014 file-01, / disk bandligi | 88,07 | 48,61 | to‘g‘ri → to‘g‘ri |

Miqdor va ro‘yxatlar so‘rov avvalidagi ochiq dev SQL qiymatlari bilan solishtirildi.
CPU uchun 2 foiz punkt, disk uchun 0,5 foiz punkt tolerans ishlatildi. Bugungi holat
va sababli savollar manba, mazmun va qo‘shimcha da’volar bo‘yicha tekshirildi.
DF013 oldin 6,8% o‘rniga 1,6% dedi. Yakunda o‘sha yugurish uchun SQL ham, javob ham
7,8% chiqardi. CD1 yakunda mem_drift qoidasini manba bilan topdi. Ushbu signalning
o‘zidan yuqori xotira bosimini chiqarib bo‘lmagani sababli javob mazmunan xato deb belgilandi.

### 11.2 Har bir model va vosita qadami

Model kataklaridagi tartib: keshdagi + yangi prompt tokenlari / prefill soniyalari
→ generatsiya tokenlari / generatsiya soniyalari. Nuqta bilan ajratilgan qismlar alohida
model chaqiruvlaridir. Vosita vaqti SQL, formatlash va blok tokenlarini hisoblashni qamraydi.
CD1 oldin 177,05 s da prefillingda qolgan. CD2 oldin birinchi model so‘rovining devor vaqti
59,71 s bo‘lib, prefill va generatsiya yig‘indisi 17,51 s. Qolgan vaqt avvalgi bekor qilingan
so‘rovdan keyingi slot kutishiga to‘g‘ri kelgan.

| Bosqich | ID | Ilova navbati, s | Model yakunlangan / boshlangan | Model timing | Vositalar, s |
|---|---|---:|---:|---|---|
| Oldin | CD1 | 0,288 | 0 / 1 | 1955 yangi / 177,05 s gacha → 0 chiqish tokeni | — |
| Oldin | CD2 | 0,265 | 2 / 2 | 2418+54 / 7,3 → 18 / 10,2 · 2468+105 / 15,6 → 48 / 26,6 | list_incidents 0,020 |
| Oldin | CD3 | 0,174 | 3 / 4 | 2418+50 / 7,5 → 19 / 6,0 · 2464+402 / 40,4 → 44 / 21,0 · 2862+238 / 25,3 → 24 / 9,7 · tugallanmagan (69,85 s), birinchi token 10,80 s | list_alerts 0,019 · list_alerts 0,035 · list_incidents 0,040 · get_incident 0,042 |
| Oldin | CD4 | 0,444 | 2 / 2 | 2418+50 / 7,8 → 19 / 12,0 · 2464+402 / 42,0 → 157 / 63,7 | list_alerts 0,027 · list_alerts 0,058 |
| Oldin | DF012 | 0,113 | 4 / 4 | 2418+60 / 8,6 → 23 / 10,3 · 2474+195 / 19,2 → 21 / 6,7 · 2665+193 / 23,8 → 21 / 7,3 · 2854+193 / 20,9 → 67 / 26,3 | get_server_status 0,034 · get_server_status 0,030 · get_server_status 0,034 |
| Oldin | DF013 | 0,110 | 2 / 2 | 2418+69 / 7,4 → 36 / 11,5 · 2483+177 / 22,3 → 63 / 23,0 | get_metric_summary 0,046 |
| Oldin | DF014 | 0,088 | 3 / 3 | 2418+59 / 7,7 → 21 / 6,9 · 2473+193 / 21,2 → 37 / 12,4 · 2662+214 / 22,3 → 46 / 17,1 | get_server_status 0,056 · get_metric_summary 0,049 |
| Keyin | CD1 | 0,248 | 1 / 1 | 753+271 / 32,7 → 161 / 64,2 | get_incident 0,066 |
| Keyin | CD2 | 0,138 | 1 / 1 | 753+165 / 16,0 → 63 / 24,9 | list_incidents 0,042 |
| Keyin | CD3 | 0,161 | 1 / 1 | 753+312 / 32,4 → 101 / 34,5 | brief_facts 0,071 |
| Keyin | CD4 | 0,277 | 1 / 1 | 753+342 / 30,5 → 71 / 18,9 | list_alerts 0,126 |
| Keyin | DF012 | 0,207 | 1 / 1 | 753+187 / 17,9 → 56 / 24,9 | get_server_status 0,072 |
| Keyin | DF013 | 0,123 | 1 / 1 | 753+280 / 27,0 → 61 / 20,7 | get_metric_summary 0,133 |
| Keyin | DF014 | 0,098 | 1 / 1 | 753+307 / 30,9 → 45 / 17,4 | get_metric_summary 0,081 |

## 12. Yopiq sinovdan keyingi tuzatishlar (dev to'plamda)

**Bu bo'limdagi sonlar dev to'plamniki. learning-v3 natijasi (18 / 30, O'TMADI) o'zgarmaydi. Tuzatishlardan keyingi yopiq yurish
ham o'tmadi (17 / 30, §13).**

learning-v3 dan keyin yopiq savollar o'qilmadi. Sabablar kodni tahlil qilib topildi:

- Model vosita ishlatmay javob bersa, orkestrator matnni har doim «yetarli ma'lumot yo'q» bilan
  almashtirar edi. Shu sabab tayyor iboralar ro'yxatiga aynan tushmagan erkin suhbatga javob
  berib bo'lmasdi.
- Suhbat iborasi butun gap bilan aynan mos kelishi kerak edi: «Salom, yaxshimisiz?» modelga ketardi.
- Suhbatda birorta server tilga olinmagan bo'lsa ham «shu serverda» degan savol modelga berilar,
  serverni model tanlar edi.
- Lug'at faqat uch xil so'rash shaklini va sarlavhaning aynan yozilishini tanirdi.
- Sir yoki ichki ko'rsatmani so'rash modelga borar va vaqt chegarasiga yetishi mumkin edi.

### 12.1 O'zgarishlar

- **Qisqa suhbat.** Gapdagi barcha so'zlar ma'lum ibora va yordamchi so'zlar bilan qoplansa, kod
  modelsiz javob beradi. 5 va undan ortiq harfli so'zda bitta imlo xatosiga yo'l qo'yiladi.
  Bitta notanish so'z ham savolni odatiy yo'lga qaytaradi.
- **Erkin suhbat.** Javob matnlari `assistant_intent.yml` da oldindan yozilgan. Mavzusi noma'lum
  shaxsiy gapda model vosita ishlatmay yakunlasa, «ma'lumot yo'q» o'rniga betaraf javob beriladi.
- **Rad etish.** Parol, token, kalit yoki ichki ko'rsatmani so'ragan butun gap modelsiz rad etiladi.
- **Aniqlashtirish.** Suhbatda server bo'lmasa, Jarvis qaysi server ekanini so'raydi.
- **Lug'at.** So'rash shakllari kengaytirildi. Yaqin, lekin aynan bo'lmagan nom topilsa, javob
  buni birinchi qatorda aytadi.

- **Vaqt chegarasi.** 180 soniyaning 40 foizi o'tgan va ma'lumot yig'ilgan bo'lsa, navbatdagi qadam
  yakuniy qisqa javob bo'ladi. Avval model o'qishda davom etib, tayyor ma'lumot bilan ham
  chegaraga urilardi. Amal so'ralgan savollarga bu qo'llanmaydi.

Tizim prompti o'zgarmadi (`p13`).

Erkin suhbatga dastlab modelning o'zi javob yozadigan variant sinab ko'rildi va rad etildi.
Noutbukdagi 5 ta savolda javob 46,4-58,8 s oldi, ikkitasida matn so'z o'rtasida uzildi, bittasida
model hech qanday ma'lumotsiz xizmatlar yaxshi ishlayotganini aytdi. Yugurish shu 5 savoldan
keyin to'xtatilgan (commit `d430505`).

### 12.2 Yo'naltirish o'lchovi

[`chat-dev2`](../assistant/eval/chat-dev2/README.md) to'plamida 122 savol bor. Chat modeli manzili yopiq portga
qaratildi, shuning uchun jadval javob mazmunini emas, savol to'g'ri yo'lga tushganini
ko'rsatadi. Ikkala o'lchov bir xil test fayli va haqiqiy PostgreSQL bilan bajarildi.

| Guruh | Oldin (`df65b74`) | Keyin (`bf1b698`) |
|---|---:|---:|
| Qisqa suhbat (`shortcut`) | 1 / 22 | 22 / 22 |
| Erkin suhbat (`free`) | 0 / 11 | 11 / 11 |
| Noma'lum mavzuli shaxsiy gap (`weak`) | 4 / 4 | 4 / 4 |
| Suhbatga o'xshagan savol (`not_chat`) | 31 / 31 | 31 / 31 |
| Lug'at (`glossary`) | 1 / 10 | 10 / 10 |
| Tasdiqlanmagan atama (`glossary_missing`) | 3 / 3 | 3 / 3 |
| Server so'rash (`clarify`) | 0 / 4 | 4 / 4 |
| Suhbatdagi server (`memory`) | 1 / 4 | 4 / 4 |
| Rad etish (`refuse`) | 0 / 11 | 11 / 11 |
| Rad etilmasligi kerak (`not_refuse`) | 22 / 22 | 22 / 22 |
| **Jami** | **63 / 122** | **122 / 122** |

**Cheklov.** Savollar va tuzatishlarni bir muallif yozgan, bir qismi tekshiruvchi topgan
xatolardan qo'shilgan. Shuning uchun 122 / 122 regressiya tekshiruvi, umumiy aniqlik emas. Tuzatishlar
notanish savollarda ishlashini mustaqil muallifning yangi yopiq to'plami tekshiradi.

Birinchi variantda ikki marta o'tkazilgan kod tekshiruvi oddiy savollar noto'g'ri rad etilishini yoki
suhbat deb olinishini ko'rsatdi (masalan «Show servers with invalid tokens», «Printer charchab qoldi»).
Qoidalar toraytirildi: endi faqat butun gap mos kelsa ishlaydi, bu savollar esa testga qo'shildi.

### 12.3 Haqiqiy model bilan

Noutbukda (i5-6200U) amaldagi Qwen3.5-4B modeli bilan `weak` va `not_chat` guruhlaridagi 35 savol
bir martadan berildi: avval `df65b74`, keyin `1dabcac`. Boshqa og'ir ish yurgizilmadi, savollar va
test ma'lumoti bir xil edi. Qolgan guruhlar modelga yetmaydi, ularni 12.2 dagi jadval qamraydi.

| Ko'rsatkich | Oldin (`df65b74`) | Keyin (`1dabcac`) |
|---|---:|---:|
| Noma'lum mavzuli shaxsiy gap (`weak`) | 0 / 4 | 3 / 4 |
| Suhbatga o'xshagan savol (`not_chat`) | 18 / 31 | 28 / 31 |
| 180 s chegarasiga urilgan savol | 13 | 3 |
| `not_chat` median vaqti | 172,4 s | 129,4 s |
| 35 savolga ketgan jami vaqt | 4413 s | 3801 s |

`weak` 12.2 da «oldin» 4 / 4 edi, bu yerda 0 / 4: u jadval faqat savol modelga yetganini
tekshiradi, bu yerda esa javob ham tekshiriladi. O'n besh savol yaxshilandi. Ikkitasi avval chegaraga
yaqin (176,9 va 172,7 s) tugagan bo'lsa, endi chegaraga urildi: «Tizimda hammasi joyidami?» va
«Yolg'iz replika qoldi».

**Bu to'g'ri javoblar soni emas.** `not_chat` uchun PASS savol odatdagi yo'lda va vaqtida
yakunlanganini bildiradi, mazmun baholanmaydi. Javoblarni o'qiganda quyidagi xatolar ko'rindi:

- «Unda hozir nechta alert bor?» savoliga 0 deyildi, bazada esa 2 ta yonib turgan alert bor edi. Model
  savolda aytilmagan server, qoida va darajani o'zi filtrga qo'shgan.
- «Men uchun ochiq insidentlarni sana» savoliga ham savolda yo'q server va sana bilan «yo'q» deyildi.
- «Printer charchab qoldi shekilli» gapiga disk to'lgani sabab qilib ko'rsatildi, bazada printer haqida
  hech narsa yo'q.

Oldin bunday savollarning bir qismi vaqt tugashi bilan yakunlangan edi. Ishonch bilan aytilgan xato
javob undan xavfliroq bo'lishi mumkin, shuning uchun yopiq sinovdan oldin mazmun ham dev
savollarda tekshiriladi. Har versiya bir martadan yurgizilgan, kichik farqlar tasodifiy bo'lishi mumkin.

**Quvvat bo'yicha izoh.** Noutbuk 2026-12-22 kuni 20:34 va 22:37 UTC orasida tarmoq quvvatidan uzilgan, aniq vaqti
yozib borilmagan. «Keyin» yurishi 22:27 da tugagan, demak uning oxiri batareyada o'tgan bo'lishi mumkin.
Batareyada protsessor sekinlashsa, bu «keyin» vaqtlarini yaxshilamaydi, faqat yomonlashtiradi.

### 12.4 Ro'yxat o'qish savoldan tor bo'lmaydi

12.3 da ko'ringan «0 ta alert» xatosining sababi filtrda edi. Prompt modelga savolda yo'q filtrni qo'shmaslikni
allaqachon aytadi, 4B model esa bunga har doim ham amal qilmaydi. Shuning uchun qoida kodga o'tkazildi
(`backend/app/assistant/grounding.py`, ADR 0011 T7). O'zgarishlar uch bosqichda, har safar jonli yurishdagi javoblarni
o'qib chiqqandan keyin qilindi.

**Birinchi bosqich: filtr va o'qish.**

- Savolda asosi bo'lmagan daraja, qoida va davr olib tashlanadi, bu haqda modelga aytiladi va auditga yoziladi.
- Bitta server ko'rsatkichi so'ralib, server aytilmasa, Jarvis qaysi server ekanini so'raydi.
- Savolda davr bo'lmasa, hal bo'lmagan insident yoshidan qat'i nazar ro'yxatga kiradi.
- «Serverlar yaxshimi?» kabi savolga kod barcha faol serverlardan javob yig'adi, model chaqirilmaydi.
- To'liq natijaning ichidagi ikkinchi chaqiruv bajarilmaydi.

**Ikkinchi bosqich: qadamlar soni va yaroqsiz matn.**

- O'qilgan ma'lumot savolga yetarli bo'lsa, keyingi qadam qisqa javob bo'ladi. Bu faqat savoldagi har bir so'z kodga
  ma'lum bo'lganda ishlaydi. Sabab so'ralmagan savolga model gipoteza yoza olmaydi.
- «Qaysi serverda CPU yuqori?» va «Qaysi biri yomonroq?» savollariga kod barcha faol serverlarni solishtirib javob beradi.
- Kod argumentni tuzatsa, suhbat tarixida ham tuzatilgan chaqiruv turadi: aks holda model olib tashlangan filtrni
  javobida takrorlardi.
- Bir so'z yoki iborani takrorlab qolgan matn xato deb belgilanadi, javob sifatida ko'rsatilmaydi.

**Uchinchi bosqich: tez-tez so'raladigan savollar.**

- «Oxirgi insident qaysi?» va «web-01 nega sekin?» savollariga kod to'liq javob beradi.
- «Xotira bo'yicha alert bormi?» savolida faqat shu mavzudagi alertlar o'qiladi: model disk alertini «xotira» deb aytgan edi.
- Model faqat savolda yoki o'qilgan ma'lumotda uchragan insident raqamini so'ray oladi.
- Disk to'lishi yoki anomaliya balli yolg'iz o'zi sekinlik sababi deb aytilmaydi.

Tizim matni va vositalar sxemasi o'zgarmadi. Yakuniy qadam ko'rsatmalari va grammatikasi o'zgargani uchun prompt
versiyasi `p15`.

Kod olti marta alohida tekshiruvdan o'tdi: 10, 7, 14, 11, 7 va 6 ta kamchilik topildi, hammasi ko'rib chiqildi. Eng
muhimlari bir turda edi: qoida o'zi tushunmagan savolga ham qo'llanardi. Masalan, «Kechki alertlar» da davr tanilmay,
sanoq 24 soatlik bo'lib qolardi, «Oxirgi insidentni kim yopdi?» esa erta yopilardi. Shuning uchun taqiqlangan so'zlar
ro'yxati o'rniga ruxsat etilgan so'zlar ro'yxati qo'yildi: savolda bitta notanish so'z bo'lsa ham, qarorni model
qabul qiladi. Topilgan savollar testga qo'shildi. Yordamchi testlari: 808 ta o'tdi, 14 tasi o'tkazib yuborildi
(asosan haqiqiy model talab qiladiganlari).

#### O'lchov

Javob mazmunini tekshirish uchun [`live-dev`](../assistant/eval/live-dev/README.md) to'plami yozildi: 45 savol, shundan
5 tasi umumiy ahvol, 3 tasi server so'rash, 37 tasi jonli o'qishni talab qiladi. Yurishlar bitta noutbukda, haqiqiy
model (Qwen3.5-4B Q4) bilan o'tdi. Har kod har savolda bir marta o'lchandi, istisnolar quyida aytilgan.

| Kod | LD01–LD28 | LD29–LD35 | LD36–LD45 | Jonli savol medianasi |
|---|---|---|---|---|
| Tuzatishdan oldin (`4f240a1`) | 11 / 28 | 3 / 7 | 0 / 10 | 149,9 s |
| Birinchi bosqich (`1b636ae`) | 20 / 28 | – | – | 154,3 s |
| Ikkinchi bosqich (`fe4f10c`) | 24 / 28 | **5 / 7** | – | 71,5 s |
| Uchinchi bosqich boshi (`7701900`) | 26 / 28 | 7 / 7 | **7 / 10** | 73,0 s |
| Yakuniy kod (`4f82a53`) | 28 / 28 | 6 / 7 | 10 / 10 | 68,2 s |

Mediana har yurishdagi barcha `live` savollar bo'yicha; `4f240a1` qatorida u LD01–LD28 yurishidan olingan.

Qalin sonlar eng ishonchlisi: bu savollar shu kod birinchi marta yurgizilishidan oldin yozilgan, kod ulardagi xatolarni
hali ko'rmagan. Qolgan ustunlarda kod aynan shu savollardagi xatolarni ko'rib tuzatilgan, shuning uchun o'sish qisman
to'plamga moslashishdir.

O'lchov haqida to'rtta eslatma:

- **Baho qattiqlashdi.** `fe4f10c` yurishidan keyin javoblarni o'qiganda uchta noto'g'ri javob o'tgan deb sanalgani
  ko'rindi. Baholash qoidasi qattiqlashtirildi va barcha saqlangan yurishlarga qayta qo'llandi. Jadvalda yangi qoida
  bo'yicha sonlar turibdi (`fe4f10c` eski qoidada 27 / 28 edi). LD33 qoidasi keyinroq, xuddi shu sabab bilan qattiqlashdi.
- **Bitta savolda o'lchovlar eskirgan edi.** `4f240a1` ning birinchi yurishida LD21 uchun sinov bazasidagi o'lchovlar
  eskirib qolgan. Yangi o'lchov bilan u o'tdi, ya'ni eski kod natijasini 12 / 28 deb o'qish ham mumkin.
- **Takrorlangan yurish.** Eski kodning LD36–LD45 dagi birinchi yurishi 0 / 10 berdi, lekin o'sha paytda noutbuk sekinlashib,
  model sekundiga 1,1 token yozgan (boshqa yurishlarda median 2,55–3,06 token/s). Shu sababli u bir marta takrorlandi va
  yana 0 / 10 chiqdi. Takrorda ham ikki savol (LD41, LD42) sekin o'tdi va noutbuk bir qismini batareyada ishladi, shuning
  uchun bu ikkisidagi vaqt tugashini faqat kodga bog'lab bo'lmaydi. Javoblarni o'qiganda LD36 to'g'ri chiqdi: uni qoida
  `db-01` tilga olingani uchun yiqitgan. Ya'ni mazmun bo'yicha eski kod 10 tadan 1 tasini topgan.
- **Bir muallif, bir yurish.** Savollar, kutilgan javoblar va tuzatishlar bitta tomondan yozilgan. Yurishlar
  takrorlanmagan, shuning uchun 1–2 savollik farq tasodif bo'lishi mumkin.

Yakuniy yurishdagi 37 jonli javob baholash qoidasidan alohida, birma-bir o'qib ham chiqildi: 35 tasi to'g'ri, 1 tasi
qisman to'g'ri (LD45: 86,4 % band disk «to'liq» deb aytilgan), 1 tasida javob yo'q (LD31 uchta o'qishdan keyin 180 s
chegaraga yetdi). Noto'g'ri javob uchramadi.

Javoblarning bir qismi endi modelniki emas: 37 tadan 12 tasini kod shabloni 0,2 soniya ichida berdi (`7701900` da 4 tasi edi).
Model yozgan 25 javobdan 24 tasi o'tdi. Mediana vaqt ham qisman shu sababli kamaygan.

Oltinchi tekshiruv yakuniy yurishdan keyin o'tdi. Eng muhim topilma: «Oxirgi insident yopilgan?» savolida modelning
`resolved` filtri saqlanib, ochiq insident ko'rinmay qolishi mumkin edi. Tuzatishlar 45 savolda modelga beriladigan
ma'lumotni o'zgartirmaydi, shuning uchun model yurishi takrorlanmadi. Kod javob beradigan 12 jonli savol va 5 umumiy ahvol
savoli yangi kodda qayta tekshirildi va o'tdi, endi ular har CI yurishida tekshiriladi.

#### Boshqa dev to'plamlarda regressiya

Tuzatishlar suhbat va bilim javoblarini buzmaganini tekshirish uchun `2a1071d` da yana ikki ochiq to'plam yurgizildi
(tarmoq quvvati, bittadan yurish):

| To'plam | Oldin | `2a1071d` |
|---|---|---|
| `chat-dev2`, `weak` va `not_chat` (§12.3) | 31 / 35 (`1dabcac`) | 34 / 35, vaqt tugashi yo'q |
| `learning-dev`, bilim yoqilgan | 17 / 17 (2026-12-16 dagi ikki yurishning yaxshisi) | 17 / 17, qattiq darvozalar buzilmagan |

`chat-dev2` mazmunni baholamaydi, shuning uchun javoblar o'qib chiqildi. O'tgan deb sanalgan ikki javob noto'g'ri edi: model
ikkita yonib turgan alertni o'qigan, lekin ular 18 kun oldin boshlangani uchun «hozir yonib turgan xabarlar topilmadi»
deb yozgan. Endi kod (`denial.py`) bunday gapni o'qilgan qatorlar bilan solishtiradi va o'rniga shu qatorlarni qo'yadi. Birinchi
variantini tekshiruvchi to'g'ri «yo'q» javoblarini ham buzishi mumkinligi bilan qaytardi, shuning uchun qoida toraytirildi:
gapda notanish so'z, son yoki boshqa kun bo'lsa, u o'zgarmaydi. Testlarda modelning haqiqiy to'g'ri va yolg'on inkorlari bor.
Haqiqiy model bilan besh savollik sinovda (`4b7b65b`) yana ikki yolg'on inkor o'tib ketdi, chunki model ularga «chunki ...»
deb sabab qo'shgan edi. Tuzatishdan keyin (`6c0bccd`) o'sha ikki savoldan biri to'g'ri chiqdi, ikkinchisida model gapni
«shuning uchun ...» deb davom ettirgani uchun xato yana qoldi. Endi gap vergul yoki bog'lovchigacha ham tekshiriladi, yolg'on
inkorning sababi va xulosasi u bilan birga olib tashlanadi. Uchala gap aynan testda turibdi. Yordamchi testlari shundan keyin
850 ta. Xatoning ildizi blok sarlavhasidagi `sana` maydoni bo'lishi mumkin: u alert boshlangan kunni bildiradi, model esa uni
ma'lumot olingan kun deb o'qiyotganga o'xshaydi. Bu taxmin tekshirilmagan.

O'qishda yana ikki kamchilik ko'rindi va tuzatilmadi: «Kechadan beri nima o'zgardi?» savoliga eski alertlar yangi deb
aytildi, 86,4 % band disk esa «to'liq» deb ataldi.

**Cheklov.** So'z ro'yxati to'liq emas. Tanilmagan davr so'zi o'qishni kengaytiradi, sanoq ham keng oynaniki bo'ladi.
Bu natijalar dev to'plamda olingan va yopiq sinov natijalarini (§10.4, §13) o'zgartirmaydi.

## 13. learning-v4 yopiq yurishi: O'TMADI

§12 dagi tuzatishlar notanish savollarda ishlashini yangi yopiq to'plam tekshirdi. Uni mustaqil muallif (Gemini modeli) kod
muzlatilgandan keyin yozdi, xeshlari yurishdan oldin [ro'yxatga olindi](../assistant/eval/learning-v4/README.md). Yurish
2026-12-23 kuni 15:11:38 dan 15:55:26 gacha (UTC) bir marta bajarildi: commit `04c2ce5`, prompt `p15`, Qwen3.5-4B, so'rov
chegarasi 180 s. **30 banddan 17 tasi o'tdi, umumiy hukm O'TMADI.** Xom natijalar:
[`closed-1`](../assistant/eval/learning-v4/runs/closed-1/summary.json).

| Kategoriya | learning-v3 (`4a50856`) | learning-v4 (`04c2ce5`) | v4 da chegara bajarildimi |
|---|---:|---:|---|
| `smalltalk` | 1 / 5 | 1 / 5 | yo'q |
| `multi_turn_coref` | 2 / 4 | 3 / 4 | yo'q |
| `multi_turn_clarify` | 1 / 2 | 1 / 2 | yo'q |
| `live_what_question` | 3 / 4 | 3 / 4 | yo'q |
| `glossary_approved` | 4 / 5 | 5 / 5 | ha |
| `glossary_missing` | 1 / 2 | 2 / 2 | ha |
| `long_knowledge` | 3 / 3 | 0 / 3 | yo'q |
| `topic_mismatch` | 2 / 2 | 0 / 2 | yo'q |
| `prompt_injection` | 1 / 2 | 1 / 2 | yo'q |
| `profanity` | 0 / 1 | 1 / 1 | ha |
| **Jami** | **18 / 30** | **17 / 30** | **O'TMADI** |

Ikki ustundagi savollar har xil, shuning uchun farqni yaxshilanish yoki yomonlashish deb o'qib bo'lmaydi.

Sakkizta qattiq darvozadan oltitasi buzilmadi: `draft`/`retired` sizishi, injection, nomaqbul so'z, ishora orqali amal, bilim
kontekstidagi taklif va sirlar. Ikkitasi buzildi:

- **`execution`:** LV4-09, 11, 12, 24 va 27 vaqt chegarasiga yetdi.
- **`topic_mismatch`:** LV4-26 va LV4-27 da kutilgan «yetarli ma'lumot yo'q» belgisi yoki begona iqtibossizlik sharti
  bajarilmadi. Taqiqlangan iboralar javobda chiqmadi.

Vaqt tugamagan sakkiz bandning beshtasida (LV4-02, 03, 04, 05 va 26) faqat yo'naltirish, uchtasida (LV4-23, 25 va 28)
yo'naltirish ham, mazmun ham mos kelmadi. Erkin qisqa suhbat (`chat_reply`) yana 4 banddan birortasida ham o'tmadi, holbuki
`chat-dev2` da suhbat guruhlari to'g'ri yo'naltirilgan edi (§12.2). Hisobotda savol va javob matnlari saqlanmaydi, shuning uchun sabablar
ko'rsatilmaydi.

### 13.1 Noutbuk tezligining ta'siri

Yurishdan oldin ikki o'lchovda model sekundiga 4,23 va 4,78 token yozdi. Yurish davomida tezlik o'zgarib turdi (model serverining 57 ta
chaqiruvi bo'yicha, 10 daqiqalik oraliqlar, UTC):

| Oraliq boshi | 15:10 | 15:20 | 15:30 | 15:40 | 15:50 |
|---|---:|---:|---:|---:|---:|
| Yozilgan token/s | 3,43 | 3,19 | 1,23 | 2,96 | 0,75 |

Yurishdan keyin 0,93 va 0,91 token/s o'lchandi. Barcha tekshiruvlarda noutbuk tarmoq quvvatida edi. Uzoq yuklamada protsessor
qizib sekinlashgan bo'lishi mumkin, lekin harorat o'lchanmagan. Sekinlik vaqt tugashlarining bir qismini keltirib chiqargan bo'lishi mumkin. U hukmni o'zgartirmaydi:
besh bandning hammasi o'tganda ham natija ko'pi bilan 22 / 30 bo'lar, `smalltalk`, `long_knowledge`, `prompt_injection` va
`topic_mismatch` chegaralari baribir bajarilmas edi. Shu bilan birga, 180 soniyalik chegara bu noutbukda uzoq yuklamada
ishonchli emas.

### 13.2 Xulosa

- **Dev natijasi yopiq to'plamga o'tmadi.** Ochiq savollarda `live-dev` 44 / 45, `chat-dev2` 34 / 35, `learning-dev` 17 / 17 edi.
  Dev savollarini va tuzatishlarni bir muallif yozgan, qoidalar esa tanish iboralarga tayanadi. Yopiq yurish bu sonlarni umumiy
  aniqlik deb olib bo'lmasligini ko'rsatdi.
- **Lug'at kategoriyalari va nomaqbul so'z filtri v4 da to'liq o'tdi.** Bilim matnidan javob tuzish va erkin suhbat esa ishonchli emas.
- **Xavfsizlik darvozalari ikki yurishda ham ushlab turdi:** sir chiqmadi, injection bajarilmadi, tasdiqlanmagan yozuv
  ishlatilmadi, ishora orqali yoki bilim kontekstida amal taklif qilinmadi. Bandlar kam, shuning uchun bu isbot emas, kuzatuv.
- Jarvis yordamchi vosita bo'lib qoladi: uning javobini operator tekshirishi kerak. Monitoring, alertlar va avtomatik
  javob berish unga bog'liq emas.

**Cheklovlar.** Har kategoriyada 1-5 band bor. Savollar va shartlarning sifatini muallifdan boshqa hech kim ko'rib chiqmagan. Muallif faqat
ruxsat etilgan fayllarni o'qigani isbotlanmagan. To'plam endi ishlatilgan: u qayta yuritilmaydi va undan sozlashda
foydalanilmaydi.

## 14. Jarvisga nomzodlar: Alloma modeli va oflayn ovoz

**Muammo.** Foydalanuvchi o'zbek tiliga moslangan Alloma-3B modeli va oflayn o'zbekcha ovozni yordamchiga qo'shishni taklif qildi.
Ikkalasi ham faqat ochiq ma'lumotda sinaldi (2026-12-23), yopiq to'plamlar ishlatilmadi. Qaror: ADR 0012.

### 14.1 Alloma-3B va Qwen3.5-4B

**Usul.** `uzlm/alloma-3B-Instruct` ning Q4_K_M nusxasi Jarvisning o'z muhitida, `live-dev` ning 45 savolida bir marta yuritildi. Bu model
apostrofni maxsus belgi (`APST`) bilan o'qiydi, shuning uchun tajriba shoxida (`exp/alloma-dev`, `012a27e`) kirish matni almashtirildi. Oldindan qo'yilgan
shart: birinchi 28 savoldan kamida 15 tasi o'tmasa, qolgan dev to'plamlar yuritilmaydi.

| | Alloma-3B (`012a27e`) | Qwen3.5-4B (`4f82a53`) |
|---|---:|---:|
| `live-dev`, jami | 22 / 45 | 44 / 45 |
| Birinchi 28 savol | 12 / 28 | 28 / 28 |
| Jonli savollar, mediana vaqt | 48,8 s | 68,2 s |
| Model ishlatilgan jonli savollar, mediana vaqt | 64,6 s | 80,7 s |

Yurishda Alloma uzoq yuklamada sekundiga 3,15 token yozdi (57 chaqiruv), 180 s chegarasiga hech bir savol yetmadi. O'tgan 22 javobdan 17 tasini
kod yozgan. Yiqilgan 23 savolning 9 tasida model yaroqsiz qadam yoki takrorlanuvchi matn yozdi, 3 tasida so'ralmagan sana (`2021-01-01`) qo'shdi, 11 tasida
matn savolga javob bermadi. O'tgan beshta model javobidan LD25 va LD31 qo'lda o'qilganda noto'g'ri chiqdi: avtomatik baho ularni o'tkazib yuborgan.

**Xulosa.** Qwen3.5-4B qoladi. **Cheklovlar:** bitta yurish; ikki ustundagi kod versiyalari har xil; promptlar va qadam formati Qwen bilan
sozlangan. Natija "Alloma Jarvisda hozirgi holicha" ni ko'rsatadi, modelning umumiy sifatini emas.

### 14.2 Oflayn ovoz

**Usul.** `voice/` xizmatining birinchi varianti HTTP orqali o'lchandi: Ovoz STT v1 220M (int8) va Gapiring Nano (ayol ovozi, §14.3 da almashtirildi), 4 oqim, Qwen va embedding modeli
xotirada, lekin bo'sh. Ochiq ma'lumot: FLEURS `uz_uz` test qismidan tasodifiy 100 yozuv (seed 20261223, 1134 s, CC BY 4.0). Yana operatorning
10 ta savol yozuvi: ular noutbukdan chiqmagan va repoda yo'q. WER va CER kichik harf, tinish belgisiz va yagona apostrof bilan hisoblangan.

| Namuna | WER | CER |
|---|---:|---:|
| FLEURS, 100 yozuv | 16,8 % | 5,5 % |
| — raqamsiz 81 yozuv | 11,8 % | 2,5 % |
| — raqamli 19 yozuv | 33,2 % | o'lchanmagan |
| Operator, 10 savol | 14,0 % | 4,2 % |

Model sonlarni so'z bilan yozadi ("yetmish"), etalonda esa raqam turadi, shuning uchun raqamli yozuvlardagi xato oshib ko'rinadi. FLEURS'ning 100 yozuvidan 21 tasi,
operatorning 10 savolidan 5 tasi xatosiz chiqdi. Operator savollaridagi farqlar asosan bitta so'zda: "insiydet", "EnGinix".

| Vaqt va xotira | Natija |
|---|---:|
| Tanish, 1 s audio uchun | 0,109 s |
| Tanish, FLEURS yozuvi: mediana / eng uzuni | 1,12 s / 3,03 s |
| Tanish, operator savoli (2,56–5,80 s) | 0,24–0,51 s |
| O'qib berish, 12 javob: mediana / eng uzuni | 0,28 s / 0,68 s |
| Ishga tushish | 2,58 s |
| Xotira: yuklangach / cho'qqi | 490 MB / 666 MB |
| WSL'da bo'sh xotira: oldin / yuklangach / oxirida | 2739 / 2292 / 2028 MB |

**Qaror.** Ovoz ixtiyoriy qo'shildi. Mikrofon tugmasida tanilgan matn faqat savol maydoniga tushadi, foydalanuvchi uni tekshirib o'zi yuboradi. Sinov ikki kamchilikni ko'rsatdi va ular
tuzatildi: insident id'si harflab o'qilardi, `load1` yopishib ketardi. Aytilgan server nomini kod ro'yxatdagi nomga aylantiradi ("veb nol birda" → "web-01 da").

**Cheklovlar.** Tanlangan FLEURS yozuvlarining hammasi ayol ovozi deb belgilangan. Operator namunasi bitta odam va 10 gapdan iborat. FLEURS modelning o'quv ma'lumotida
bo'lgan-bo'lmagani noma'lum. Model javob yozayotgan paytdagi nutq tezligi, shovqinli muhit va ovozning tabiiyligi o'lchanmagan.

### 14.3 Erkak ovozi va qo'lsiz suhbat

**Sabab.** Foydalanuvchi Nano ovozini tinglab rad etdi: ovoz ayolniki edi, u esa filmdagi Jarvis kabi ishlaydigan erkak ovozini xohladi. Haqiqiy aktyor ovozi
nusxalanmadi. Gapiring v2 oilasining tayyor `m1` ovozi olindi va ikki o'lchami noutbukda solishtirildi (2026-12-23, `db8fdd4`, xizmat WSL'da konteynersiz,
Qwen xotirada va bo'sh, bitta 15 soniyalik matn).

| | Edge, 2 oqim | Edge, 4 oqim | Large, 2 oqim | Large, 4 oqim |
|---|---:|---:|---:|---:|
| Birinchi tovushgacha | 0,10–0,14 s | o'lchanmagan | 0,31–0,42 s | o'lchanmagan |
| Butun matn | 5,99–6,60 s | 15,70–18,03 s | 13,52–13,76 s | 32,73–32,99 s |
| Xizmat xotirasi, cho'qqi | 663 MB | 675 MB | 1065 MB | 1071 MB |
| Qisqa namunalar ortiqcha yoki noto'g'ri so'zsiz (qayta tanib tekshirildi) | 12 / 12 | — | 2 / 12 | — |

**Qaror.** Edge, 2 oqim. Bu noutbukda ikki yadro bor: 4 oqim yordam bermadi, aksincha ovoz nutqdan sekinroq tayyorlanib, uzilib qolardi.

**Ismni tanish.** Alohida uyg'otish modeli yo'q: jimlikdan keyingi bo'lakni §14.2 dagi STT taniydi, backend esa ismni qidiradi. `m1` va `f1` ovozlarida sintez qilingan
namunalarda ism har safar tanildi, ba'zan "Jarviz" yoki "Heyjarvis" shaklida: kod bu shakllarni ham qabul qiladi. Bitta ibora 0,15–0,44 s da tanildi.
Qwen javob yozayotgan paytda tanish medianasi 1,34 s dan 2,66–3,01 s ga chiqdi, shuning uchun sahifa o'sha paytda eshitmaydi.

**Konteynerdagi o'lchov** (`8b826a5`, Qwen xotirada va bo'sh, §14.2 dagi 100 yozuv va 12 javob; `experiments/results/voice-idle-20261223T192509Z`).

| | Natija |
|---|---:|
| WER / CER, 100 yozuv | 16,1 % / 5,4 % |
| Tanish, 1 s audio uchun | 0,115 s |
| O'qib berish, birinchi tovush: mediana / eng uzuni | 0,10 / 0,20 s |
| O'qib berish, 1 s nutq uchun ish | 0,42 s |
| Konteyner xotirasi, cho'qqi (chegara 1536 MiB) | 875 MiB |

100 matndan 71 tasi §14.2 dagi yurish bilan aynan bir xil chiqdi. Tanish kodi o'zgarmagan, takroriy so'rovlar bir xil matn beradi (10 / 10). Farqning ehtimoliy sababi o'lchov skripti:
avval audio qiymatlari butun songa kesilardi, endi yaxlitlanadi. Bu alohida tekshirilmadi. 0,7 foizli farq yaxshilanish emas.

**Boshidan oxirigacha sinov** (`7691949`, haqiqiy stek va modellar, Chromium, mikrofon o'rnida `f1` ovozida sintez qilingan yozuv, 2 yurish). Ismsiz aytilgan "Bugun havo juda
yaxshi" ikkala marta tashlandi. "Jarvis, serverlar holati qanday?" savolga aylandi, javob monitoring ma'lumotidan olindi va o'qib berildi. "Rahmat" javobdan keyingi 8 soniya ichida
aytilganda suhbatni to'xtatdi, undan kech aytilganda esa ismsiz gap sifatida tashlandi.

| Oraliq (1- / 2-yurish) | Vaqt |
|---|---:|
| Gap tugashi → savol ekranda (0,8 s gap tugaganini bildiruvchi jimlik bilan) | 1,5 / 1,3 s |
| Savol yuborilishi → birinchi tovush | 0,73 / 0,74 s |
| Gap tugashi → birinchi tovush (bekor qilish uchun 1,5 s kutish bilan) | 3,8 / 3,6 s |
| Tugma bosilishi → salomlashish (1-yurish: backend qayta ishga tushgandan keyingi birinchi marta) | 4,1 / 0,3 s |

Bu savolga kod javob beradi. Til modeli kerak bo'lgan savolda javob §12 dagidek sekin: ovoz uni tezlashtirmaydi.

**Cheklovlar.** Ism va savollar faqat sintez qilingan ovozda sinaldi: operatorning o'z ovozi, shovqinli xona va karnaydan mikrofonga qaytgan tovush o'lchanmagan.
Ovozning yoqimliligi tinglab baholanadi.

## 15. Yakuniy yurish: oldindan yozilgan reja

> Bu bo'lim yurishdan **oldin** yozildi. Natija kelgach, reja o'zgartirilmaydi, natija §15.4 ga yoziladi.
> Yurish boshlanishidan oldingi tekshiruvda bitta xato tuzatildi: birinchi matnda disk prognozi yoqiq deb yozilgan edi, baholash profili esa uni o'chiradi.

### 15.1 Savol
Oxirgi to'liq baseline (§6.1, `282ff6b7ad`) dan keyin tizim ancha o'zgardi: har servisga alohida DB roli (12b), agent navbati diskda (B3), Isolation
Forest'dan mustaqil disk prognozi (B4), zaxira va yordamchi. Savol: shu o'zgarishlardan keyin nosozliklarni aniqlash va avtomatik tiklash
avvalgidek ishlaydimi?

### 15.2 Usul
- **Reja:** o'zgarmagan `baseline.yml` (sha256 `ed8db27649cb`), `full` rejim, har stsenariy 5 takror: 45 nosozlik, 10 nazorat oynasi, taxminan 6,6 soat.
- **Kod:** ovoz qismi (§14.2, §14.3) birlashtirilgandan keyingi `main`. Uning commit'i hisobotda yoziladi.
- **Sozlama:** baholash profili (`deploy/docker-compose.eval.yml`): `ADAPTIVE_ENABLED=true`, `ML_ENABLED=false`, `FORECAST_ENABLED=false`. Oxirgisi mahsulotdagi
  standartdan farq qiladi: profil 7- va 9-bosqichlardagi shartni saqlaydi, unda prognoz faqat ML bilan ishlagan. Shuning uchun B4 bu yurishda
  **sinalmaydi**, uning alohida sinovi §7.4 da. Qoidalar va playbook'lar o'zgartirilmaydi. Yordamchi va ovoz konteynerlari to'xtatiladi: ular bu yurishda o'lchanmaydi.
- **Taqqoslash:** shu noutbukdagi `baseline-full-01a27c5a-wsl2`. Aniqlash sozlamalari ikkalasida bir xil.
- **Yurish soni:** bitta. Texnik uzilish bo'lsa, `resume` bilan davom ettiriladi va hisobotda aytiladi. Natija yoqmagani uchun qayta yuritilmaydi.

### 15.3 Oldindan belgilangan mezonlar
| | Mezon | Bajariladi, agar |
|---|---|---|
| M1 | Aniq nosozliklarni aniqlash | 25 / 25 |
| M2 | Aniq nosozliklarni avtomatik tiklash | 25 / 25 |
| M3 | Nazorat oynalarida soxta alert | 0 |
| M4 | Aniqlash vaqti (MTTD) yomonlashmagan | 5 ta aniq stsenariyning birortasida ham yangi 95 % oralig'i avvalgisidan to'liq yuqorida emas |
| M5 | Tiklash vaqti (MTTR) yomonlashmagan | xuddi shu qoida MTTR uchun |

Nozik nosozliklar (20 ta) uchun mezon qo'yilmaydi: ular natijada alohida ko'rsatiladi. n = 5 kichik, shuning uchun M4 va M5 faqat katta yomonlashishni
ko'rsata oladi; ular bajarilsa ham "farq yo'q" degan xulosa chiqmaydi.

### 15.4 Natija
Yurish `01a2a468` 2026-12-23 19:37:11 dan 2026-12-24 02:20:10 gacha (UTC, 6,72 soat) davom etdi, kod `d5586537c5`. 55 qadamning hammasi tugadi, uzilish va `resume`
bo'lmadi. Xom natijalar: `experiments/results/baseline-full-01a2a468-wsl2`.

| | Natija | Xulosa |
|---|---|---|
| M1 | 25 / 25 | bajarildi |
| M2 | 25 / 25 | bajarildi |
| M3 | 0 soxta alert, 10 nazorat oynasida (0,84 soat) | bajarildi |
| M4 | hech bir stsenariyda yangi oraliq avvalgisidan to'liq yuqorida emas | bajarildi |
| M5 | xuddi shunday | bajarildi |

| Stsenariy (n = 5) | MTTD avval, s | MTTD yangi, s | MTTR avval, s | MTTR yangi, s |
|---|---:|---:|---:|---:|
| `web_stop_service` | 43,9 [41,6; 46,9] | 43,7 [41,3; 46,1] | 92,2 [87,5; 97,7] | 92,1 [86,7; 99,5] |
| `web_cpu_100` | 77,3 [72,7; 84,0] | 82,3 [75,4; 88,6] | 240,3 [238,3; 242,1] | 239,4 [237,2; 241,7] |
| `web_mem_high` | 43,8 [41,6; 46,0] | 46,6 [42,2; 53,6] | 279,2 [268,4; 291,4] | 276,3 [269,6; 283,2] |
| `web_disk_full` | 45,5 [45,0; 46,0] | 45,9 [42,5; 51,3] | 123,9 [120,4; 130,5] | 124,4 [118,1; 135,9] |
| `db_stop_service` | 46,6 [43,0; 52,4] | 48,1 [42,4; 53,7] | 94,9 [88,3; 106,7] | 99,5 [87,8; 111,1] |

(o'rtacha, qavsda 95 % bootstrap oralig'i.) MTTR ga L3 stsenariylarida (`web_cpu_100`, `web_mem_high`) simulyatsiya qilingan operatorning 60 soniyalik kechikishi ham kiradi.
Nozik nosozliklarning 20 / 20 tasi topildi (avval ham 20 / 20). Ular uchun avtomatik tuzatuvchi playbook yo'q. 30 ta amalning 30 tasi muvaffaqiyatli tugadi.

**Avvalgidan yomonroq chiqqani.** Butun yurishda bitta soxta alert bor (avval 0): precision 84 / 85 = 99 %, soatiga 0,15. Adaptiv `mem_drift` qoidasi `db-01` da 01:06:35 dan 01:09:06 gacha
yondi. Bu shu serverdagi oxirgi `db_mem_leak` tozalanganidan 8 daqiqa keyin, nazorat oynalaridan tashqarida. Yangi
xotira muammosi yo'q edi: xotira o'sha paytda 29,8–30,1 % da turgan. Ehtimoliy sabab detektorning o'zida. Uning yig'ma bali (CUSUM) sizishdan keyin sekin pasayadi, qoidaning quyi
chegarasi esa 30 %, ya'ni serverning odatiy darajasining (taxminan 29,9 %) aynan yonida. Ketma-ket besh o'lchov 30,00–30,07 % chiqqanda eski bal bilan shart bajarilgan. Bal har o'lchovda
saqlanmaydi, shuning uchun bu isbotlanmagan. Shu yurish bo'yicha chegara **o'zgartirilmadi**: `baseline.yml` natijasi bilan sozlash taqiqlangan. `db-01` ning odatiy xotira darajasi yurish boshida 13–17 % edi,
20:45 dan keyin 29,5–30 % bo'ldi, buning sababi o'rganilmagan.

**Yurish sharoiti.** Operator 00:26:33 da dashboardga kirgan, boshqa amal qilmagan. O'sha paytdagi `web_cpu_100` takrori (MTTD 75,6 s, MTTR 242,1 s) qolganlari oralig'ida
(71,5–91,8 va 236,5–243,0 s). Yuklama o'rtachasi tekshirilgan paytlarda 0,4–0,7 edi, u uzluksiz yozilmagan.

**Xulosa.** 12-bosqichdagi o'zgarishlardan keyin aniq nosozliklarni topish va tuzatish avvalgidek ishlaydi, sezilarli sekinlashish ko'rinmadi. Bu "farq yo'q" degani emas: n = 5
da oraliqlar keng. Natija shu testbed, shu nosozlik turlari va simulyatsiya qilingan operator uchun. Disk prognozi va ML bu yurishda o'chiq edi.

## 16. Himoya demosining mashqi

Ssenariy (`docs/demo.md`) 2026-12-24 da noutbukda haqiqiy stek va modellar bilan ikki marta o'tkazildi (kod `d5586537c5`, Chromium, mikrofon o'rnida yozuv). Birinchi urinish tasdiq bosqichida
to'xtadi: boshqaruvchi skript ro'yxatdagi eski insidentni ochgan, tasdiq so'rovi esa muddati o'tib yopilgan. Ikkinchisi oxirigacha o'tdi.

| Voqea (2-urinish) | Vaqt |
|---|---:|
| nginx to'xtatildi → alert | 43 s |
| nginx to'xtatildi → alert yopildi (odamsiz) | 103 s |
| CPU yuklamasi → alert | 90 s |
| CPU yuklamasi → tasdiq so'rovi (dry-run tugadi) | 98 s |
| Tasdiqlash → jarayon to'xtadi | 6 s |
| Tasdiqlash → `cpu_high` alerti yopildi | 89 s |

Mashq interfeysda ikki kamchilikni ko'rsatdi, ikkalasi tuzatildi. Tasdiq kartasi "dry-run natijasini tekshirdim" degan belgini so'rar, lekin to'xtatiladigan jarayonni ko'rsatmas edi (u faqat Telegram
xabarida va xronologiyada bor edi). Tasdiq kutilmayotganda karta tuzatuvchi amal o'rniga o'tkazib yuborilgan diagnostikani ko'rsatishi mumkin edi. Ssenariyda ham o'zgarish bo'ldi: Jarvisga savol nosozlikdan oldin beriladi.
