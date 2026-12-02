# 08 — Adaptiv aniqlash: tuning va parametrlarni muzlatish (Stage 8, 2a-faza)

> Holat: **2a-faza** (tuning + muzlatish, 1–7-bo'limlar) va **2b-faza** (test to'plami, 8-bo'lim) tugadi.
> 1–7-bo'limdagi raqamlar `experiments/results/tuning-01a23039/`, 8-bo'limdagi raqamlar
> `experiments/results/stage8-2b/` dan olingan (`python -m app.experiments compare ...`).

## 1. Protokol (oldindan e'lon qilingan)
Tanlash qoidasi (to'r, maqsad funksiyasi, tie-break, FP/soat ≤ 0.5) tuning ma'lumotlaridan oldin alohida
commit sifatida yozilgan (`741faa8`, `docs/adaptive.md`). Tuning to'plami `experiments/plans/tuning.yml` —
baseline bilan bir xil nosozlik turlari, lekin boshqa intensivlik/davomiylik/burst shakli
(cpu 45 % × 420 s, mem-leak 65 % × 600 s, disk-trend 60 % × 420 s, flap 15/25 s × 300 s, salbiy: 420 s va
4×20 s burst). Baseline natijalari tuning davomida ko'rilmadi; replay vositasi baseline bilan kesishgan
oynani rad etadi (testlangan).

## 2. Tuning yugurishi
* Run `01a23039`, `detection`, REPEAT=3, adaptiv yoqilgan (boshlang'ich parametrlar), 18/18 injeksiya
  bajarilgan, to'xtatilgan/uzilgan oynalar yo'q. Davomiyligi 06:10:05–08:43:02 UTC (2.55 soat).
* Soak: loadgen epoch-fazaga o'tkazilib qayta ishga tushirildi (04:58 UTC), yugurishgacha ≈ 72 daqiqa
  nosozliksiz `normal` yuk. Replay oynasi shu paytdan boshlanadi.
* Toza vaqt (nosozlik oynalari + 60 s tolerantlikdan tashqari) = **0.895 soat**.
* Jonli adaptiv alertlar (boshlang'ich parametr): **15** (service_flapping 6, cpu_anomaly 3,
  disk_anomaly 3, mem_drift 3), static'ga qo'shimcha.

## 3. Replay: jonli bilan solishtirish
* Jonli va replay yo'li bitta `detectors.advance()` ni chaqiradi; sintetik ma'lumotda haqiqiy analyzer
  tsikli (Postgres) va replay aynan bir xil alertlar beradi (`tests/test_adaptive_replay_live.py`).
* Haqiqiy tuning yugurishida (boshlang'ich parametr): jonli 15 alert, replay 15 alert, bir-biriga
  1:1 mos (qator va qoida bo'yicha). Boshlanish vaqti farqi (jonli − replay): flapping +1…+4 s,
  cpu +7…+10 s, disk −0…+15 s, **mem_drift +27…+46 s**. Tsikl kechikishi (≤ 15 s) dan kattasi — jonli
  detektor yugurishga o'zining oldingi holati/backfill bilan kirgan, replay esa soak boshidan toza
  boshlagan (mem_drift bazasi sekin, shuning uchun sezgir). Bu **tenglik emas**, faqat izchillik tekshiruvi.

## 4. To'r natijalari (243 konfiguratsiya, hammasi)
Ustunlar: R = topilgan nozik injeksiyalar (12 tadan), turlar bo'yicha (cpu-sustained, disk-trend,
mem-leak, service-flap; har biri 3 dan), FP = bog'lanmagan adaptiv alertlar, alertlar = TP+FP.
Tartib: avval FP ≤ 0.5/soat bo'lganlar (qoida bo'yicha), keyin qolganlari.

| # | k | alpha | for_s | sigma× | h | R | cpu-sustained | disk-trend | mem-leak | service-flap | FP | FP/soat | alertlar | FP≤X |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 4 | 0.01 | 60 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha | **← tanlangan**
| 2 | 4 | 0.01 | 30 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 3 | 4 | 0.01 | 60 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 4 | 4 | 0.01 | 60 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 5 | 4 | 0.01 | 60 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 6 | 4 | 0.01 | 60 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 7 | 4 | 0.01 | 120 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 8 | 3 | 0.03 | 60 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 9 | 4 | 0.01 | 30 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 10 | 4 | 0.01 | 30 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 11 | 4 | 0.01 | 30 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 12 | 4 | 0.01 | 30 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 13 | 4 | 0.01 | 60 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 14 | 4 | 0.01 | 60 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 15 | 4 | 0.01 | 60 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 16 | 4 | 0.01 | 60 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 17 | 4 | 0.01 | 120 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 18 | 4 | 0.01 | 120 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 19 | 4 | 0.01 | 120 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 20 | 4 | 0.01 | 120 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 21 | 5 | 0.005 | 60 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 22 | 3 | 0.03 | 60 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 23 | 3 | 0.03 | 60 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 24 | 3 | 0.03 | 60 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 25 | 3 | 0.03 | 60 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 26 | 3 | 0.03 | 120 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 27 | 4 | 0.01 | 30 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 28 | 4 | 0.01 | 30 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 29 | 4 | 0.01 | 30 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 30 | 4 | 0.01 | 30 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 31 | 4 | 0.01 | 120 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 32 | 4 | 0.01 | 120 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 33 | 4 | 0.01 | 120 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 34 | 4 | 0.01 | 120 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 35 | 5 | 0.005 | 30 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 36 | 5 | 0.005 | 60 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 37 | 5 | 0.005 | 60 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 38 | 5 | 0.005 | 60 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 39 | 5 | 0.005 | 60 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 40 | 5 | 0.005 | 120 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 41 | 3 | 0.03 | 30 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 42 | 3 | 0.03 | 60 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 43 | 3 | 0.03 | 60 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 44 | 3 | 0.03 | 60 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 45 | 3 | 0.03 | 60 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 46 | 3 | 0.03 | 120 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 47 | 3 | 0.03 | 120 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 48 | 3 | 0.03 | 120 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 49 | 3 | 0.03 | 120 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 50 | 5 | 0.005 | 30 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 51 | 5 | 0.005 | 30 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 52 | 5 | 0.005 | 30 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 53 | 5 | 0.005 | 30 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 54 | 5 | 0.005 | 60 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 55 | 5 | 0.005 | 60 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 56 | 5 | 0.005 | 60 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 57 | 5 | 0.005 | 60 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 58 | 5 | 0.005 | 120 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 59 | 5 | 0.005 | 120 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 60 | 5 | 0.005 | 120 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 61 | 5 | 0.005 | 120 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 62 | 3 | 0.03 | 30 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 63 | 3 | 0.03 | 30 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 64 | 3 | 0.03 | 120 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 65 | 3 | 0.03 | 120 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 66 | 3 | 0.03 | 120 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 67 | 3 | 0.03 | 120 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 68 | 5 | 0.005 | 30 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 69 | 5 | 0.005 | 30 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 70 | 5 | 0.005 | 30 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 71 | 5 | 0.005 | 30 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 72 | 5 | 0.005 | 120 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 73 | 5 | 0.005 | 120 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 74 | 5 | 0.005 | 120 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 75 | 5 | 0.005 | 120 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 15 | ha |
| 76 | 3 | 0.01 | 60 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 77 | 4 | 0.005 | 60 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 78 | 3 | 0.005 | 60 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 79 | 3 | 0.01 | 60 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 80 | 3 | 0.01 | 60 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 81 | 3 | 0.01 | 60 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 82 | 3 | 0.01 | 60 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 83 | 3 | 0.01 | 120 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 84 | 4 | 0.005 | 30 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 85 | 4 | 0.005 | 60 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 86 | 4 | 0.005 | 60 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 87 | 4 | 0.005 | 60 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 88 | 4 | 0.005 | 60 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 89 | 4 | 0.005 | 120 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 90 | 3 | 0.005 | 30 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 91 | 3 | 0.005 | 60 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 92 | 3 | 0.005 | 60 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 93 | 3 | 0.005 | 60 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 94 | 3 | 0.005 | 60 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 95 | 3 | 0.005 | 120 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 96 | 3 | 0.01 | 30 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 97 | 3 | 0.01 | 60 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 98 | 3 | 0.01 | 60 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 99 | 3 | 0.01 | 60 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 100 | 3 | 0.01 | 60 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 101 | 3 | 0.01 | 120 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 102 | 3 | 0.01 | 120 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 103 | 3 | 0.01 | 120 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 104 | 3 | 0.01 | 120 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 105 | 4 | 0.005 | 30 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 106 | 4 | 0.005 | 30 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 107 | 4 | 0.005 | 30 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 108 | 4 | 0.005 | 30 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 109 | 4 | 0.005 | 60 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 110 | 4 | 0.005 | 60 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 111 | 4 | 0.005 | 60 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 112 | 4 | 0.005 | 60 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 113 | 4 | 0.005 | 120 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 114 | 4 | 0.005 | 120 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 115 | 4 | 0.005 | 120 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 116 | 4 | 0.005 | 120 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 117 | 3 | 0.005 | 30 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 118 | 3 | 0.005 | 30 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 119 | 3 | 0.005 | 30 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 120 | 3 | 0.005 | 30 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 121 | 3 | 0.005 | 60 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 122 | 3 | 0.005 | 60 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 123 | 3 | 0.005 | 60 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 124 | 3 | 0.005 | 60 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 125 | 3 | 0.005 | 120 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 126 | 3 | 0.005 | 120 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 127 | 3 | 0.005 | 120 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 128 | 3 | 0.005 | 120 | 2 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 129 | 3 | 0.01 | 30 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 130 | 3 | 0.01 | 30 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 131 | 3 | 0.01 | 120 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 132 | 3 | 0.01 | 120 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 133 | 3 | 0.01 | 120 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 134 | 3 | 0.01 | 120 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 135 | 4 | 0.005 | 30 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 136 | 4 | 0.005 | 30 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 137 | 4 | 0.005 | 30 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 138 | 4 | 0.005 | 30 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 139 | 4 | 0.005 | 120 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 140 | 4 | 0.005 | 120 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 141 | 4 | 0.005 | 120 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 142 | 4 | 0.005 | 120 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 143 | 3 | 0.005 | 30 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 144 | 3 | 0.005 | 30 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 145 | 3 | 0.005 | 30 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 146 | 3 | 0.005 | 30 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 147 | 3 | 0.005 | 120 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 148 | 3 | 0.005 | 120 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 149 | 3 | 0.005 | 120 | 2 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 150 | 3 | 0.005 | 120 | 2 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 18 | ha |
| 151 | 5 | 0.01 | 60 | 1 | 12 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 152 | 5 | 0.01 | 30 | 1 | 12 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 153 | 5 | 0.01 | 60 | 0.5 | 12 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 154 | 5 | 0.01 | 60 | 1 | 6 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 155 | 5 | 0.01 | 60 | 1 | 8 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 156 | 5 | 0.01 | 120 | 1 | 12 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 157 | 5 | 0.01 | 30 | 0.5 | 12 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 158 | 5 | 0.01 | 30 | 1 | 6 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 159 | 5 | 0.01 | 30 | 1 | 8 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 160 | 5 | 0.01 | 60 | 0.5 | 6 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 161 | 5 | 0.01 | 60 | 0.5 | 8 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 162 | 5 | 0.01 | 120 | 0.5 | 12 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 163 | 5 | 0.01 | 120 | 1 | 6 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 164 | 5 | 0.01 | 120 | 1 | 8 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 165 | 5 | 0.01 | 30 | 0.5 | 6 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 166 | 5 | 0.01 | 30 | 0.5 | 8 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 167 | 5 | 0.01 | 120 | 0.5 | 6 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 168 | 5 | 0.01 | 120 | 0.5 | 8 | 11/12 | 2/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 14 | ha |
| 169 | 5 | 0.01 | 60 | 2 | 12 | 10/12 | 1/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 13 | ha |
| 170 | 5 | 0.01 | 30 | 2 | 12 | 10/12 | 1/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 13 | ha |
| 171 | 5 | 0.01 | 60 | 2 | 6 | 10/12 | 1/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 13 | ha |
| 172 | 5 | 0.01 | 60 | 2 | 8 | 10/12 | 1/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 13 | ha |
| 173 | 5 | 0.01 | 120 | 2 | 12 | 10/12 | 1/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 13 | ha |
| 174 | 5 | 0.01 | 30 | 2 | 6 | 10/12 | 1/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 13 | ha |
| 175 | 5 | 0.01 | 30 | 2 | 8 | 10/12 | 1/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 13 | ha |
| 176 | 5 | 0.01 | 120 | 2 | 6 | 10/12 | 1/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 13 | ha |
| 177 | 5 | 0.01 | 120 | 2 | 8 | 10/12 | 1/3 | 3/3 | 3/3 | 3/3 | 0 | 0.00 | 13 | ha |
| 178 | 4 | 0.03 | 60 | 1 | 12 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 179 | 4 | 0.03 | 30 | 1 | 12 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 180 | 4 | 0.03 | 60 | 0.5 | 12 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 181 | 4 | 0.03 | 60 | 1 | 6 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 182 | 4 | 0.03 | 60 | 1 | 8 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 183 | 4 | 0.03 | 60 | 2 | 12 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 184 | 4 | 0.03 | 120 | 1 | 12 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 185 | 4 | 0.03 | 30 | 0.5 | 12 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 186 | 4 | 0.03 | 30 | 1 | 6 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 187 | 4 | 0.03 | 30 | 1 | 8 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 188 | 4 | 0.03 | 30 | 2 | 12 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 189 | 4 | 0.03 | 60 | 0.5 | 6 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 190 | 4 | 0.03 | 60 | 0.5 | 8 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 191 | 4 | 0.03 | 60 | 2 | 6 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 192 | 4 | 0.03 | 60 | 2 | 8 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 193 | 4 | 0.03 | 120 | 0.5 | 12 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 194 | 4 | 0.03 | 120 | 1 | 6 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 195 | 4 | 0.03 | 120 | 1 | 8 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 196 | 4 | 0.03 | 120 | 2 | 12 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 197 | 4 | 0.03 | 30 | 0.5 | 6 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 198 | 4 | 0.03 | 30 | 0.5 | 8 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 199 | 4 | 0.03 | 30 | 2 | 6 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 200 | 4 | 0.03 | 30 | 2 | 8 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 201 | 4 | 0.03 | 120 | 0.5 | 6 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 202 | 4 | 0.03 | 120 | 0.5 | 8 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 203 | 4 | 0.03 | 120 | 2 | 6 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 204 | 4 | 0.03 | 120 | 2 | 8 | 9/12 | 3/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 12 | ha |
| 205 | 5 | 0.03 | 60 | 1 | 12 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 206 | 5 | 0.03 | 30 | 1 | 12 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 207 | 5 | 0.03 | 60 | 0.5 | 12 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 208 | 5 | 0.03 | 60 | 1 | 6 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 209 | 5 | 0.03 | 60 | 1 | 8 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 210 | 5 | 0.03 | 60 | 2 | 12 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 211 | 5 | 0.03 | 120 | 1 | 12 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 212 | 5 | 0.03 | 30 | 0.5 | 12 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 213 | 5 | 0.03 | 30 | 1 | 6 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 214 | 5 | 0.03 | 30 | 1 | 8 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 215 | 5 | 0.03 | 30 | 2 | 12 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 216 | 5 | 0.03 | 60 | 0.5 | 6 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 217 | 5 | 0.03 | 60 | 0.5 | 8 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 218 | 5 | 0.03 | 60 | 2 | 6 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 219 | 5 | 0.03 | 60 | 2 | 8 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 220 | 5 | 0.03 | 120 | 0.5 | 12 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 221 | 5 | 0.03 | 120 | 1 | 6 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 222 | 5 | 0.03 | 120 | 1 | 8 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 223 | 5 | 0.03 | 120 | 2 | 12 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 224 | 5 | 0.03 | 30 | 0.5 | 6 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 225 | 5 | 0.03 | 30 | 0.5 | 8 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 226 | 5 | 0.03 | 30 | 2 | 6 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 227 | 5 | 0.03 | 30 | 2 | 8 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 228 | 5 | 0.03 | 120 | 0.5 | 6 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 229 | 5 | 0.03 | 120 | 0.5 | 8 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 230 | 5 | 0.03 | 120 | 2 | 6 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 231 | 5 | 0.03 | 120 | 2 | 8 | 7/12 | 1/3 | 0/3 | 3/3 | 3/3 | 0 | 0.00 | 10 | ha |
| 232 | 3 | 0.03 | 30 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 16 | yo'q |
| 233 | 3 | 0.03 | 30 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 16 | yo'q |
| 234 | 3 | 0.03 | 30 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 16 | yo'q |
| 235 | 3 | 0.03 | 30 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 16 | yo'q |
| 236 | 3 | 0.03 | 30 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 16 | yo'q |
| 237 | 3 | 0.03 | 30 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 16 | yo'q |
| 238 | 3 | 0.01 | 30 | 1 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 19 | yo'q |
| 239 | 3 | 0.01 | 30 | 0.5 | 12 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 19 | yo'q |
| 240 | 3 | 0.01 | 30 | 1 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 19 | yo'q |
| 241 | 3 | 0.01 | 30 | 1 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 19 | yo'q |
| 242 | 3 | 0.01 | 30 | 0.5 | 6 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 19 | yo'q |
| 243 | 3 | 0.01 | 30 | 0.5 | 8 | 12/12 | 3/3 | 3/3 | 3/3 | 3/3 | 1 | 1.12 | 19 | yo'q |

## 5. Tanlash va nima uchun
* Cheklovni 231/243 konfiguratsiya qanoatlantirdi (FP/soat ≤ 0.5). Zaxira qoida kerak bo'lmadi.
* Eng yuqori recall 12/12 (Wilson 95 % oraliq 0.76–1.00): 162 konfiguratsiya. Ulardan 12 tasida 1 ta FP
  bor (1.12/soat > X) — hammasi `k=3, for_seconds=30`; ular chiqarib tashlandi.
* 150 konfiguratsiyada R=12/12 va FP=0; ulardan **75 tasi eng kam alert (15)** beradi (qolgani 18).
  75 ta tengdan **eng sodda** (boshlang'ichdan eng kam farq) = boshlang'ich parametrlarning o'zi.
* **Tanlangan (muzlatilgan): k=4, alpha=0.01, for_seconds=60, sigma×1, h=12** — natija: R=12/12,
  FP=0 (0.00/soat), 15 alert. `deploy/rules/adaptive.yml` qiymatlari o'zgarmadi, lekin endi "tuning'dan
  o'tgan" va `tests/test_adaptive_frozen.py` ularni `selection.json` bilan bog'laydi.

## 6. Cheklovlar va yomon konfiguratsiyalar (halol)
* **Tuning to'plami kuchsiz farqlaydi.** 150/243 konfiguratsiya mukammal (12/12, FP=0); tanlov asosan
  tie-break qoidasiga tayandi, ma'lumotdagi "qaysi biri yaxshiroq" signaliga emas. Bu — tuning
  to'plamining nozik nosozliklari (cpu +45 %, mem 65 %, disk 60 %) boshlang'ich detektor uchun
  yetarlicha aniq bo'lgani natijasi (shift effekti). Yakuniy bahoni faqat test to'plami beradi.
* **`h` (CUSUM) ma'lumotda aniqlanmadi**: 81 ta juftlikning birortasida natija h∈{6,8,12} ga bog'liq emas
  (`h=12` sintetik ARL bilan asoslangan, 2.3-bo'lim ADR 0008). Tuning'da h bo'yicha "dalil" yo'q.
* **Sezgir joylar:** `alpha=0.03` va `k≥4` — `disk_anomaly` yo'qoladi (disk-trend 0/3: tez o'rganuvchi baza o'sishni
  o'ziga singdiradi; R 9/12 yoki 7/12), `k=5` — cpu 3 dan 2 ga (sigma×2 da 1 ga) tushadi, `k=3, for=30`
  bitta yolg'on alert beradi. Eng yomon: k=5, alpha=0.03 — R=7/12.
* Toza vaqt atigi 0.895 soat va 12 ta nozik injeksiya: FP/soat ning ishonchli ishonch oralig'i keng
  (0 ta FP ham ≈ 0–3.4 FP/soat bilan mos, "uchlik qoidasi"). Alertlar vaqti replay'da namuna vaqti
  (MTTD maqsadga kirmagan). `service_flapping` to'rga kirmaydi (qat'iy parametr).
* `mem_anomaly` tuning yugurishida bir marta ham ishlamadi: mem-leak ni faqat `mem_drift` (CUSUM) tutdi.
* Bitta tuning yugurishi, bitta soat/kun sharoiti; takrorlanuvchanlik uchun boshqa kunda ikkinchi
  tuning yugurishi kerak bo'lardi (o'lchanmagan).

## 7. Keyingi qadam (2a oxirida yozilgan)
Parametrlar muzlatildi; 2b-faza foydalanuvchi tasdig'idan keyin boshlandi (8-bo'lim).

## 8. 2b-faza: test to'plami (baseline.yml), arm A vs arm B

### 8.1 Dizayn va nima o'lchandi
* **Arm A** — Stage 7 run `01a22a70` (faqat static, detection, REPEAT=5). **Arm B** — run `01a23285`
  (aynan shu `baseline.yml`, detection, REPEAT=5, static + adaptiv, **muzlatilgan** parametrlar:
  k=4, alpha=0.01, for_seconds=60, sigma×1, h=12), commit `11c9532`. Jonli, 55/55 injeksiya bajarilgan,
  to'xtatilgan oyna yo'q, 6.74 soat.
* **Soak** (salbiy, nosozliksiz, `normal` yuk, adaptiv yoqilgan): run `01a233f8`. Reja: 6 segment × 70 daqiqa
  = 7 soat. **Uzilish:** 5-segment (`soak_db` rep 2) davomida noutbuk Windows'ga qayta yuklandi
  (~09:30 +05, ~04:30 UTC); runner tozalash bosqichi bajarilmadi. Qaror (foydalanuvchi): soak
  **davom ettirilmadi**; tahlil faqat 1–4-segmentdan (23:37:18 → 04:17:21 UTC, **4.67 soat**); 5-segment
  chiqarib tashlandi (5-segmentning reboot'gacha ~13 daqiqasida va undan keyingi tarixda DB'da hech qanday alert yo'q — so'rov bilan tekshirilgan, shuning uchun `finished_at` kesishi alert yo'qotmaydi). Soak boshlanishida adaptiv detektorlar isigan edi: analyzer holati arm B (6.7 soat) davomida to'xtovsiz saqlangan (bu bevosita o'lchanmagan, uzluksizlikdan xulosa). DB'da run `interrupted`, `finished_at` = 4-segment oxiri, sabab `config.interruption`
  ga yozilgan; analyzer/responder standart konfiguratsiyaga qo'lda qaytarildi (`restore_responder_defaults`).
  Reja qilingan 7 soat o'rniga 4.67 soat o'lchandi — FP/soat ishonch oralig'i shunga mos kengroq.
* Juftlash: (scenario, repetition) bo'yicha, ikkala arm'da bajarilgan nosozlik injeksiyalari (n=45:
  25 aniq + 20 nozik). Test: McNemar exact (diskordant juftlar ustida, ikki tomonlama binomial). **Mustaqillik farazi:** juftlar mustaqil deb olinadi, aslida takrorlar bir node'larda ketma-ket, detektor holati umumiy; shuning uchun p-qiymat aniqligi (1.9·10⁻⁶) shartli — ishonchli xulosa faqat "p < 0.001"; Poisson FP bahosi ham (bir epizoddagi alertlar klasterlanadi) optimistik bo'lishi mumkin.
  Recall CI — Wilson; MTTD — median va bootstrap 95 % CI (10 000 resample); FP/soat — aniq Poisson 95 %.
* **Qayta sozlash yo'q:** parametrlar 2a'da (tuning to'plamida, test natijasi ko'rilmasdan) muzlatilgan;
  arm B natijasini ko'rgandan keyin hech narsa o'zgartirilmagan. (Bu to'liq "toza held-out" degani emas — 8.5, 2-band.)

### 8.2 Natijalar (avtomatik jadvallar: `experiments/results/stage8-2b/summary.md`)

#### Umumiy (jonli arm'lar)

| Arm | Nosozliklar | Nozik | Aniq | Alertlar | FP | FP (salbiy) |
|---|---|---|---|---|---|---|
| A: static (Stage 7, live) | 25/45 | 0/20 | 25/25 | 40 | 0 | 0 |
| B: static+adaptive (live) | 45/45 | 20/20 | 25/25 | 89 | 0 | 0 |
| B static only | 25/45 | 0/20 | 25/25 | 40 | 0 | 0 |
| B adaptive only | 35/45 | 20/20 | 15/25 | 49 | 0 | 0 |

#### Stsenariy bo'yicha recall va MTTD (median [bootstrap 95 % CI], s)

| Stsenariy | A recall | B recall | B Wilson 95 % | B faqat adaptiv | MTTD A | MTTD B |
|---|---|---|---|---|---|---|
| db_mem_leak | 0/5 | 5/5 | [0.57; 1.00] | 5/5 | — | 113 [104; 135] s |
| db_service_flap | 0/5 | 5/5 | [0.57; 1.00] | 5/5 | — | 76 [72; 81] s |
| db_stop_service | 5/5 | 5/5 | [0.57; 1.00] | 0/5 | 43 [41; 49] s | 43 [33; 56] s |
| file_disk_trend | 0/5 | 5/5 | [0.57; 1.00] | 5/5 | — | 184 [179; 195] s |
| web_cpu_100 | 5/5 | 5/5 | [0.57; 1.00] | 5/5 | 88 [77; 95] s | 74 [67; 88] s |
| web_cpu_sustained | 0/5 | 5/5 | [0.57; 1.00] | 5/5 | — | 91 [80; 96] s |
| web_disk_full | 5/5 | 5/5 | [0.57; 1.00] | 5/5 | 41 [33; 45] s | 43 [31; 59] s |
| web_mem_high | 5/5 | 5/5 | [0.57; 1.00] | 5/5 | 74 [69; 88] s | 45 [42; 50] s |
| web_stop_service | 5/5 | 5/5 | [0.57; 1.00] | 0/5 | 43 [38; 46] s | 43 [40; 47] s |

#### Juftlashgan taqqoslash (scenario, repetition) — McNemar exact

* **all**: ikkalasi 25, faqat A 0, faqat B 20, hech biri 0 (n=45); McNemar exact p=1.9e-06.
* **subtle**: ikkalasi 0, faqat A 0, faqat B 20, hech biri 0 (n=20); McNemar exact p=1.9e-06.
* **obvious**: ikkalasi 25, faqat A 0, faqat B 0, hech biri 0 (n=25); McNemar exact p=1. Diskordant juftlar < 6: test ma'lumotsiz (n kichik).

#### B: har bir nosozlik turiga bog'langan alertlar (aniqlovchi bo'yicha)

* cpu: adaptive:cpu_anomaly ×5, static:cpu_high ×5
* cpu-sustained: adaptive:cpu_anomaly ×5
* disk: static:disk_crit ×5, static:disk_warn ×5, adaptive:disk_anomaly ×5
* disk-trend: adaptive:disk_anomaly ×5
* mem: adaptive:mem_drift ×5, adaptive:mem_anomaly ×5, static:mem_high ×5
* mem-leak: adaptive:mem_drift ×5, adaptive:mem_anomaly ×4
* service-flap: adaptive:service_flapping ×10
* stop-service: static:service_down ×20
* Bir nechta injeksiyaga bog'langan alertlar: 0

#### Yolg'on ijobiy (FP)

* Soak (segment 1–4): 0 ta FP / 4.67 soat → 0.00/soat, 95 % aniq Poisson [0.00; 0.79]
* A salbiy stsenariylar: 0 ta / 0.84 soat = 0.00/soat, 95 % aniq Poisson [0.00; 4.41]
* B salbiy stsenariylar: 0 ta / 0.83 soat = 0.00/soat, 95 % aniq Poisson [0.00; 4.42]
* B butun run: 0 ta / 6.74 soat = 0.00/soat, 95 % aniq Poisson [0.00; 0.55]
* B salbiy + soak: 0 ta / 5.50 soat = 0.00/soat, 95 % aniq Poisson [0.00; 0.67]

#### REPLAY (ikkilamchi tahlil; jonli o'lchov EMAS) va ablation

| Arm | Konfiguratsiya | Nosozlik | Nozik | cpu-sust. | mem-leak | disk-trend | flap | alertlar | FP |
|---|---|---|---|---|---|---|---|---|---|
| A | static + replay(all adaptive) | 42/45 | 17/20 | 2/5 | 5/5 | 5/5 | 5/5 | 86 | 0 |
| A | static only | 25/45 | 0/20 | 0/5 | 0/5 | 0/5 | 0/5 | 40 | 0 |
| A | replay adaptive ONLY (without static) | 32/45 | 17/20 | 2/5 | 5/5 | 5/5 | 5/5 | 46 | 0 |
| A | static + replay, WITHOUT cpu_anomaly | 40/45 | 15/20 | 0/5 | 5/5 | 5/5 | 5/5 | 79 | 0 |
| A | static + replay, WITHOUT mem_anomaly | 42/45 | 17/20 | 2/5 | 5/5 | 5/5 | 5/5 | 77 | 0 |
| A | static + replay, WITHOUT disk_anomaly | 37/45 | 12/20 | 2/5 | 5/5 | 0/5 | 5/5 | 76 | 0 |
| A | static + replay, WITHOUT mem_drift | 41/45 | 16/20 | 2/5 | 4/5 | 5/5 | 5/5 | 76 | 0 |
| A | static + replay, WITHOUT service_flapping | 37/45 | 12/20 | 2/5 | 5/5 | 5/5 | 0/5 | 76 | 0 |
| B | static + replay(all adaptive) | 44/45 | 19/20 | 4/5 | 5/5 | 5/5 | 5/5 | 88 | 0 |
| B | static only | 25/45 | 0/20 | 0/5 | 0/5 | 0/5 | 0/5 | 40 | 0 |
| B | replay adaptive ONLY (without static) | 34/45 | 19/20 | 4/5 | 5/5 | 5/5 | 5/5 | 48 | 0 |
| B | static + replay, WITHOUT cpu_anomaly | 40/45 | 15/20 | 0/5 | 5/5 | 5/5 | 5/5 | 79 | 0 |
| B | static + replay, WITHOUT mem_anomaly | 44/45 | 19/20 | 4/5 | 5/5 | 5/5 | 5/5 | 79 | 0 |
| B | static + replay, WITHOUT disk_anomaly | 39/45 | 14/20 | 4/5 | 5/5 | 0/5 | 5/5 | 78 | 0 |
| B | static + replay, WITHOUT mem_drift | 43/45 | 18/20 | 4/5 | 4/5 | 5/5 | 5/5 | 78 | 0 |
| B | static + replay, WITHOUT service_flapping | 39/45 | 14/20 | 4/5 | 5/5 | 5/5 | 0/5 | 78 | 0 |

* A jonli vs A+replay (juft): ikkalasi 25, faqat jonli A 0, faqat A+replay 17, hech biri 3 (n=45); McNemar exact p=1.5e-05.
* B: jonli adaptiv alertlar / replay: (49, 48)

### 8.3 Talqin (faqat raqamlar ruxsat bergan darajada)
* **Nozik nosozliklar:** static 0/20, static+adaptiv **20/20** (Wilson 95 %: 0.84–1.00) — **shu testbed va shu nosozlik sinflari uchun, detektorlar shu sinflarni ko'rgandan keyin loyihalangan** (8.5, 2-band). Juft taqqoslashda
  20 ta diskordant juftning hammasi B foydasiga, McNemar exact p = 1.9·10⁻⁶. Aniq nosozliklar: ikkala arm
  25/25, diskordant juft yo'q — bu yerda test ma'lumotsiz (farq yo'qligini ham, borligini ham ko'rsata olmaydi).
* **Nima uchun adaptiv topdi:** har bir nozik nosozlik mantiqan to'g'ri aniqlovchi bilan: cpu-sustained →
  `cpu_anomaly` 5/5; mem-leak → `mem_drift` 5/5 (+`mem_anomaly` 4/5); disk-trend → `disk_anomaly` 5/5;
  service-flap → `service_flapping` 5/5. Hech bir alert ikki injeksiyaga bog'lanmagan (8.2 dagi "aniqlovchi bo'yicha" ro'yxati). B'ning static
  alertlari A bilan bir xil (static-only 25/45, stsenariy bo'yicha ham bir xil) — bu ikki alohida vaqtdagi
  yugurish uchun izchillik tekshiruvi.
* **MTTD:** nozik nosozliklar uchun 76–184 s (A'da aniqlanmagan, taqqoslab bo'lmaydi). Aniq nosozliklarda
  ko'p stsenariyda o'zgarish yo'q (CI kesishadi); `web_mem_high` da median 74 → 45 s (CI [69; 88] va
  [42; 50] — kesishmaydi, lekin n=5), chunki adaptiv alert statikdan oldin chiqdi. Mumkin bo'lgan chalg'ituvchi omil: arm'lar turli vaqtda, loadgen fazasi va analyzer kodi o'zgargan (8.5, 1-band) — sabab tasdiqlanmagan.
* **Adaptiv yetmaydigan joy:** `stop-service` (0/10 adaptiv-only) — mo'ljallangan, uni static `service_down`
  tutadi; adaptiv static'ni almashtirmaydi, to'ldiradi.
* **Alert hajmi:** 40 → 89 (+49, hammasi bog'langan/TP). Bitta nosozlikka bir nechta alert (masalan `mem`:
  `mem_high` + `mem_anomaly` + `mem_drift`) — operator yuki oshadi; bu o'lchanmagan/hal qilinmagan
  (alert guruhlash — keyingi ish).
* **FP:** 0 ta, hamma joyda. Lekin ishonch chegarasi: salbiy stsenariylar 0.83 soat (yuqori chegara 4.4/soat),
  soak 4.67 soat (yuqori 0.79/soat), salbiy+soak 5.50 soat (yuqori **0.67/soat**), butun B run 6.74 soat
  (yuqori 0.55/soat). Tuning'dagi byudjet (≤ 0.5/soat) ma'lumot bilan **statistik jihatdan tasdiqlanmadi**:
  0.5 dan yuqori FP darajasini rad eta olmaymiz. Soak rejadagi 7 soatning 67 % ini tashkil etdi (reboot).

### 8.4 Replay (ikkilamchi, jonli o'lchov emas) va ablation
* Arm A ning yozilgan metrikalari ustidan muzlatilgan adaptiv parametrlar offline replay qilindi (bir xil
  injeksiyalar): static+replay 42/45, nozik 17/20 (static 0/20); A'ga nisbatan juft: faqat replay 17, p = 1.5·10⁻⁵.
  Jonli B (20/20) dan **past**. Sabablar: (1) replay har qatorni sovuq holatdan (70 daqiqa oldin) boshlaydi,
  jonli detektor soatlar davomida isigan. Tekshirildi (tadqiqiy diagnostika; `compare --lead-hours H --out <boshqa papka>` bilan takrorlanadi, asosiy natijalarga kirmagan):
  B uchun replay lead 1.17 soat → nozik 19/20 (cpu 4/5), lead 3 soat → 45/45, nozik 20/20 (cpu 5/5), jami 89 alert — jonli B bilan aynan bir xil (`--lead-hours 3`; natijalar arxivlangan: `experiments/results/stage8-2b/lead3h/`, `lead2.2h/`).
  (2) A uchun lead'ni oshirish yordam bermadi (nozik 17/20 qoldi; A'dan oldingi tarix boshqa eksperimentlar
  bilan ifloslangani uchun lead ≤ 2.2 soat sinaldi) — A'da loadgen fazasi hali epoch'ga bog'lanmagan edi
  (mavsumiy bucket'lar noto'g'ri), bu faraz sifatida, **tasdiqlanmagan**.
* B'ning jonli adaptiv alertlari 49, replay 48 (1 ta farq).
* **Ablation (replay):** har aniqlovchi alohida o'chirilganda yo'qotilgan: `cpu_anomaly` → cpu-sustained
  to'liq yo'qoladi (B: 4/5 → 0/5); `disk_anomaly` → disk-trend 5/5 → 0/5; `service_flapping` → flap 5/5 → 0/5;
  `mem_drift` → mem-leak 5/5 → 4/5 (qolganini `mem_anomaly` tutadi); `mem_anomaly` → recall o'zgarmaydi,
  faqat alertlar 88 → 79. Xulosa: `cpu_anomaly`, `disk_anomaly`, `service_flapping` o'z turi uchun **zarur** (bu
  testbed'da, replay'da); `mem_drift` va `mem_anomaly` bir-birini qisman qoplaydi (mem-leak uchun ortiqchalik).
  Cheklovlar: bu bittalik o'chirish (o'zaro ta'sirsiz), har tur n=5, sovuq-start replay (B: cpu 4/5, jonli 5/5);
  barcha konfiguratsiyada FP = 0.

### 8.5 Cheklovlar (halol)
1. **Ikki arm bir vaqtda emas:** A — 30 noyabr, B — 1–2 dekabr; orada loadgen fazasi o'zgargan (epoch'ga
   bog'langan), analyzer kodi o'zgargan. Static natijalarning bir xilligi (25/45, stsenariy bo'yicha) bu
   xavfni kamaytiradi, lekin yo'qotmaydi.
2. **Loyiha-test bog'liqligi:** adaptiv aniqlovchilar aynan shu nosozlik sinflari (cpu ~65 %, 20 s flap, sekin
   mem/disk o'sishi) kuzatilgandan keyin loyihalangan (ADR 0008 §1), tuning to'plami ham shu turlardan.
   20/20 — shu testbed va shu sinflar uchun; boshqa nosozlik turlari/real yuk uchun umumlashtirib bo'lmaydi.
3. **Tuning kuchsiz farqlagan edi** (6-bo'lim): 20/20 natijasi sozlash samarasi emas — muzlatilgan qiymatlar
   boshlang'ich qiymatlar. Natija detektor dizaynining, ya'ni usulning ta'siri.
4. **n kichik:** har stsenariy 5 takror (Wilson pastki chegarasi 0.57); aniq nosozliklarda diskordant
   juft yo'q; MTTD CI lar keng.
5. **FP:** 0 kuzatildi, lekin 5.5 soat toza vaqt bilan yuqori chegara 0.67/soat; soak 4.67/7 soat.
6. Testbed — 3 konteyner, sintetik yuk; mavsumiylik loadgen sinusi (900 s) — real 24 soatlik sikl emas.
7. Replay — jonli o'lchov emas (sovuq start, alert vaqti = namuna vaqti, A'da eski loadgen fazasi).
