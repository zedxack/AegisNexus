# Yo'l xaritasi

| Bosqich | Mazmun |
|---|---|
| **Stage 0** | Poydevor: monorepo, FastAPI skeleti, `/health`, Alembic, Docker Compose, testlar |
| **Stage 1** | Ma'lumotlar modeli (servers, metrics, alerts, incidents, playbooks, actions, audit_logs), migratsiyalar, metrika qabul qilish API |
| **Stage 2** | Agent (psutil, 15 s, HTTPS + token) |
| **Stage 3** | Analyzer: statik → adaptiv chegaralar → Isolation Forest + disk prognozi |
| **Stage 4** | Response engine: YAML playbook, L1/L2/L3, dry-run, post-check, audit |
| **Stage 5** | Telegram bot (L3 tasdiqlash) va web dashboard |
| **Stage 6** | Testbed (web/db/file konteynerlari), fault injection, MTTD/MTTR o'lchovlari, yakuniy baholash |

Ixtiyoriy: `modules/security` (Suricata) — asosiy yo'l xaritasiga kirmaydi.
