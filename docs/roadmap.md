# Yo'l xaritasi

| Bosqich | Mazmun |
|---|---|
| **Stage 0** | Poydevor: monorepo, FastAPI skeleti, `/health`, Alembic, Docker Compose, testlar |
| **Stage 1** ✅ | Ma'lumotlar modeli (servers, metrics, alerts, incidents, playbooks, actions, audit_logs), migratsiyalar, kunlik partitsiyalar |
| **Stage 2** ✅ | Agent (psutil/cgroup, 15 s, token), metrika qabul qilish API, maintenance loop, server enrollment CLI, 3 konteynerli testbed |
| **Stage 3** (joriy) | Statik aniqlash (YAML qoidalar), alert/insident'lar, Telegram bildirishnomalar (outbox), fault.sh, operator CLI. Keyingi: adaptiv chegaralar → Isolation Forest + disk prognozi |
| **Stage 4** | Response engine: YAML playbook, L1/L2/L3, dry-run, post-check, audit |
| **Stage 5** | Telegram bot (L3 tasdiqlash) va web dashboard |
| **Stage 6** | Fault injection (testbed Stage 2 da qurilgan), MTTD/MTTR o'lchovlari, yakuniy baholash |

Ixtiyoriy: `modules/security` (Suricata) — asosiy yo'l xaritasiga kirmaydi.
