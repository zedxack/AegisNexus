# Zaxira nusxa va tiklash (Stage 12a; yaxlitlik va izolyatsiyalangan tiklash — Stage 12c B1)

Zaxiraga olinadigan yagona holat — PostgreSQL bazasi (metrikalar, ogohlantirishlar, insidentlar, amallar, audit, foydalanuvchilar,
yordamchi suhbatlari va bilimlari) va klaster rollari. Konfiguratsiya (`deploy/`, `.env`), sertifikatlar (`deploy/certs/`) va modellar
bazada emas va **zaxiraga kirmaydi**: `.env` ni alohida, xavfsiz joyda saqlang.

## Buyruqlar
| Buyruq | Nima qiladi | Chiqish kodi |
|---|---|---|
| `make backup` | Bitta to'liq, tekshirilgan **zaxira to'plami** yaratadi: `BACKUP_DIR/aegis-<id>/` (standart `backups/`). Keyin retention. | 0 OK, 1 xato, 2 sozlama xato, 75 boshqa zaxira ishlayapti |
| `make backup-verify [BACKUP_SET=<id yoki papka>]` | To'plamni bazaga tegmasdan tekshiradi: manifest, fayllar ro'yxati, hajm, SHA-256, ruxsatlar, ichki moslik; dump mundarijasini tarmoqsiz bir martalik konteynerda `pg_restore --list` bilan o'qiydi. Standart: eng yangi to'plam. | 0 tasdiqlandi, 1 buzilgan/kesilgan/yo'q/nomuvofiq, 3 zaxira yo'q, 4 eski (legacy) format |
| `make backup-status` | `BACKUP_DIR` holati, faqat fayllarni o'qiydi (bazaga ham, konteynerga ham tegmaydi). | 0 VALID, 3 NO_BACKUP, 4 STALE, 5 CORRUPTED, 6 INCOMPLETE, 7 LEGACY_UNVERIFIED, 8 UNSAFE |
| `make restore-test [BACKUP_SET=...]` | Tasdiqlangan to'plamni **jonli stekdan butunlay ajratilgan** bir martalik PostgreSQL konteyneriga tiklaydi, ma'lumot, egalik, ACL va rollarni manifest bilan solishtiradi, konteyner va volume'ni o'chiradi. Standart: eng yangi VALID to'plam. | 0 hammasi o'tdi, 1 tekshiruv/qadam xato, 3 zaxira yo'q, 4 tasdiqlanmagan yoki legacy |

Sozlamalar (`.env` yoki muhit): `BACKUP_DIR`, `BACKUP_KEEP_DAYS` (14), `BACKUP_KEEP_MIN` (3), `BACKUP_MAX_AGE_HOURS` (26),
`RESTORE_TEST_MEMORY` (768m), `RESTORE_TEST_CPUS` (2), `RESTORE_TEST_TIMEOUT` (180 s). `BACKUP_DATABASE` faqat testlar uchun
(standart: db konteynerining `POSTGRES_DB`).

Fayllarda parol xeshlari (`users`, rollar) bor: `backups/` `.gitignore` da, uni hech qachon commit qilmang va shifrlanmagan holda
boshqa mashinaga nusxalamang.

## Format (`aegis-backup/1`)
Bitta zaxira = bitta papka `BACKUP_DIR/aegis-<id>/`, `<id>` = `YYYYMMDDTHHMMSSZ-<6 hex>` (UTC vaqt + tasodifiy qism: bir soniyada
ikki zaxira ham farq qiladi). Papka `700`, fayllar `600` (tekshiruv `400` ni ham qabul qiladi).

| Fayl | Mazmun |
|---|---|
| `aegis-<id>.dump` | `pg_dump -Fc` (12a bilan **bir xil format**) |
| `aegis-globals-<id>.sql` | `pg_dumpall --globals-only` (rollar, atributlar, parol xeshlari) |
| `tables.tsv` | har jadval (partitsiyalar alohida): `table⇥<schema.nom>⇥<qatorlar>⇥<SHA-256>⇥<ustunlar>`; SHA-256 — dump'dan qayta o'qilgan COPY qatorlari **saralangandan** keyingi xesh; har sequence: `sequence⇥<nom>⇥<last_value>⇥<is_called>` |
| `privileges.txt` | egalik / ACL / rol "barmoq izi" (`scripts/sql/backup-fingerprint.sql`): rollar (LOGIN/NOLOGIN, SUPERUSER, …, `rolconfig`), a'zoliklar, baza egasi va baza ACL'i, sxema, har relation (egasi, turi, partitsiya ota-onasi, ACL), ustun ACL'lari, constraint'lar, funksiyalar (SECURITY DEFINER, `proconfig`, ACL), trigger'lar, foydalanuvchi turlari/domenlar (egasi, ACL), default ACL. Qamrab olinmaydi: til (language), FDW, publication, event trigger, large object (sxemada yo'q). Sir yo'q: `pg_roles` parolni ko'rsatmaydi |
| `MANIFEST` | `kalit=qiymat` qatorlari (pastda) |

`MANIFEST` kalitlari (har biri aynan bir marta; birinchi qator `format=aegis-backup/1`): `id`, `created_utc`, `database`,
`git_commit`, `git_dirty` (`true`/`false`/`unknown`), `postgres_version`, `postgres_version_num`, `postgres_image` (jonli db
konteynerining aniq image id'si), `alembic_revision`, `timezone`, `service_roles`, `assistant_role`, `table_count`, `row_count`,
`sequence_count`, `dump_seconds`, va to'rtta `file=<nom> <bayt> <sha256>` qatori (dump, globals, `tables.tsv`, `privileges.txt`).

### Zaxira qanday yoziladi
1. `BACKUP_DIR/.backup.lock` ga `flock -n`: bir papkada bir vaqtda faqat bitta zaxira (ikkinchisi darhol 75 bilan chiqadi).
2. Oldingi uzilgan zaxiradan qolgan `.tmp-aegis-*` papkalar (va ularning `.pid` fayllari) o'chiriladi (qulf bizda: ularga hech kim
   yozmayapti). Ishlayotgan zaxiraning PID i to'plam **yonida** (`.tmp-aegis-<id>.pid`) turadi: `backup-status` uni nashrgacha
   RUNNING deb ko'radi.
3. Hamma narsa `BACKUP_DIR/.tmp-aegis-<id>/` ga yoziladi: barmoq izi → dump → globals → barmoq izi yana. Ikki barmoq izi farq qilsa
   (dump paytida migratsiya yoki partitsiya yaratildi) zaxira **rad etiladi**: barmoq izi dump bilan bir snapshot'da emas, shuning
   uchun ular bitta holatni tasvirlashi shu yo'l bilan tekshiriladi (dump paytida o'zgarib, yana avvalgi holiga qaytgan o'zgarishni
   bu ushlamaydi). Avtomatik qayta urinish yo'q: bunday tasodif (masalan, tungi partitsiya yaratish) bo'lsa zaxira xato bilan tugaydi
   va keyingi ishga tushirishda olinadi.
4. Dump **to'liq** qayta o'qiladi (`pg_restore --data-only`): har jadval uchun qator soni va SHA-256; mundarijadagi har `TABLE DATA`
   o'qilgan bo'lishi shart. Bu nafaqat mundarijani, balki ma'lumot qismidagi kesilishni ham ushlaydi.
5. `MANIFEST` oxirida yoziladi, fayllar `fsync` qilinadi, to'plam o'z tekshiruvidan (`check_set`) o'tadi, va faqat shundan keyin
   **bitta atomar `rename`** bilan `aegis-<id>/` nomini oladi. Xato, `Ctrl-C`/SIGTERM (trap vaqtinchalik papkani o'chiradi) yoki
   SIGKILL/elektr uzilishi (vaqtinchalik papka qoladi, `backup-status` uni INCOMPLETE deydi, keyingi `make backup` o'chiradi) —
   hech qaysi holatda yarim zaxira `aegis-<id>/` ko'rinishida paydo bo'lmaydi.

### Retention
Faqat yangi to'plam muvaffaqiyatli e'lon qilingandan keyin ishlaydi (xato bergan zaxira hech narsani o'chirmaydi). Eng yangi
`BACKUP_KEEP_MIN` ta **VALID** to'plam yoshidan qat'i nazar saqlanadi; qolgan to'plamlar (VALID yoki CORRUPTED) `id` dagi vaqtdan
hisoblab `BACKUP_KEEP_DAYS` kundan eski bo'lsa o'chiriladi — CORRUPTED faqat **mazmuni** buzilgan bo'lsa (fayl yo'q, hajm, SHA-256,
manifest). Mazmuni butun, lekin ruxsati keng yoki ortiqcha fayli bor to'plam (UNSAFE: masalan, nusxalashda rejim o'zgargan) o'chirilmaydi,
faqat xabar beriladi. Manifestsiz papkalar, eski formatdagi fayllar va boshqa har qanday narsa
(masalan, `safety-*` papkalar) **hech qachon** avtomatik o'chirilmaydi. Yosh fayl `mtime` idan emas, `id` dan olinadi (nusxalash
vaqtni o'zgartirmaydi).

## Tekshirish va holat
`backup-verify` va `backup-status` dagi holatlar:

| Holat | Ma'nosi |
|---|---|
| VALID | manifest to'g'ri, 4 fayl bor, hajm va SHA-256 mos, ruxsatlar `600`, ortiqcha fayl yo'q, `tables.tsv` manifest bilan mos |
| STALE | eng yangi VALID to'plam `BACKUP_MAX_AGE_HOURS` dan eski (zaxira ishlamay qolgan) |
| CORRUPTED | manifest bor, lekin biror fayl yo'q / kesilgan / o'zgargan, manifest buzilgan yoki ichki nomuvofiqlik bor |
| UNSAFE | mazmun butun (SHA-256 mos), lekin ruxsat `600`/`400` emas yoki papkada ortiqcha fayl bor: VALID emas, lekin retention uni o'chirmaydi |
| INCOMPLETE | manifestsiz papka yoki uzilgan zaxira qoldig'i (eng yangi yozuv bo'lgani uchun eskiroq VALID to'plam bo'lsa ham umumiy holat INCOMPLETE bo'ladi, keyingi `make backup` uni tozalaguncha; ro'yxatda VALID to'plam ham ko'rinadi) |
| RUNNING | hozir yozilayotgan zaxira (umumiy holatga ta'sir qilmaydi) |
| LEGACY_UNVERIFIED | 12a formatidagi `aegis-<sana>.dump` (+ globals): manifest yo'q, yaxlitligi **noma'lum**; hech qachon VALID deb ko'rsatilmaydi |
| NO_BACKUP | hech narsa yo'q |

**Muhim cheklov:** SHA-256 tasodifiy buzilish, kesilish va yo'qolishni aniqlaydi, lekin **autentifikatsiya emas**: papkaga yoza
oladigan odam faylni ham, manifestni ham qayta yozishi mumkin. Imzo (masalan, kalit bilan HMAC yoki offsite nusxa bilan solishtirish)
bu bosqichda yo'q.

## Izolyatsiyalangan tiklash testi (`make restore-test`)
1. **Avval tekshiruv:** `backup-verify` o'tmasa hech narsa yaratilmaydi (chiqish 4).
2. **Ajratilgan muhit:** to'plamdagi PostgreSQL image (`postgres_image`; hech narsa yuklab olinmaydi, `--pull never`). U lokal bo'lmasa —
   jonli db image'i yoki `postgres:<major>` (faqat **bir xil major** versiya); natija qatorida `= the backup's` yoki `DIFFERS from the
   backup's …` deb ochiq yoziladi. Konteyner:
   yangi nomli volume va konteyner `aegis-restore-<id>-<tasodifiy>` (`label aegis.restore-test=1`), `--network none` (port ham, compose
   tarmog'i ham yo'q), read-only root, `--cap-drop ALL`, `no-new-privileges`, 999:999 foydalanuvchi, `--memory 768m --cpus 2
   --pids-limit 256`. Haqiqiy sozlamalar `docker inspect` dan o'qib chiqariladi (`restore-test: isolation network=none ports=0
   readonly_root=true …`) va mos bo'lmasa test to'xtaydi. Jonli db konteyneriga faqat `docker inspect` (image id) qilinadi; jonli
   bazaga hech qanday ulanish yo'q.
3. **Bootstrap ziddiyati:** globals fayli manbaning superuser'ini (`CREATE ROLE aegis`) yaratadi, shuning uchun bir martalik klaster
   boshqa nomli superuser `aegis_restore_bootstrap` bilan ishga tushiriladi (globals'da shu nom bo'lsa test rad etadi).
4. **Tiklash:** globals `psql -v ON_ERROR_STOP=1` bilan (har qanday SQL xato = test xato), so'ng
   `pg_restore --create --exit-on-error` (egalar va ACL saqlanadi). `--create` zarur: baza darajasidagi ACL (`REVOKE CONNECT,TEMPORARY
   … FROM PUBLIC`, rollarning `CONNECT` i — 0014/0015) faqat dump bazani **o'zi yaratganda** tiklanadi; mavjud bazaga oddiy
   `pg_restore -d` (12a restore-test va eski qo'lda tiklash tartibi shunday edi) ularni jimgina tashlab yuboradi va 0015 himoyasi
   yo'qoladi.
5. **Tekshiruvlar** (har biri PASS/FAIL, bittasi FAIL bo'lsa chiqish 1):
   - `alembic_version` = manifest;
   - har jadval: qator soni va saralangan COPY ma'lumotining SHA-256 = `tables.tsv` (ma'lumot bayt darajasida bir xil); har sequence;
   - barmoq izi (`privileges.txt`) bilan **bayt-bayt** bir xil: egalik, jadval/ustun/baza ACL'lari, rollar (LOGIN/NOLOGIN manbadagidek —
     to'rtala rolda ham LOGIN bo'lishi taxmin qilinmaydi), SECURITY DEFINER `search_path`, trigger'lar;
   - mutlaq invariantlar (`scripts/sql/restore-checks.sql`): servis rollari superuser/createrole/createdb/replication/bypassrls emas, hech
     qanday rol a'zosi emas, hech narsaga ega emas, bazada CREATE/TEMPORARY va `public` da CREATE yo'q; PUBLIC'da TEMPORARY yo'q (ACL
     NULL emas); ikkala partitsiya funksiyasi SECURITY DEFINER va `search_path=pg_catalog, public, pg_temp`; PUBLIC EXECUTE yo'q;
     `audit_logs` trigger'lari yoqilgan va TRUNCATE/UPDATE ni haqiqatan rad etadi; assistent roli read-only va hech narsaga yoza
     olmaydi; parol/agent-token xeshlarini analyzer, responder, assistent o'qiy olmaydi (link-kod xeshini — analyzer va assistent);
   - har servis roli uchun alohida sessiyada `SET ROLE` + `CREATE TEMP TABLE` → "permission denied" (0015, funksional).
6. **Tozalash:** konteyner va volume muvaffaqiyatda ham, xatoda ham (trap) o'chiriladi va qolmaganligi tekshiriladi. SIGKILL'da trap
   ishlamaydi: keyingi restore-test qolgan resurslar haqida ogohlantiradi (o'zi o'chirmaydi — boshqa test ishlayotgan bo'lishi mumkin);
   ko'rish: `docker ps -a --filter label=aegis.restore-test=1`, `docker volume ls --filter label=aegis.restore-test=1`, o'chirish:
   `docker rm -f -v <nom>`, `docker volume rm <nom>`. Tiklangan jadvallar matni solishtirish paytida `BACKUP_DIR/.restore-work.*` da
   (700) turadi va oxirida o'chiriladi (SIGKILL'da qolishi mumkin: unda parol xeshlari bor, qo'lda o'chiring).
7. **O'lchov:** "database restore" = globals + `pg_restore` vaqti. Bu **xizmatni tiklash vaqti (RTO) emas**: unga zaxirani topish,
   stekni to'xtatish, `make up`, sog'liq tekshiruvi kirmaydi.

Tekshiruvlar sxema ≥ `0015` uchun yozilgan (eski zaxirada 0014/0015 tekshiruvlari FAIL beradi).

## Haqiqiy o'lchov
**12c B1 (2026-12-18, WSL2: 4 CPU, 7.8 GiB; jonli stek + testbed + assistent ishlab turgan, load average 2.0–2.7; yakuniy kod, commit
`852617d`, `git_dirty=false`):** baza 82 MB (`pg_database_size`), 31 jadval (partitsiyalar bilan), 370 554 qator, 1 sequence.

| O'lchov | Qiymat |
|---|---|
| `make backup` (to'plam to'liq: barmoq izi ×2, dump, globals, to'liq qayta o'qish, xeshlar, tekshiruv), n = 1 | 7.1 s (shundan dump qismi 2.9 s); `make` bilan 8.2 s |
| `make backup-verify`, n = 1 (+ har restore-test ichida, n = 3: 1.8–1.9 s) | 1.8 s |
| Zaxira hajmi | dump 3 821 525 bayt, butun to'plam 3 880 891 bayt |
| Bazani tiklash (globals + `pg_restore --create`), n = 3 | 4.4 / 4.4 / 4.3 s |
| Tiklangandan keyingi tekshiruvlar, n = 3 | 4.7 / 4.6 / 5.0 s |
| Butun izolyatsiyalangan test (verify + konteyner + tiklash + tekshiruv + tozalash), n = 3 | 15.8 / 15.7 / 16.3 s |
| Tekshiruvlar | 19/19 PASS, uch marta (57 PASS, 0 FAIL); `isolation network=none ports=0 readonly_root=true memory=805306368 pids=256 caps_dropped=ALL`, yagona mount — o'z volume'i; image = zaxiradagi; konteyner/volume qolmadi |

Review'dan oldingi kod bilan (commit `2cfea89`) o'lchov yaqin edi: zaxira 7.2 s, tiklash 4.8 / 4.2 / 4.8 s, butun test 15.1 / 14.8 / 15.3 s.

Bu raqamlar **bazani tiklash** vaqti, xizmatni tiklash vaqti (RTO) emas. 12a o'lchovi (Ubuntu, baza 343 MB, tiklash 10.2–23.5 s,
`docs/thesis/12-hardening.md` §3.1) boshqa muhit va hajmda: bevosita solishtirilmaydi.

Eski semantika isboti (shu to'plam, alohida bir martalik konteyner): mavjud bazaga `pg_restore -d` dan keyin baza ACL'i `NULL`,
`has_database_privilege('aegis_backend', …, 'TEMPORARY')` = `t` — ya'ni 0015 himoyasi yo'qolgan; `--create` bilan esa ACL tiklanadi
(restore-test PASS).

## To'liq tiklash (baza yo'qolgan bo'lsa)
**Diqqat:** bu tartib jonli bazani o'chiradi. Jonli bazada sinab ko'rilmagan; uning `--create`/ACL qismi `make restore-test` da
izolyatsiyada isbotlangan. Avval `make restore-test BACKUP_SET=<id>` ni o'sha to'plamda ishga tushiring.
```
make backup-verify BACKUP_SET=<id>
docker compose --env-file .env -f deploy/docker-compose.yml stop backend analyzer responder proxy
# rollar: mavjud rol uchun "already exists" zararsiz, ALTER ROLE qatorlari atributlarni tiklaydi
docker compose --env-file .env -f deploy/docker-compose.yml exec -T db sh -c 'psql -U "$POSTGRES_USER" -d postgres' \
  < backups/aegis-<id>/aegis-globals-<id>.sql
docker compose --env-file .env -f deploy/docker-compose.yml exec -T db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
docker compose --env-file .env -f deploy/docker-compose.yml exec -T db sh -c \
  'pg_restore -U "$POSTGRES_USER" -d postgres --create --exit-on-error' < backups/aegis-<id>/aegis-<id>.dump
make up            # migrate: alembic (o'zgarish yo'q) + `roles sync`: rol parollari yana .env dagidek
```
Keyin `/api/v1/health`, panel va `make backup-status`. (Eski hujjatdagi `$POSTGRES_USER` host shell'da kengayardi va bo'sh edi;
endi buyruqlar konteyner ichida `sh -c '…'` bilan.)

## Orqaga moslik
- `make backup` / `make restore-test` nomlari, `BACKUP_DIR` / `BACKUP_KEEP_DAYS` va dump/globals formati o'zgarmagan.
- 12a formatidagi fayllar (`BACKUP_DIR/aegis-<sana>.dump`, `aegis-globals-<sana>.sql`) o'qiladi va `LEGACY_UNVERIFIED` deb
  ko'rsatiladi; ular avtomatik o'chirilmaydi (kerak bo'lmasa qo'lda o'chiring) va restore-test ularni rad etadi (yaxlitligi tasdiqlanmaydi).
  Qo'lda `pg_restore` bilan baribir tiklanadi.
- `make restore-test` endi jonli baza bilan emas, manifest bilan solishtiradi, va jonli klasterda vaqtinchalik baza yaratmaydi.

## Rollback
B1 faqat skriptlar, SQL fayllar, testlar va hujjatlar: `git revert <B1 commit'lari>` 12a skriptlarini qaytaradi; jonli stek,
migratsiyalar va `.env` o'zgarmagan. Yangi formatdagi to'plamlar 12a skriptlari bilan ham qo'lda tiklanadi (ichidagi `aegis-<id>.dump`
va globals — o'sha formatdagi fayllar), lekin 12a `restore-test` papka ichidagi dump'ni o'zi topmaydi: unga faylni argument qilib bering.

## Avtomatik ishga tushirish (namuna, yoqilmagan)
`deploy/systemd/aegis-backup.service` va `aegis-backup.timer` — har kuni 03:30 (+ tasodifiy 10 daqiqagacha), kompyuter o'chiq
bo'lsa keyingi yuklanishda (`Persistent=true`). Repozitoriy ularni **o'rnatmaydi va yoqmaydi**; `User` va `WorkingDirectory` ni
o'zgartirib qo'lda nusxalang:
```
sudo cp deploy/systemd/aegis-backup.* /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now aegis-backup.timer
systemctl list-timers aegis-backup.timer
```
Namuna fayllar `systemd-analyze verify` dan o'tgan; ular bu mashinada ishga tushirilmagan (sinovdan o'tmagan). WSL2 da VM o'chiq
bo'lsa timer ishlamaydi; jadval kafolatlanmagan — `make backup-status` (STALE) buni ko'rsatadi.

## Cheklovlar (halol)
- Zaxira shu mashinaning o'z diskida: disk yo'qolsa zaxira ham yo'qoladi. Offsite nusxa yo'q (Stage 12c B2, egasi qaroridan keyin);
  shu hostning boshqa papkasi offsite emas.
- Nuqtaviy tiklash (WAL arxivi) yo'q: tiklash nuqtasi — oxirgi dump (RPO = zaxiralar oralig'i; jadval o'rnatilmagan, shuning uchun hozir
  RPO kafolati yo'q).
- SHA-256 = yaxlitlik, autentifikatsiya emas (yuqorida).
- Restore-test faqat bazani tiklashni o'lchaydi, xizmatni to'liq tiklashni (RTO) emas; avtomatik davriy restore-test yo'q.
- `.env`, sertifikatlar, CA kaliti, `testbed/.env`, `deploy/ml/` zaxiraga kirmaydi.
