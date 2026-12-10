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

## Ishonchlilik

- Backend yetib bo'lmasa, paketlar xotiradagi buferda saqlanadi (eng ko'pi 1 soat, undan
  eskilari tashlanadi va logga yoziladi) va eksponensial backoff + jitter bilan qayta yuboriladi
  (1 s → 60 s gacha). Backend `(server, metric, label, ts)` bo'yicha dublikatlarni tashlaydi,
  shuning uchun qayta yuborish xavfsiz.
- 401/403/429/5xx va tarmoq xatolari: ma'lumot saqlanadi, qayta uriniladi.
  400/422: backend bu paketni hech qachon qabul qilmaydi, shuning uchun paket tashlanadi
  (aks holda navbat to'xtab qoladi).
- Bitta kollektor xatosi butun agentni yiqitmaydi: log yoziladi, qolganlari ishlayveradi.
- Bufer xotirada: agent qayta ishga tushsa, yuborilmagan ma'lumot yo'qoladi.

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
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

## Testlar

`make test` (repo ildizidan) yoki `cd agent && uv run pytest`. Integratsiya testi ishlayotgan
compose backendni talab qiladi (`make up`).
