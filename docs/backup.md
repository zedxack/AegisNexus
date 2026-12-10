# Zaxira nusxa va tiklash (Stage 12a)

Zaxiraga olinadigan yagona holat — PostgreSQL bazasi (metrikalar, ogohlantirishlar, insidentlar, amallar, audit, foydalanuvchilar,
yordamchi suhbatlari va bilimlari). Konfiguratsiya (`deploy/`, `.env`) va modellar bazada emas: `.env` ni alohida, xavfsiz joyda saqlang.

## Buyruqlar
| Buyruq | Nima qiladi |
|---|---|
| `make backup` | `pg_dump -Fc` (custom format) + `pg_dumpall --globals-only` (rollar) → `BACKUP_DIR` (standart `backups/`), fayl nomida UTC sana (`aegis-20261210T181402Z.dump`). Papka `700`, fayllar `600`. Eski fayllar `BACKUP_KEEP_DAYS` (standart 14) kundan keyin o'chiriladi. Dump avval `.part` nomi bilan yoziladi, `pg_restore --list` bilan o'qib tekshiriladi, shundan keyingina nomi o'zgaradi: yarim dump hech qachon zaxira ko'rinishida qolmaydi. |
| `make restore-test` | Eng yangi dump'ni **vaqtinchalik** bazaga (`aegis_restore_test_<vaqt>`) tiklaydi (jonli bazaga tegmaydi), jadval sonlari, qatorlar yig'indisi, `alembic` versiyasi va oxirgi metrika vaqtini jonli baza bilan solishtiradi, tiklash vaqtini (RTO) chiqaradi va vaqtinchalik bazani o'chiradi. Nomuvofiqlik bo'lsa chiqish kodi 1. |

Fayllarda parol xeshlari (`users`, rollar) bor: `backups/` `.gitignore` da, uni hech qachon commit qilmang va shifrlanmagan holda
boshqa mashinaga nusxalamang.

## Haqiqiy o'lchov (2026-12-10, shu mashina: i5-6200U, NVMe, baza 343 MB)
O'lchov natijalari §"Natijalar" qatorlarida (`docs/thesis/12-hardening.md` §3).

## To'liq tiklash (baza yo'qolgan bo'lsa)
1. `make up` — bo'sh baza + migratsiyalar (`aegis_assistant` roli ham yaratiladi).
2. Rollarni (agar kerak bo'lsa): `docker compose --env-file .env -f deploy/docker-compose.yml exec -T db psql -U "$POSTGRES_USER" -d postgres < backups/aegis-globals-<sana>.sql`
   (mavjud rol uchun "already exists" xatosi zararsiz).
3. Ma'lumot: `docker compose ... exec -T db dropdb -U $POSTGRES_USER $POSTGRES_DB && createdb ...`, so'ng
   `docker compose ... exec -T db pg_restore -U $POSTGRES_USER -d $POSTGRES_DB --no-owner < backups/aegis-<sana>.dump`.
4. `make up` (backend, analyzer, responder qayta ishga tushadi) va `make restore-test` emas, balki `/api/v1/health` + panelni tekshiring.

Bu 3-qadam jonli ma'lumot ustidan yozadi: **avval `make backup` qiling**, va tiklashni avval `make restore-test` bilan mashq qiling.

## Avtomatik ishga tushirish (namuna, yoqilmagan)
`deploy/systemd/aegis-backup.service` va `aegis-backup.timer` — har kuni 03:30 (+ tasodifiy 10 daqiqagacha), kompyuter o'chiq
bo'lsa keyingi yuklanishda (`Persistent=true`). Repozitoriy ularni **o'rnatmaydi va yoqmaydi**; `User` va `WorkingDirectory` ni
o'zgartirib qo'lda nusxalang:
```
sudo cp deploy/systemd/aegis-backup.* /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now aegis-backup.timer
systemctl list-timers aegis-backup.timer
```
Namuna fayllar `systemd-analyze verify` dan o'tgan; ular bu mashinada ishga tushirilmagan (sinovdan o'tmagan).

## Cheklovlar (halol)
- Zaxira shu mashinaning o'z diskida: disk yo'qolsa zaxira ham yo'qoladi. Papkani tashqi diskka/boshqa mashinaga o'zingiz nusxalang
  (shifrlab).
- Nuqtaviy tiklash (WAL arxivi) yo'q: tiklash nuqtasi — oxirgi dump (RPO = dump oralig'i).
- Restore-test bir marta qo'lda ishga tushirilgan; avtomatik haftalik tekshiruv yo'q.
