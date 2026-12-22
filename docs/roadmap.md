# Yo'l xaritasi

| Bosqich | Mazmun |
|---|---|
| **Stage 0** ✅ | Poydevor: monorepo, FastAPI skeleti, `/health`, Alembic, Docker Compose, testlar |
| **Stage 1** ✅ | Ma'lumotlar modeli (servers, metrics, alerts, incidents, playbooks, actions, audit_logs), migratsiyalar, kunlik partitsiyalar |
| **Stage 2** ✅ | Agent (psutil/cgroup, 15 s, token), metrika qabul qilish API, maintenance loop, server enrollment CLI, 3 konteynerli testbed |
| **Stage 3** ✅ | Statik aniqlash (YAML qoidalar), alert/insident'lar, Telegram bildirishnomalar (outbox), fault.sh, operator CLI |
| **Stage 4** ✅ | Sifat poydevori: Stage 3 tuzatishlari (eskirgan alert'lar, startup grace), CI (GitHub Actions), mypy strict, pre-commit, Dependabot, CHANGELOG, workflow, Claude Code sozlamalari, thesis yozuvlari |
| **Stage 5** ✅ | Agent buyruq kanali: pull modeli, at-most-once lease, ikki qavatli allowlist, 4 ta tipli amal (diagnostika, servis restart, disk tozalash, kill_top), natija qaytarish, audit |
| **Stage 6** ✅ | Playbook engine (`responder`, ADR 0006): YAML playbook, xavf darajalari L1 (avto) / L2 (avto+xabar) / L3 (Telegram tasdig'i), dry-run, post-check, audit |
| **Stage 7** ✅ | Baholash freymvorki: eksperiment runner, ground truth, MTTD/MTTR, precision/recall — baseline (statik qoidalar) |
| **Stage 8** ✅ | Adaptiv aniqlash: EWMA / 3σ, kunlik mavsumiylik |
| **Stage 9** ✅ | ML: Isolation Forest, disk to'lish prognozi |
| **Stage 10** ✅ | Autentifikatsiya + REST API (10a, ADR 0010) + web dashboard (10b: React, `frontend/`) |
| **Stage 11** ✅ | Lokal LLM tushuntirishlari (o'zbekcha) + playbook o'rganish |
| **Stage 12** (joriy) | Mustahkamlash (HTTPS, non-root, backup) + yakuniy eksperimentlar + himoya demosi |

Ixtiyoriy: `modules/security` (Suricata) — asosiy yo'l xaritasiga kirmaydi.
