# Zaxira nusxa va tiklash (Stage 12a; yaxlitlik va izolyatsiyalangan tiklash — Stage 12c B1 va B1.1)

Zaxiraga olinadigan yagona holat — PostgreSQL bazasi (metrikalar, ogohlantirishlar, insidentlar, amallar, audit, foydalanuvchilar,
yordamchi suhbatlari va bilimlari) va klaster rollari. Konfiguratsiya (`deploy/`, `.env`), sertifikatlar (`deploy/certs/`) va modellar
bazada emas va **zaxiraga kirmaydi**: `.env` ni alohida, xavfsiz joyda saqlang.

## Buyruqlar

| Buyruq | Nima qiladi | Skriptning chiqish kodi |
|---|---|---|
| `make backup` | `BACKUP_DIR/aegis-<id>/` da tekshirilgan to'plam yaratadi (standart `backups/`), keyin retention ishlaydi. | 0 OK, 1 zaxira xatosi, 2 sozlama yoki katalog xato, 4 to'plam e'lon qilindi, retention to'xtadi yoki qisman bajarildi, 75 qulf band |
| `make backup-verify [BACKUP_SET=<id yoki papka>]` | Fayllar, manifest va ichki moslikni tekshiradi. Dump mundarijasini tarmoqsiz konteynerda `pg_restore --list` bilan o'qiydi. | 0 tasdiqlandi, 1 tekshiruv xatosi, 2 parametr xato yoki baza tanlanmagan, 3 zaxira yo'q, 4 legacy |
| `make backup-status` | `BACKUP_DIR` holatini fayllardan aniqlaydi. | 0 VALID, 2 parametr xato yoki baza tanlanmagan, 3 NO_BACKUP, 4 STALE, 5 CORRUPTED, 6 INCOMPLETE, 7 LEGACY_UNVERIFIED, 8 UNSAFE, 9 INVALID, 10 UNREADABLE |
| `make restore-test [BACKUP_SET=...]` | To'plamni alohida PostgreSQL konteyneriga tiklaydi va tiklangan holatni to'plam bilan solishtiradi. | 0 hammasi o'tdi, 1 tekshiruv yoki bajarish xatosi, 2 parametr xato yoki baza tanlanmagan, 3 zaxira yo'q, 4 tasdiqlanmagan yoki legacy |

Jadvaldagi kodlar `scripts/*.sh` ni bevosita ishga tushirganda qaytadi. `make` muvaffaqiyatsiz retsept uchun 2 qaytaradi.

Sozlamalar (`.env` yoki muhit): `BACKUP_DIR`, `BACKUP_KEEP_DAYS` (14), `BACKUP_KEEP_MIN` (3), `BACKUP_MAX_AGE_HOURS` (26).
Tiklash chegaralari muhitdan olinadi: `RESTORE_TEST_MEMORY` (768m), `RESTORE_TEST_CPUS` (2), `RESTORE_TEST_TIMEOUT` (180 s).
`BACKUP_DATABASE` ni muhit orqali bering. Zaxira olishda standart qiymat db konteynerining `POSTGRES_DB` qiymati.
Boshqa bazaga alohida `BACKUP_DIR` kerak. Bir katalogda bir nechta bazaning to'plamlari bo'lsa, avtomatik tanlov uchun
`BACKUP_DATABASE` ni ko'rsating. `backup-verify` tanlangan bazaning eng yangi to'plamini tekshiradi,
`restore-test` esa eng yangi VALID to'plamidan boshlaydi va tiklashdan oldin uni to'liq tekshiradi.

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

Yangi to'plam e'lon qilingach, skript avval o'chirish rejasini tuzadi. Faqat manifest va SHA-256 bilan tekshirilgan
`privileges.txt` bir xil bazani ko'rsatgan to'plamlar rejaga kiradi. Shu bazaning eng yangi
`BACKUP_KEEP_MIN` ta VALID to'plami saqlanadi. Qolgan VALID to'plamlar va zarari hajm, fayl ro'yxati
yoki SHA-256 orqali tasdiqlangan CORRUPTED to'plamlar `BACKUP_KEEP_DAYS` muddatidan o'tganda o'chiriladi. Yosh UTC
identifikatordan olinadi.

Bazasi tasdiqlanmagan, INVALID, UNSAFE, manifestsiz va legacy to'plamlar saqlanadi. O'qish yoki katalogni ro'yxatlash xatosida
retention o'chirishdan oldin 4 bilan to'xtaydi. O'chirish qisman bajarilsa ham skript 4 qaytaradi. Ikkala holatda yangi
e'lon qilingan to'plam saqlanadi. Uzilgan zaxiraning vaqtinchalik papkasi alohida tozalanadi. Buning uchun aniq
`.tmp-aegis-<id>` nomi, mos PID fayli va egasi tekshiriladi.

## Tekshirish va holat
`backup-verify` va `backup-status` dagi holatlar:

| Holat | Ma'nosi |
|---|---|
| VALID | manifest to'g'ri, 4 fayl bor, hajm va SHA-256 mos, ruxsatlar `600`, ortiqcha fayl yo'q, `tables.tsv` manifest bilan mos |
| STALE | eng yangi VALID to'plam `BACKUP_MAX_AGE_HOURS` dan eski (zaxira ishlamay qolgan) |
| CORRUPTED | ro'yxatdagi fayl yo'qligi yoki hajmi / SHA-256 qiymati farq qilishi tasdiqlangan |
| UNSAFE | fayl turi, egasi, ruxsati yoki katalog tarkibi talabga mos kelmaydi |
| INVALID | manifest yoki to'plam metama'lumoti noto'g'ri yoxud o'zaro mos kelmaydi |
| UNREADABLE | fayl yoki katalogni to'liq tekshirish imkoni bo'lmadi |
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
     `audit_logs` trigger'lari yoqilgan va TRUNCATE, UPDATE va DELETE amallarini haqiqatan rad etadi; assistent roli read-only va hech narsaga yoza
     olmaydi; parol/agent-token xeshlarini analyzer, responder, assistent o'qiy olmaydi (link-kod xeshini — analyzer va assistent);
   - majburiy tekshiruvlarning har biri aynan bir marta natija qaytarishi shart;
   - har servis roli uchun alohida sessiyada `SET ROLE` + `CREATE TEMP TABLE` → "permission denied" (0015, funksional).
6. **Tozalash:** trap shu tiklash yaratgan konteyner ID sini va egalik yorlig'i tasdiqlangan volume'ni o'chiradi. SIGKILL'da trap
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

## B2. Boshqa diskdagi shifrlangan nusxa

Thesis 12 §6 dagi disk yo'qotilishi takrorlansa, B1 ning shu diskdagi fayllari ham yo'qoladi.
B2 da tayyor B1 to'plami boshqa jismoniy diskka ko'chiriladi. Windows diski yoki fleshkaning exFAT
ruxsatlari maxfiylikni ta'minlamaydi. Diskka faqat `age` bilan shifrlangan arxiv va uning tashqi
manifesti yoziladi.

### Birinchi sozlash va nusxa olish

1. WSL/Ubuntu'da `sudo apt install age`. uv hamda Python 3.12 kerak. Yangi muhitda `uv python install 3.12` dan foydalaning.
2. Faqat shaxsiy, yozib olinmaydigan terminalda `make backup-keygen` ni ishga tushiring. Kalit
   bir marta ekranga chiqadi. Maxfiy qatorni qog'ozga yoki zaxira diskidan alohida fleshkaga
   saqlang. Uni terminal yozuvi, chat, Git yoki `.env` ga joylamang. `age1…` ochiq qabul
   qiluvchi kalitini `.env` dagi `BACKUP_AGE_RECIPIENT` ga ko'chiring. Kalit almashtirilsa,
   avvalgi nusxalar uchun avvalgi maxfiy kalit ham kerak bo'ladi. Yangi kalit bilan yangi B1 to'plamidan boshlang.
3. Boshqa jismoniy diskni ulang. WSL uchun standart joy `/mnt/d/aegisnexus-backups`.
   `findmnt --mountpoint /mnt/d` diskni ko'rsatishini tekshiring. Boshqa disk harfi yoki Linux
   mount nuqtasi uchun `BACKUP_OFFSITE_DIR` ni moslang. Belgilangan katalogning ota katalogi
   ulangan bo'lishi kerak. Skript zaxira va repozitoriy fayl tizimlariga yozishdan bosh tortadi.
   Ikki bo'lim bitta jismoniy diskda joylashganini skript aniqlay olmaydi.
   [WSL'da disk ulash](https://learn.microsoft.com/windows/wsl/wsl2-mount-disk).
4. `make backup` bilan joriy B1 nusxasini yarating. `make backup-offsite` eng yangi to'liq
   tekshiruvdan o'tgan B1 to'plamini tanlaydi. Yangiroq to'plam buzilgan bo'lsa, u o'tkaziladi.
   Katalogda bir nechta baza bo'lsa, `BACKUP_DATABASE` ni ko'rsating.
5. Natijada `aegis-offsite-<id>/backup.tar.age` va `MANIFEST.json` chiqadi. Ichki B1 manifesti,
   dump, globals va tekshiruv materiallari arxiv ichida shifrlanadi. Tashqi manifestda ID,
   baza nomi, oluvchi ochiq kalitining SHA-256 qiymati, shifrlangan hajm va SHA-256 bor. Skript
   yozilgan arxivni diskdan qayta ochib xeshni solishtiradi va shundan keyin to'plamni e'lon qiladi.
   Bir xil to'plamni qayta yuborish mavjud nusxani qayta tekshiradi.

`BACKUP_OFFSITE_KEEP` standartda 3. Xeshi va mahalliy tasdiq yozuvi mos eng yangi N nusxa
**har bir baza va oluvchi kaliti uchun** saqlanadi. Yozuvlar `BACKUP_DIR/.offsite-receipts/`
da saqlanadi va ularda kalitlar yo'q. Diskdagi manifestni qayta yozish orqali mavjud nusxalarni
retention hisobidan chiqarib bo'lmaydi. Buzilgan, to'liq bo'lmagan, symlink yoki mahalliy
tasdig'i yo'q to'plamlar saqlanadi. Mahalliy tasdiqlar yo'qolsa, diskdagi eski to'plamlarni tiklash
hali ham mumkin. Keyingi `make backup` yangi ID bilan yangi avlod boshlaydi. Joriy yuborilgan
to'plam eski sanali bo'lsa, shu urinishda u ham saqlanadi.

Mahalliy `BACKUP_DIR` yozish uchun ochiq va shaxsiy bo'lsin. Linux `/tmp` da vaqtinchalik
ochiq nusxa va shifrlangan arxiv uchun joy kerak. SIGKILL yoki elektr uzilishidan keyin
`.aegis-offsite.lock` va nuqta bilan boshlanuvchi katalog diskda qolishi mumkin. Boshqa nusxa
olish ishlamayotganini tekshirgandan so'ng ularni qo'lda olib tashlang. Mahalliy
`/tmp/aegis-offsite-*` kataloglarida ochilgan ma'lumot bo'lishi mumkin. Ishlash tugaganini
tekshirib, qolgan kataloglarni xavfsiz tozalang. Age shifrlash arxiv mazmunini himoyalaydi,
ammo ochiq kalitga ega odam yangi shifrlangan fayl yasashi mumkin. Nusxani ishonchli joyda
saqlang. [Age formati](https://github.com/C2SP/C2SP/blob/main/age.md).

### Noutbuk butunlay yo'qolsa

1. Yangi mashinada Ubuntu yoki WSL, Docker Compose, uv, Python 3.12 va `age` ni tayyorlang.
   Repozitoriyning B2 mavjud versiyasini oling. Tizimning `.env` konfiguratsiyasi, sertifikatlari
   va model fayllarini alohida nusxalardan tiklang yoki qayta yarating. PostgreSQL 18 image'ini
   oldindan oling (`docker pull postgres:18`). Ajratilgan tekshiruv uchun xizmatlar stekini
   ishga tushirish shart emas.
2. Offsite diskni ulang va uning katalogini `BACKUP_OFFSITE_DIR` da ko'rsating. Maxfiy kalitni
   zaxira diskidan alohida qurilmadan oling. Agar qog'ozdan ko'chirsangiz, uni repo tashqarisida
   egasi siz bo'lgan `600` yoki `400` rejimli Linux fayliga kiriting. ExFAT fleshka bunday
   ruxsatlarni ko'rsatmasa, kalitni vaqtincha shaxsiy Linux katalogiga ko'chiring. Quyidagi buyruqlarda `identity` shu faylning
   yo'li, `id` esa tanlangan nusxa ID si. Aniq ID berilmasa, skript mos kalit va bazaning
   eng yangi xeshi to'g'ri nusxasini tanlaydi.
3. Avval `make restore-test-offsite BACKUP_IDENTITY_FILE="$identity" BACKUP_SET="$id"` buyrug'ini
   ishlating. Skript diskdagi xeshni va age autentifikatsiyasini tekshiradi, mavjud
   `restore-test.sh` hamda `restore-checks.sql` orqali tarmoqsiz vaqtinchalik PostgreSQL'da
   tiklaydi va shu resurslarni tozalaydi. Natijada `restore-test-offsite: OK`, shifrlangan
   hajm va to'liq sinov vaqti chiqishi kerak.
4. Asosiy tiklash uchun o'zingiz saqlagan ishonchli diskdan foydalaning. To'plam ID si, sanasi
   va baza nomini tiklash rejangiz bilan solishtiring. Alohida saqlangan ishonchli SHA-256
   yozuvi bo'lsa, shifrlangan nusxa bilan ham solishtiring. Ajratilgan sinov tiklanadigan
   ma'lumotni tekshiradi. Disk yoki nusxaning kimdan kelganini operator tasdiqlaydi.
   Keyin yangi mashinaning mahalliy Linux fayl tizimida yopiq tiklash katalogi yarating va
   shu ID ni o'sha yerga ajrating.

   ```bash
   recovery="$(mktemp -d)"
   make backup-offsite-extract BACKUP_IDENTITY_FILE="$identity" BACKUP_SET="$id" BACKUP_RECOVERY_DIR="$recovery"
   set_dir="$recovery/aegis-$id"
   ```

5. Faqat **yangi, bo'sh** PostgreSQL volume'ida asosiy tiklashni bajaring. `.env` dagi
   `POSTGRES_DB` qiymati sinovda ko'rsatilgan baza nomiga mos bo'lsin. Avval shu nom bilan
   to'plamni tekshiring. Keyin faqat db xizmatini boshlang. Boshlang'ich `POSTGRES_DB=postgres`
   yangi volume'da dump yaratishi kerak bo'lgan baza nomini band qilmaydi.

   ```bash
   # Set target_db to the database name shown by restore-test-offsite.
   BACKUP_DATABASE="$target_db" make backup-verify BACKUP_SET="$set_dir"
   POSTGRES_DB=postgres docker compose --env-file .env -f deploy/docker-compose.yml up -d --wait db
   docker compose --env-file .env -f deploy/docker-compose.yml exec -T db sh -c \
     'psql -X -U "$POSTGRES_USER" -d postgres -f -' < "$set_dir/aegis-globals-$id.sql"
   ```

   Har bir buyruq natijasini tekshirib keyingisiga o'ting. Globals yuklanganda allaqachon
   yaratilgan boshlang'ich rol uchun `already exists` chiqishi mumkin. Boshqa SQL xatosida
   to'xtang. Xato matni maxfiy qiymatlarni o'z ichiga olishi mumkin. `psql` ichidagi
   `\password` bilan baza egasining parolini tiklangan `.env` qiymatiga moslang.
   So'ng dump orqali bazani yarating.

   ```bash
   docker compose --env-file .env -f deploy/docker-compose.yml exec -T db sh -c \
     'pg_restore -U "$POSTGRES_USER" -d postgres --create --exit-on-error' < "$set_dir/aegis-$id.dump"
   make up
   ```

6. Migratsiya, `/api/v1/health`, panel va agentlar telemetriyasini tekshiring. Xizmat
   tiklanish vaqtini alohida qayd eting. Ajratilgan tiklash sinovi bu oxirgi qadamlarni
   o'lchamaydi. Tiklash tugagach, ochilgan nusxani xavfsiz olib tashlang.

## To'liq tiklash (baza yo'qolgan bo'lsa)
**Diqqat:** bu tartib jonli bazani o'chiradi. Jonli bazada sinab ko'rilmagan; uning `--create`/ACL qismi `make restore-test` da
izolyatsiyada isbotlangan. Avval `make restore-test BACKUP_SET=<id>` ni o'sha to'plamda ishga tushiring.
```
(
set -e
id='<id>'
set_dir="$PWD/backups/aegis-$id"
target_database="$(docker compose --env-file .env -f deploy/docker-compose.yml exec -T db sh -c 'printf %s "$POSTGRES_DB"')"
test -n "$target_database"
BACKUP_DATABASE="$target_database" make backup-verify BACKUP_SET="$set_dir"
docker compose --env-file .env -f deploy/docker-compose.yml stop backend analyzer responder proxy
# rollar: mavjud rol uchun "already exists" zararsiz, ALTER ROLE qatorlari atributlarni tiklaydi
docker compose --env-file .env -f deploy/docker-compose.yml exec -T db sh -c 'psql -U "$POSTGRES_USER" -d postgres' \
  < "$set_dir/aegis-globals-$id.sql"
docker compose --env-file .env -f deploy/docker-compose.yml exec -T db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
docker compose --env-file .env -f deploy/docker-compose.yml exec -T db sh -c \
  'pg_restore -U "$POSTGRES_USER" -d postgres --create --exit-on-error' < "$set_dir/aegis-$id.dump"
make up            # migrate: alembic (o'zgarish yo'q) + `roles sync`: rol parollari yana .env dagidek
)
```
Zaxira boshqa katalogda bo'lsa, `set_dir` ni moslang. Keyin `/api/v1/health`, panel va `make backup-status`. (Eski hujjatdagi `$POSTGRES_USER` host shell'da kengayardi va bo'sh edi;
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
- Mahalliy B1 nusxani disk yo'qotilishidan himoyalash uchun B2 ni boshqa jismoniy disk bilan ishlating.
  Tashqi disk ulanmagan holatda amaldagi jismoniy offsite nusxa yaratilmaydi.
- Nuqtaviy tiklash (WAL arxivi) yo'q: tiklash nuqtasi — oxirgi dump (RPO = zaxiralar oralig'i; jadval o'rnatilmagan, shuning uchun hozir
  RPO kafolati yo'q).
- SHA-256 = yaxlitlik, autentifikatsiya emas (yuqorida).
- Restore-test faqat bazani tiklashni o'lchaydi, xizmatni to'liq tiklashni (RTO) emas; avtomatik davriy restore-test yo'q.
- `.env`, sertifikatlar, CA kaliti, `testbed/.env`, `deploy/ml/` zaxiraga kirmaydi.
