# Playbook'lar (Stage 6)

Playbook — "qaysi alert uchun, qaysi serverda, qaysi tipli amallarni, qanday xavf darajasida bajarish". Fayllar:
`deploy/playbooks/*.yml` (bitta fayl = bitta playbook). Arxitektura va xavfsizlik asoslari: ADR 0006.
**Yaroqsiz fayl bo'lsa responder ishga tushmaydi** (`exit 2`, sababi logda). Faylni o'zgartirgach:
`docker compose ... restart responder` (sinxronlash: `source_sha256` o'zgarsa `version += 1`).

## Maydonlar
```yaml
key: restart_failed_service          # ^[a-z][a-z0-9_]*$, noyob
name: Ishdan chiqqan servisni qayta ishga tushirish
description: ...                     # ixtiyoriy
risk_level: L1                       # L1 | L2 | L3
enabled: true
trigger:
  rule_keys: [service_down]          # bo'sh = istalgan qoida
  label_glob: "*"                    # alert label'i bo'yicha fnmatch (masalan /data) yoki ro'yxat [nginx, postgres]
  min_severity: warning              # info | warning | critical
applies_to_roles: [web]              # ixtiyoriy; bo'sh = hamma rol
steps:                               # 1..5 ta, ketma-ket, bittadan
  - type: service.restart            # faqat ro'yxatdan o'tgan buyruq turi (docs/actions.md)
    params: {service: "{label}"}     # shablon: faqat {label} va {hostname}
post_check:                          # ixtiyoriy (diagnostika uchun yo'q)
  within_seconds: 180
  expect: alert_resolved             # yoki:
  # expect: {metric: disk.used_percent, label: "{label}", op: "<", value: 85, for_seconds: 30}
cooldown_seconds: 120                # (playbook, server, label) bo'yicha
max_runs_per_hour: 3                 # (playbook, server) bo'yicha
approval_timeout_seconds: 600        # faqat L3 uchun (majburiy)
```

## Xavfsizlik qoidalari (kod bilan majburlanadi)
1. **Faqat tipli amallar.** `shell`, "buyruq matni" yo'q. Noma'lum tur yoki yomon parametr = fayl yaroqsiz.
2. **Shablon — ma'lumot, kod emas.** Faqat `{label}`, `{hostname}`; boshqa `{...}` yoki juft bo'lmagan qavs = xato.
   Almashtirilgan qiymat parametr validatsiyasidan qayta o'tadi: `label = "nginx; reboot"` → `skipped: invalid_params`.
3. **Xavf pastki chegarasi:** `process.kill_top` ≥ L3, `disk.cleanup` ≥ L2.
4. **L3 majburiy `approval_timeout_seconds`**; L1/L2 da uni berib bo'lmaydi.
5. **Agent siyosati baribir hal qiladi** (default-deny, `agent.yml`): playbook ruxsat etilmagan narsani bajara olmaydi.
6. Metrik post-check uchun `for_seconds + 15 < within_seconds` (aks holda hech qachon o'tmaydi) — yuklashda tekshiriladi.
7. `post_check` bo'lmagan playbook (masalan diagnostika) circuit breaker hisobiga kirmaydi.

## Yangi playbook qo'shish
1. `deploy/playbooks/<nom>.yml` yozing; 2. `uv run python -c "from pathlib import Path; from app.responder.playbooks import load_playbooks; load_playbooks(Path('../deploy/playbooks'))"` (backend/ ichida) bilan tekshiring;
3. `restart responder`; 4. `playbooks list` da `VER`/`ENABLED` ni tekshiring; 5. avval testbedda `fault.sh` bilan sinang.

## Standart playbook'lar
| key | xavf | trigger | qadam | post-check |
|---|---|---|---|---|
| `restart_failed_service` | L1 | `service_down` | `service.restart {label}` | alert yopildi (180 s) |
| `cleanup_old_logs` | L2 | `disk_warn`/`disk_crit`, label `/data`, rol `web` | `disk.cleanup /data, 60 daq, *.log` | `disk.used_percent{/data} < 85` 30 s |
| `collect_diagnostics` | L1 | istalgan qoida, ≥ warning | `diagnostics.collect` | yo'q (natija action'ga/insidentga biriktiriladi) |
| `kill_cpu_hog` | L3 | `cpu_high`, rol `web` | `process.kill_top cpu` | alert yopildi (240 s) |
| `kill_mem_hog` | L3 | `mem_high`, rol `web` | `process.kill_top mem` | alert yopildi (240 s) |

## Operator
```
python -m app.cli playbooks list | show <key> | enable <key> | disable <key>
python -m app.cli actions list [--status S] [--hostname H]    # skipped sabablari ham shu yerda
python -m app.cli actions show <id>                            # reja (dry-run), buyruqlar, audit
python -m app.cli actions approve <id> | reject <id>           # Telegram'ga zaxira
python -m app.cli servers resume-auto --hostname H             # circuit breaker'ni tiklash
python -m app.cli incidents timeline [<id>]                    # MTTD/MTTR jadvali
```
`skipped` sabablari: `kill_switch`, `alert_stale`, `server_inactive`, `maintenance`, `circuit_breaker`,
`server_offline`, `cooldown`, `rate_limit`, `invalid_params: ...`, `dry-run: ...`.

## Kill switch
`.env` da `AUTOREMEDIATION_ENABLED=false`, so'ng `docker compose --env-file .env -f deploy/docker-compose.yml up -d responder`
(konteyner qayta yaratiladi). Alert'lar baribir aniqlanadi; har moslashuv `skipped (kill_switch)` bo'lib yoziladi.
