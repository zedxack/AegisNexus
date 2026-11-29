# 05. Agent buyruq kanali (Stage 5)

## Muammo
Aniqlash (Stage 3) insidentni topadi, lekin tuzatish uchun serverda amal bajarish kerak. Masofaviy
buyruq bajarish — tizimning eng xavfli qismi: kanal buzilsa, har bir kuzatilayotgan server ostida
"eshik" ochiladi. Maqsad: avtomatik javobni (Stage 6) ruxsat etilgan, tekshiriladigan, takrorlanmaydigan
amallar bilan cheklash.

## Usul va ko'rib chiqilgan muqobillar
| Qaror | Tanlandi | Muqobil va rad etish sababi |
|---|---|---|
| Yo'nalish | agent so'raydi (pull, 5 s) | backend → agent push: serverda kiruvchi port kerak; tarmoq/firewall xavfi |
| Yetkazish | at-most-once (lease, qayta yuborilmaydi) | at-least-once: "servisni restart qil", "fayllarni o'chir" idempotent emas |
| Ruxsat | ikki qavat: backend registri + agentning lokal siyosati (default-deny) | faqat backend tekshiruvi: backend buzilsa chegara yo'q |
| Bajarish | tipli amallar, `argv` (shell yo'q) | "shell buyrug'i yuborish": cheksiz ta'sir yuzasi |

Batafsil: `docs/decisions/0005-command-channel.md`, amallar: `docs/actions.md`.

## Amalga oshirish (qisqacha)
- `commands` jadvali (holat CHECK, `output ≤ 8192` bayt CHECK, serverga bitta `dispatched` — qisman UNIQUE indeks).
- Poll: server qatori `FOR UPDATE` + `FOR UPDATE SKIP LOCKED` bilan atomik lease (`lease_until = timeout + 30 s`).
- Natija: idempotent; lease tugagandan keyingi natija `late_result` sifatida yoziladi, holat `timed_out` qoladi.
- Maintenance: `queued → expired`, `dispatched → timed_out`; har o'tish `audit_logs` da.
- Agent: alohida asyncio task (metrika yig'ishdan mustaqil), bir vaqtda bitta buyruq, `asyncio.timeout`,
  subprocess'lar yangi process group'da va timeout'da butunlay o'ldiriladi, natijalar (oxirgi 50) backend
  o'chiq bo'lsa saqlanib qayta yuboriladi.

## O'lchangan natijalar (2026-11-29, testbed; bir martalik tajribalar)
Vaqtlar UTC, DB va agent jurnallaridan.

**1. Servis tiklash (web-01, nginx).** `fault.sh web-01 stop-service`: nginx 15:19:16 da `service.up=0`;
`service_down` alert'lari va insident 15:19:53 da ochildi (kritik). `commands send … service.restart nginx`:
- yaratildi 15:20:01,194 → lease 15:20:01,785 (+0,59 s) → tugadi 15:20:02,306; `succeeded`, exit 0;
  yaratilgandan tugagunicha **1,11 s**; post-check (`nginx`, `http`) o'tdi.
- `service.up{nginx}=1` birinchi metrik namunada 15:20:16; alert'lar 15:21:39 da yopildi, insident
  `resolved` (resolved_at = 15:21:39, davomiyligi 1 daq 46 s; avto-yopish qoidasi +300 s).
  Eslatma: avtomatik tiklanish **buyruqni qo'lda yuborganimizdan** keyin; Stage 6 gacha buni playbook qilmaydi.

**2. disk.cleanup (web-01:/data, tmpfs 32 MB).** 3 ta 300 KiB eski `*.log` (180 daq), 1 ta yangi log, `notes.keep`,
`sub.log/` katalogi. Dry-run: `matched_files=3`, `matched_bytes=921600`, `deleted=0` — `ls -la` oldin/keyin **bir xil**.
Real: `deleted_files=3`, `freed_bytes=921600`; `df` 1104 KB → 204 KB; yangi log, `notes.keep` va `sub.log/` joyida.

**3. Rad etishlar (`rejected_by_agent`, exit 3):** db-01 ga `disk.cleanup` ("type not allowed by this agent's policy"),
file-01 ga `process.kill_top`, web-01 ga `path=/data/../etc` ("resolves to '/etc', outside allowed_cleanup_paths"; `/etc` joyida),
`service.restart sshd` ("not declared"). Backend `shell.exec` va `service: "nginx; reboot"` ni yaratishda rad etdi
(chiqish kodi 4, jadvalga 0 qator).

**4. Backend to'xtaganda.** db-01 da postgres restart (haqiqiy, ~1,2 s: to'xtatish + ishga tushirish + post-check).
Buyruq 15:20:43 da lease qilindi, backend 15:20:45,9 da to'xtatildi; agent 15:20:45,24 da `succeeded` bilan tugatdi, natija
yetkazilmadi (`ConnectError`, 4 ta qayta urinish 15:20:45–15:21:09). Backend 15:21:16 da qayta ishga tushdi, natija 15:21:21 da
yetkazildi: `succeeded`, `late=false` (lease 120 s edi, to'xtash ~35 s).

**5. Lease/expiry.** web-01 konteyneri to'xtatildi. A buyruq (`--expires-in 15`) → 15:49:49 da `expired`, hech qachon `dispatched` bo'lmadi.
B buyruq (`--timeout 1`) agent o'rniga qo'lda poll bilan lease qilindi (agent "yiqildi") → 15:50:29 da `timed_out`. Agent 15:50:38 da
qaytdi, ~25 s poll qildi: jurnalda bu ID'lar uchun **0** qator, `/data/canary.log` (ikkala buyruq ham `disk.cleanup older_than=0`) joyida, holatlar
o'zgarmadi. B uchun kech natija keyin yuborilganda `recorded=true, status=timed_out, late=true`.

**Testlar** (`make test`): backend 131 ta, agent 88 ta o'tdi; qamrov (qatorlar): backend 91 %, agent 90 % (backend uchun `coverage concurrency=greenlet` yoqildi: avval async kod to'liq hisoblanmagan, shuning uchun Stage 4 dagi 87 % bilan to'g'ridan-to'g'ri solishtirib bo'lmaydi).

## Cheklovlar
- `systemd` usuli kodda va soxta `systemctl` skripti bilan sinalgan; haqiqiy systemd'da **sinalmagan** (konteynerda yo'q).
- `process.kill_top` testbedda real fault bilan sinalmagan; uning mantig'i faqat testlarda (real jarayonlar, nishon to'plami `process_filter` bilan cheklangan) tekshirilgan.
- Natijalar agent xotirasida; agent qayta ishga tushsa yo'qoladi (backend `timed_out` qiladi).
- Lease javobi yo'qolsa server navbati `timeout+30 s` gacha band; operator uchun majburiy bekor qilish yo'q.
- Raqamlar bitta tajribadan; statistik xulosa emas. Poll kechikishi (≤5 s) o'lchanmagan alohida.
- Buyruq yaratish uchun HTTP endpoint yo'q (autentifikatsiya Stage 10): faqat CLI/servis funksiyasi.
