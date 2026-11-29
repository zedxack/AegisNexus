# Agent amallari (buyruq turlari)

Bu hujjat `docs/decisions/0005-command-channel.md` dagi buyruq kanali orqali bajariladigan
**tipli amallar**ni tavsiflaydi. Hech qanday amal qobiq (shell) buyrug'i emas: barchasi agent
kodida yozilgan, subprocess'lar faqat `argv` ro'yxati bilan (`shell=True` yo'q) va yangi process
group'da ishga tushadi.

## Ikki qavatli ruxsat
1. **Backend** faqat quyidagi 4 turni yaratadi; parametrlar qat'iy tekshiriladi (noma'lum maydon — rad).
2. **Agent** `agent.yml` dagi `actions:` siyosatiga qaraydi. Siyosatda yo'q tur —
   `rejected_by_agent` (chiqish kodi 3), hech narsa bajarilmaydi. Parametr noto'g'ri — chiqish kodi 2.

Chiqish kodlari: `0` muvaffaqiyat, `1` amal maqsadiga erishmadi (`failed`), `2` agent tomonida yomon
parametr, `3` lokal siyosat rad etdi, `124` timeout (butun process group o'ldirildi).

Har bir amal `--dry-run` ni qo'llaydi: hamma tekshiruvlarni o'tkazib, **nima bo'lishini** aniq
hisobot qiladi, hech narsani o'zgartirmaydi. Natija `output` (JSON, ≤ 8 KiB) va `error` maydonlarida.

## Xavf darajalari (Stage 6 uchun tavsiya)
| Amal | Tavsiya etilgan daraja | Sabab |
|---|---|---|
| `diagnostics.collect` | **L1** (avto) | faqat o'qiydi, hech narsani o'zgartirmaydi |
| `service.restart` | **L2** (avto + xabar) | qisqa uzilish; post-check va `rollback` yo'q, lekin servis allaqachon ishlamayotgan bo'lsa xavf kam. Mijozlarga ta'sir qiladigan servislar (db) uchun **L3** |
| `disk.cleanup` | **L2** `older_than_minutes ≥ 60` va log/tmp yo'llari uchun; **L3** — `older_than_minutes < 60` yoki ma'lumot yo'llari | o'chirish qaytarilmaydi |
| `process.kill_top` | **L3** (Telegram tasdig'i) | noto'g'ri jarayonni o'ldirish ma'lumot yo'qotishi mumkin; avval `--dry-run` natijasi (kim nishonda) tasdiqlovchiga ko'rsatiladi |

Playbook engine har amal oldidan `dry_run` ni so'rab, natijani audit'ga yozishi mumkin.

---

## `diagnostics.collect`
**Parametrlar:** yo'q.
**Natija:** `top_cpu` / `top_mem` (5 tadan: `pid`, `name`, `cpu_percent`, `rss_mb`), `disks`
(har mount: `used_percent`, `free_mb`, `total_mb`), `load_avg`, `uptime_seconds`.
CPU 1 soniyalik namunada o'lchanadi. **Buyruq satri (cmdline) hech qachon kiritilmaydi** — unda
sirlar bo'lishi mumkin.
**Xavf:** yo'q (faqat o'qish). **Siyosat:** `diagnostics.collect: {}`.

## `service.restart {service}`
**Parametrlar:** `service` — nom (`^[A-Za-z0-9_.@-]{1,64}$`), **agent.yml da e'lon qilingan bo'lishi shart**.
**Siyosat** (har servis uchun):
```yaml
service.restart:
  services:
    nginx:
      method: exec                      # exec | systemd
      process: nginx                    # exec: to'xtatiladigan jarayon nomi
      start: [nginx, -g, "daemon off;"] # exec: ishga tushirish argv'i
      stop_signal: TERM                 # TERM|INT|QUIT|HUP (postgres uchun INT)
      stop_grace_seconds: 10            # shundan keyin SIGKILL
      verify: [nginx, http]             # `services:` dagi tekshiruvlar nomlari
      verify_timeout_seconds: 15
```
- `exec`: jarayonni signal bilan to'xtatadi (faqat yuqori darajadagi, masalan nginx master), grace
  tugasa SIGKILL, so'ng `start` argv'ini yangi sessiyada ishga tushiradi. Servis ishlamayotgan
  bo'lsa — faqat ishga tushiradi. Bola jarayon muhitidan `AGENT_TOKEN` olib tashlanadi.
- `systemd`: `systemctl restart -- <unit>` (argv, `shell=False`).
  **Diqqat:** `systemd` varianti kodda va birlik testlarda (soxta `systemctl` skripti bilan)
  sinalgan, lekin konteynerli testbedda **sinalmagan** (konteynerda systemd yo'q).
- **Post-check:** `verify` dagi barcha tekshiruvlar `verify_timeout_seconds` ichida o'tishi kerak,
  aks holda `failed`.
- **dry-run:** to'xtatiladigan PID'lar, ishga tushiriladigan argv, tekshiriladigan nomlar.
**Xavf:** servis qisqa vaqt ishlamaydi; muvaffaqiyatsiz start'dan keyin servis o'chiq qolishi mumkin
(`failed` + sabab qaytadi).

## `disk.cleanup {path, older_than_minutes, glob}`
**Parametrlar:** `path` (mutlaq), `older_than_minutes` (0..525600), `glob` (standart `*`, faqat fayl
nomi — `/` mumkin emas).
**Siyosat:** `allowed_cleanup_paths: [/data]`, `max_files` (standart 1000; bir yurishda ko'pi bilan).
**Xavfsizlik qoidalari:**
- `path` `realpath` bilan aniqlanadi va ruxsat etilgan yo'l **ichida** bo'lishi shart: `/data/../etc`
  va tashqariga qaragan symlink'lar `rejected_by_agent`. `/data-evil` kabi prefiksdosh yo'llar ham rad.
- Faqat **oddiy fayllar** o'chiriladi; kataloglar hech qachon, symlink'lar o'tkazib yuboriladi
  (ularning nishoni tegilmaydi). Rekursiya yo'q (bitta katalog).
- O'chirish katalog fd orqali (`unlink(name, dir_fd=…)`) — tekshiruvdan keyin nom symlink'ga
  almashtirilsa ham faqat symlink'ning o'zi o'chadi.
- `older_than_minutes` — `mtime` bo'yicha; `0` = yoshidan qat'i nazar.
**Natija:** `matched_files`, `matched_bytes`, birinchi 50 fayl (`name`, `bytes`, `age_minutes`),
`skipped` (symlink/directory/other/too_recent), `deleted_files`, `freed_bytes`, `errors`.
**dry-run:** o'chiriladigan fayllar va baytlar, hech narsa o'chmaydi.
**Xavf:** qaytarilmas. Kamaytirish: faqat allowlist yo'llar, `max_files`, dry-run.

## `process.kill_top {by: cpu|mem}`
**Parametrlar:** `by` — `cpu` (1 s namunada) yoki `mem` (RSS).
**Siyosat:** `protected_names: [nginx, tini]`, `grace_seconds: 5`, `min_cpu_percent: 5`.
**Qoidalar:** faqat **bitta** — eng yuqori — jarayon nishonga olinadi. Agar u agentning o'zi, PID 1,
agentning ajdodi (entrypoint, tini) yoki `protected_names` da bo'lsa — **rad** (`rejected_by_agent`),
hech narsa o'ldirilmaydi (ikkinchi o'rindagini "o'rniga" o'ldirmaymiz: bu kutilmagan bo'lardi).
`by: cpu` da CPU `min_cpu_percent` dan past bo'lsa — `failed`, hech narsa o'ldirilmaydi.
SIGTERM, `grace_seconds` dan keyin ham tirik bo'lsa SIGKILL.
**Natija:** `target` (`pid`, `name`, `cpu_percent`, `rss_mb` — cmdline yo'q), `killed_with`.
**Qo'riq (Stage 6):** ixtiyoriy `expect_pid` + `expect_name` (ikkalasi birga): joriy top jarayon aynan shu pid **va**
nomga ega bo'lsagina o'ldiriladi, aks holda `rejected_by_agent` ("target changed"), hech narsa o'ldirilmaydi.
Playbook engine buni L3 da dry-run'da tasdiqlovchiga ko'rsatilgan nishon bilan to'ldiradi.
**dry-run:** nishon va signallar rejasi.
**Xavf:** yuqori; shuning uchun L3 (playbook'da pastki chegara majburiy).

---

## Operator CLI
```
python -m app.cli commands send --hostname web-01 --type service.restart --params '{"service":"nginx"}' [--dry-run] [--timeout S] [--expires-in S]
python -m app.cli commands cancel <id>      # faqat hali `queued` buyruq -> `cancelled`
python -m app.cli commands list [--hostname H] [--status S]
python -m app.cli commands show <id>      # holat, natija, audit izi
```
Noto'g'ri tur/parametr — chiqish kodi 4 (`error (422)`), hech narsa saqlanmaydi.

## Holatlar
`queued → dispatched → succeeded | failed | rejected_by_agent`; `queued → expired`;
`dispatched → timed_out` (qayta yuborilmaydi; kech natija `late_result` sifatida yoziladi).
