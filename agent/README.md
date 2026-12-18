# AegisNexus Agent

Har bir serverda ishlaydigan yengil Python agenti (psutil + httpx). Har `interval_seconds`
(sukut bo'yicha 15 s) da metrikalarni yig'ib, backendning `POST /api/v1/ingest/metrics`
manziliga `Authorization: Bearer <token>` bilan yuboradi.

## Sozlash

`agent.yml`:

```yaml
backend_url: https://aegis.example.org   # testbedda: https://proxy:8443 + tls_ca_path (mahalliy CA)
hostname: web-01                          # ixtiyoriy; sukut: socket.gethostname() (yoki AGENT_HOSTNAME)
interval_seconds: 15
# buffer_path: /var/lib/aegis-agent/metrics.sqlite3
buffer_max_mb: 32                        # MiB, SQLite va uning yordamchi fayllari uchun
buffer_max_rows: 100000                  # bitta metrika namunasi = bitta qator
buffer_max_age_seconds: 3600              # navbatda saqlashning maksimal vaqti
tls_ca_path: /etc/aegis-agent/ca.pem      # ixtiyoriy: o'z CA'ingiz bilan imzolangan https uchun
metric_source: auto                       # auto | psutil | cgroup
extra_disk_mounts: []                       # ixtiyoriy: doim hisobot qilinadigan qo'shimcha mount'lar (masalan tmpfs /data)
services:
  - {name: nginx, type: process, process: nginx}          # jarayon nomi mavjudmi
  - {name: http,  type: tcp, host: 127.0.0.1, port: 80}   # host:port ulanadimi
```

Token faqat muhit o'zgaruvchisida: `AGENT_TOKEN` (konfig faylga yozilmaydi, loglarga chiqmaydi).
Token backendda `uv run python -m app.cli servers add --hostname web-01 --role web` bilan
beriladi (bir marta ko'rsatiladi).

Ishga tushirish: `uv run python -m aegis_agent --config agent.yml`.

## Metrikalar

`cpu.percent`, `cpu.load1`, `mem.percent`, `mem.available_bytes`, `swap.percent`,
`disk.used_percent` (label = mount point; faqat haqiqiy fayl tizimlari), `disk.read_bps`,
`disk.write_bps`, `net.rx_bps`, `net.tx_bps` (label = interfeys, `lo` tashlab ketiladi),
`proc.count`, `service.up` (label = servis nomi; 1/0). Tezliklar (`*_bps`) agentning o'zida
hisoblagich (counter) farqlaridan olinadi; birinchi o'lchovda tezlik yo'q (yuborilmaydi).

### Konteyner ichida

Konteyner ichida psutil **host** CPU/RAM'ini ko'rsatadi. Shuning uchun agent konteynerni
aniqlasa (`/.dockerenv`, `/proc/1/cgroup`) va cgroup v2 mavjud bo'lsa:

| Metrika | Manba |
|---|---|
| `cpu.percent` | `cpu.stat` `usage_usec` farqi ÷ (devor vaqti × CPU soni); CPU soni = `cpu.max` kvotasi, kvota yo'q bo'lsa host CPU soni |
| `mem.percent` | (`memory.current` − `inactive_file`) ÷ `memory.max` (`docker stats` bilan bir xil "working set") |
| `swap.percent` | `memory.swap.current` ÷ `memory.swap.max` (limit bo'lmasa yuborilmaydi) |
| `disk.read_bps/write_bps` | `io.stat` (`rbytes`/`wbytes`) |
| `cpu.load1` | konteynerda **yuborilmaydi** (load average host bo'yicha, chalg'itadi) |

Manba ishga tushganda logga yoziladi, masalan:
`metric source: cgroup (container detected (docker) with cgroup v2)`.
Haqiqiy hostda `psutil` ishlatiladi. Cgroup v2 bo'lmasa, agent ogohlantirish bilan `psutil`ga
tushadi (host qiymatlari!).

Cheklov: `disk.used_percent` konteynerda overlay fayl tizimining (host diski) bandligini
ko'rsatadi, konteyner kvotasini emas.

## Disk buferi va qayta yuborish

Agent har yig'imni SQLite WAL tranzaksiyasida diskka yozadi. Yozilgan navbat agent qayta
ishga tushganda ochiladi va birinchi yangi yig'imni kutmasdan yuborila boshlaydi. Standart
yo'l `$XDG_STATE_HOME/aegis-agent/metrics.sqlite3`. `XDG_STATE_HOME` belgilanmagan bo'lsa,
`~/.local/state/aegis-agent/metrics.sqlite3` ishlatiladi. `buffer_path` bilan alohida
absolyut yo'lni tanlash mumkin. Har agentning o'z bufer fayli bo'lsin. Faqat bir agent jarayoni
shu faylga yozadi. Navbat qoldig'i bor fayl boshqa hostname yoki backend manzili bilan ochilmaydi.

- Eng eski yig'ilgan namunalardan boshlab, har so'rovda 1 000 tagacha qator yuboriladi.
  Agent faqat barcha qatorlar `accepted` yoki `duplicates` deb tasdiqlangach, aynan shu
  qatorlarni o'chiradi. Tasdiq yo'qolsa, PostgreSQL `(server_id, metric, label, ts)` kaliti
  bo'yicha qayta yuborilgan yozuvlarni takrorlamaydi.
- Tarmoq xatosi, HTTP xatosi, noto'g'ri yoki qisman tasdiq navbatni saqlab qoladi. Agent
  eksponensial kechikish va jitter bilan qayta urinadi. Qisman javob qaysi qator rad etilganini
  ko'rsatmaydi, shuning uchun partiya mahalliy yosh yoki hajm chegarasigacha qolishi mumkin.
- Disk (standart 32 MiB) yoki qatorlar (100 000) chegarasiga yetganda eng eski qatorlar
  chiqariladi. SQLite asosiy fayli uchun chegara WAL va yordamchi fayllarga joy qoldiradi.
  Yosh chegarasi standartda 3 600 s. `overflow_total` va `expired_total` SQLite'da qoladi,
  eviksiya soni logga chiqadi. API formatiga sig'maydigan yorliq yoki cheksiz qiymat kabi
  yaroqsiz yangi namunalar `invalid_total` orqali loglanadi va sanaladi.
- Disk yozishga yopiq bo'lsa yoki uzoq davom etadigan o'qish WAL checkpoint'ini bloklasa,
  agent saqlay olmagan yangi namunalar sonini loglaydi. Ishlayotgan agentning SQLite
  fayllarini qo'lda o'chirmang. [SQLite WAL hujjati](https://sqlite.org/wal.html).
- Agent o'chirilgan vaqtda yangi metrikalar yig'ilmaydi. Diskdagi navbat agent o'chishidan
  oldin saqlangan namunalarni himoya qiladi.

### Read-only konteyner

SQLite fayli, `-wal`, `-shm` va lock fayli bitta yoziladigan katalogda bo'lishi kerak.
Read-only root bilan aynan shu katalogga persistent volume ulang. Testbeddagi uch tugun
`/var/lib/aegis-agent` ostiga alohida volume oladi. `web-01` uchun
`WEB_01_READ_ONLY=true` rejimida bu yagona yoziladigan **persistent** volume.
`/run` nginx ish fayllari va `/data` test scratch uchun tmpfs bo'lib qoladi. Oddiy testbed
sozlamasida Stage 9 disk I/O ssenariylari uchun web konteyner qatlami yoziladigan holda qoladi.
Konteynerni o'chirib-yoqish volume'ni saqlaydi. `down --volumes` buferni ham o'chiradi.

## TLS

`backend_url` `https://...` bo'lsa, httpx tizim sertifikatlarini tekshiradi; o'z CA'ingiz
bo'lsa `tls_ca_path` bering; tekshiruv hech qachon o'chirilmaydi. **Testbed** (12a bosqichidan) `https://proxy:8443` ga
ulanadi va sertifikatni mahalliy CA (`deploy/certs/ca.pem`) bilan tekshiradi; sertifikatni `make certs` yaratadi.

## systemd (haqiqiy serverlar uchun) — SINOVDAN O'TMAGAN

> Quyidagi unit fayl namuna sifatida berilgan va **hali hech qayerda sinab ko'rilmagan**.

`/etc/systemd/system/aegis-agent.service`:

```ini
[Unit]
Description=AegisNexus agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=aegis-agent
EnvironmentFile=/etc/aegis-agent/agent.env     # AGENT_TOKEN=... (chmod 600)
ExecStart=/opt/aegis-agent/.venv/bin/python -m aegis_agent --config /etc/aegis-agent/agent.yml
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
StateDirectory=aegis-agent
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

Ushbu unit uchun `agent.yml` dagi `buffer_path` ni `/var/lib/aegis-agent/metrics.sqlite3` qilib belgilang.

## Testlar

`make test` (repo ildizidan) yoki `cd agent && uv run pytest`. Integratsiya testi ishlayotgan
compose backendni talab qiladi (`make up`).
