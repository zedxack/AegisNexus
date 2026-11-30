# Adaptiv aniqlash — foydalanish (ADR 0008)

* Konfiguratsiya: `deploy/rules/adaptive.yml` (tahrirdan keyin `analyzer` ni qayta ishga tushiring).
  Noto'g'ri fayl — analyzer ishga tushmaydi (exit 2). `ADAPTIVE_ENABLED=false` — faqat static qoidalar.
* Kalitlar: `cpu_anomaly`, `mem_anomaly`, `disk_anomaly`, `mem_drift`, `service_flapping`
  (`detector='adaptive'`, severity `warning`).
* Holatni ko'rish: `python -m app.cli detectors show [--detector KEY] [--hostname H]`.
* Qayta hisoblash: analyzer'ni to'xtating, so'ng `python -m app.cli detectors rebuild --hours 24`.
* Responder: adaptiv alert faqat `diagnostics.collect` (L1) playbook'ini ishga tushiradi.
* Parametrlar boshlang'ich (tuning'dan oldin) — yakuniy qiymatlar 2-fazada tanlanadi.
