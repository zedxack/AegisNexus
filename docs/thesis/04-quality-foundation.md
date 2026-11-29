# Stage 4 — Sifat poydevori va Stage 3 tuzatishlari

## Muammo
Tizim eksperimentlar uchun asos bo'ladi, shuning uchun natijalar **takrorlanadigan** va kod
**tekshiriladigan** bo'lishi kerak. Stage 3 da ikki kamchilik ham aniqlangan edi:
(1) backend qayta ishga tushganda kechikkan serverlar darhol `offline` deb belgilanishi (yolg'on
`server_offline` alert + Telegram xabari); (2) seriyasi yo'qolgan (masalan, mount yoki xizmat
hisobotdan chiqib ketgan) alert abadiy `firing` qolishi.

## Tanlangan yondashuv va muqobillar
- **Startup grace:** offline tekshiruvi jarayon boshlanganidan `OFFLINE_AFTER_SECONDS` + bitta
  tekshiruv intervali o'tgach boshlanadi. Muqobil: `last_seen_at` ni startda "yangilash" —
  bu haqiqiy ma'lumotni buzadi (agent haqiqatan jim bo'lsa ham online ko'rinadi); tanlanmadi.
- **Eskirgan alertlarni yopish:** server `online` bo'lib, alert seriyasida
  `STALE_ALERT_SECONDS` (600 s) davomida namuna bo'lmasa — `details.reason = "no_data"` bilan
  yopiladi, audit yoziladi. Muqobil: alertni abadiy ochiq qoldirish (operatorni chalg'itadi) yoki
  `for_seconds` dan keyin darhol yopish (ma'lumot yo'qligi ≠ muammo yo'qligi); ikkalasi ham rad etildi.
  Server `offline` bo'lsa tegilmaydi: buni `server_offline` qoidasi boshqaradi.
- **Statik tiplar:** mypy `strict = true` (backend `app/`, agent `aegis_agent/`),
  modul bo'yicha istisnolarsiz; Pydantic uchun `pydantic.mypy` plagini. Haqiqiy xatolar tuzatildi
  (jami 4 + 15 ta), `# type: ignore` dan foydalanilmadi (bittasi ortiqcha bo'lib chiqib olib tashlandi).
- **CI (GitHub Actions):** lint, typecheck, test (Compose stack — mahalliy `make up` bilan bir xil,
  mock'larsiz), security (pip-audit + gitleaks to'liq tarix), Trivy (bloklamaydi, hisobot).
- **pre-commit:** ruff, ruff-format, check-yaml, end-of-file-fixer, trailing-whitespace,
  large-files, shellcheck, gitleaks — xatolar commit'dan oldin ushlanadi.
- **Ish jarayoni:** branch → PR → CI → review → merge → tag (`docs/workflow.md`); mustaqil
  `reviewer` subagent PR'dan oldin diffni ko'rib chiqadi.

## Amalga oshirish
`engine._resolve_stale_alerts`, `maintenance.run_maintenance` (grace), `Settings.stale_alert_seconds`,
`.github/workflows/ci.yml`, `.pre-commit-config.yaml`, `[tool.mypy]`, `.claude/` sozlamalari,
Dependabot, CHANGELOG, PR shabloni. Yangi testlar: `test_stale_firing_alert_resolved_as_no_data`,
`test_stale_alert_kept_while_server_not_online`, `test_offline_job_waits_for_startup_grace`.

## O'lchangan natijalar (2026-11-29, testbed, bir martalik)
- **Testlar:** backend 99 ta, agent 26 ta o'tdi. Qamrov (pytest-cov, qatorlar bo'yicha):
  backend 87 %, agent 76 %.
- **Startup grace:** backend 76 s to'xtatilib (har uch agent `offline_after` = 60 s dan uzoq
  jim qoldi) qayta ishga tushirildi; keyingi ~125 s ichida `server.*` / `alert.*` audit
  yozuvlari **0 ta**, `server_offline` alert **0 ta**, yangi bildirishnoma **0 ta**; uch server ham `online`.
- **Spike filtri (web-01, cpu_high: >90 %, 60 s):** 25 s li yuklama — chegaradan oshgan
  namuna **1 ta** (100,0 %; qo'shnilari 2,8 % va 68,5 %), alert **yo'q**. 90 s li yuklama —
  ketma-ket 6 namuna 94,0–100,0 %, `cpu_high` birinchi buzuvchi namunadan (14:08:48) ~67 s
  keyin (14:09:55) ochildi, yuklama tugagach (14:10:04) ~82 s da, 14:11:26 da yopildi.
- **Xotira (mem_high, >90 %, 60 s):** fault.sh mem konteyner limitining ~93 % ini oldi
  (208 MiB / 256 MiB); mem.percent 93,1 %; alert birinchi namunadan 68 s keyin (14:11:56) ochildi.
- **Disk (/data, 32 MB tmpfs):** 100 %; `disk_warn` va `disk_crit` birinchi buzuvchi namunadan
  (14:13:18) 39 s keyin (14:13:57) ochildi, insident `critical` ga ko'tarildi.

## Cheklovlar
- Yuqoridagilar bitta martalik tajriba; takrorlanish soni kichik — statistik xulosa emas.
- Qamrov foizi — qator qamrovi; mantiqiy to'liqlikni kafolatlamaydi. Analyzer `__main__` va
  notifier tarmoq yo'llari qisman qoplangan.
- CI ning "test" ishi bitta GitHub runnerda ishlaydi; vaqt/resurs cheklovlari mahalliy
  mashinadan farq qiladi.
