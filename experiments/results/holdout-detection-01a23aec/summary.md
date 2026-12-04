# Holdout (jonli, bitta run `01a23aec`) — natijalar

Run: 2026-12-03T08:02:10.531447+00:00 → 2026-12-03T19:45:41.157410+00:00; injeksiyalar: 40; plan sha256 mos: **True**.
Alertlar detektor bo'yicha: {'adaptive': 25, 'forecast': 10, 'static': 10}; qoida bo'yicha: {'adaptive/mem_drift': 17, 'adaptive/mem_anomaly': 8, 'forecast/disk_forecast': 10, 'static/disk_warn': 10}.

Qo'llar bitta run alertlarini `detector` bo'yicha filtrlash bilan olingan (A=static, B=+adaptive, C=+ml anomaliya); prognoz alohida. Moslashtirish: o'zgarmagan Stage 7 `match()`.

## 1. Recall (Wilson 95 %) va MTTD (mediana, bootstrap 95 % CI)

| stsenariy | A static | B +adaptive | C +ML | MTTD A | MTTD B | MTTD C | ML yolg'iz | prognoz yolg'iz |
|---|---|---|---|---|---|---|---|---|
| db_disk_io | 0/5 [0–43%] | 2/5 [12–77%] | 2/5 [12–77%] | — | 209 s [56–363] (n=2) | 209 s [56–363] (n=2) | 0/5 [0–43%] | 0/5 [0–43%] |
| web_cpu_mem | 0/5 [0–43%] | 5/5 [57–100%] | 5/5 [57–100%] | — | 69 s [66–76] (n=5) | 69 s [66–76] (n=5) | 0/5 [0–43%] | 0/5 [0–43%] |
| db_disk_fill_slow | 5/5 [57–100%] | 5/5 [57–100%] | 5/5 [57–100%] | 2185 s [2180–2191] (n=5) | 499 s [52–760] (n=5) | 499 s [52–760] (n=5) | 0/5 [0–43%] | 5/5 [57–100%] |
| db_mem_sawtooth | 0/5 [0–43%] | 5/5 [57–100%] | 5/5 [57–100%] | — | 93 s [78–112] (n=5) | 93 s [78–112] (n=5) | 0/5 [0–43%] | 0/5 [0–43%] |
| web_net_burst | 0/5 [0–43%] | 0/5 [0–43%] | 0/5 [0–43%] | — | — | — | 0/5 [0–43%] | 0/5 [0–43%] |
| file_disk_fill_fast | 5/5 [57–100%] | 5/5 [57–100%] | 5/5 [57–100%] | 1386 s [1381–1392] (n=5) | 1386 s [1381–1392] (n=5) | 1386 s [1381–1392] (n=5) | 0/5 [0–43%] | 5/5 [57–100%] |
| ALL | 10/30 [19–51%] | 22/30 [56–86%] | 22/30 [56–86%] | 1786 s [1386–2185] (n=10) | 103 s [76–601] (n=22) | 103 s [76–601] (n=22) | 0/30 [0–11%] | 10/30 [19–51%] |

n=5 (har stsenariy) — Wilson intervallari keng; MTTD CI faqat aniqlangan takrorlar bo'yicha.

### 1a. Atribusiya: qoida 1 (shu node'dagi ISTALGAN alert) va kutilgan detektor (on-topic qoida)

On-topic = nosozlik buzadigan metrika oilasining qoidasi (`cpu-mem`: cpu_*/mem_*; `disk-io`, `disk-trend`: disk_*; `net-burst`: net_*; `mem-sawtooth`: mem_*; `ml_anomaly` ko'p o'zgaruvchan, hamma joyda). **Bu xaritalash holdout natijalari ko'rilgandan KEYIN yozilgan** (birinchi hisobotda disk stsenariylarda `mem_drift` ko'rindi); u faqat atribusiyani ochiq ko'rsatish uchun, asosiy raqamlar (1-jadval) o'zgarmagan qoida 1 bo'yicha.

| stsenariy | A: qoida 1 → on-topic | B: qoida 1 → on-topic | C: qoida 1 → on-topic | on-topic MTTD B | prognoz (disk_forecast) |
|---|---|---|---|---|---|
| db_disk_io | 0/5 → **0/5** | 2/5 → **0/5** | 2/5 → **0/5** | — | 0/5 |
| web_cpu_mem | 0/5 → **0/5** | 5/5 → **5/5** | 5/5 → **5/5** | 69 s [66–76] | 0/5 |
| db_disk_fill_slow | 5/5 → **5/5** | 5/5 → **5/5** | 5/5 → **5/5** | 2185 s [2180–2191] | 5/5 |
| db_mem_sawtooth | 0/5 → **0/5** | 5/5 → **5/5** | 5/5 → **5/5** | 93 s [78–112] | 0/5 |
| web_net_burst | 0/5 → **0/5** | 0/5 → **0/5** | 0/5 → **0/5** | — | 0/5 |
| file_disk_fill_fast | 5/5 → **5/5** | 5/5 → **5/5** | 5/5 → **5/5** | 1386 s [1381–1392] | 5/5 |
| ALL | 10/30 → **10/30** | 22/30 → **20/30** | 22/30 → **20/30** | 747 s [85–1391] | 10/30 |

Disk to'ldirish stsenariylarida **birinchi** alert (har qanday detektor) va birinchi on-topic alert:

| stsenariy | rep | birinchi alert (detektor/qoida, s) | birinchi on-topic (detektor/qoida, s) | barcha mos qoidalar |
|---|---|---|---|---|
| db_disk_fill_slow | 1 | adaptive/mem_drift (52) | forecast/disk_forecast (569) | adaptive/mem_drift,forecast/disk_forecast,static/disk_warn |
| file_disk_fill_fast | 1 | forecast/disk_forecast (413) | forecast/disk_forecast (413) | forecast/disk_forecast,static/disk_warn |
| db_disk_fill_slow | 2 | forecast/disk_forecast (578) | forecast/disk_forecast (578) | adaptive/mem_drift,forecast/disk_forecast,static/disk_warn |
| file_disk_fill_fast | 2 | forecast/disk_forecast (420) | forecast/disk_forecast (420) | forecast/disk_forecast,static/disk_warn |
| db_disk_fill_slow | 3 | forecast/disk_forecast (571) | forecast/disk_forecast (571) | adaptive/mem_drift,forecast/disk_forecast,static/disk_warn |
| file_disk_fill_fast | 3 | forecast/disk_forecast (426) | forecast/disk_forecast (426) | forecast/disk_forecast,static/disk_warn |
| db_disk_fill_slow | 4 | adaptive/mem_drift (499) | forecast/disk_forecast (575) | adaptive/mem_drift,forecast/disk_forecast,static/disk_warn |
| file_disk_fill_fast | 4 | forecast/disk_forecast (432) | forecast/disk_forecast (432) | forecast/disk_forecast,static/disk_warn |
| db_disk_fill_slow | 5 | adaptive/mem_drift (384) | forecast/disk_forecast (568) | adaptive/mem_drift,forecast/disk_forecast,static/disk_warn |
| file_disk_fill_fast | 5 | forecast/disk_forecast (433) | forecast/disk_forecast (433) | forecast/disk_forecast,static/disk_warn |

`mem.percent` o'zgarishi nosozlik oynasida (oxirgi − birinchi namuna, punkt; tmpfs yon ta'siri dalili):

| stsenariy | takrorlar bo'yicha o'zgarish |
|---|---|
| db_disk_io | -0.9, -0.1, -0.2, -0.1, -0.0 |
| web_cpu_mem | +24.4, +27.3, +26.8, +29.5, +29.7 |
| db_disk_fill_slow | +11.8, +12.1, +12.0, +11.8, +11.9 |
| db_mem_sawtooth | -1.5, +0.1, -3.0, +0.8, -2.9 |
| web_net_burst | +0.1, -0.1, -0.3, -0.0, -0.1 |
| file_disk_fill_fast | +11.9, +11.6, +11.7, +11.9, +11.8 |

Birinchi alert qoidasi bo'yicha: db_disk_fill_slow: {'adaptive/mem_drift': 3, 'forecast/disk_forecast': 2}; file_disk_fill_fast: {'forecast/disk_forecast': 5}.

## 2. McNemar exact (juftlangan injeksiyalar)

* **A-B** (jami 30 injeksiya): ikkalasi 10, faqat A 0, faqat B 12, hech biri 8 (n=30); McNemar exact p=0.00049.
  Stsenariy bo'yicha (faqat chap/faqat o'ng): db_disk_io: 0/2, web_cpu_mem: 0/5, db_disk_fill_slow: 0/0, db_mem_sawtooth: 0/5, web_net_burst: 0/0, file_disk_fill_fast: 0/0.
* **B-C** (jami 30 injeksiya): ikkalasi 22, faqat B 0, faqat C 0, hech biri 8 (n=30); McNemar exact p=1. Diskordant juftlar < 6: test ma'lumotsiz (n kichik).
  Stsenariy bo'yicha (faqat chap/faqat o'ng): db_disk_io: 0/0, web_cpu_mem: 0/0, db_disk_fill_slow: 0/0, db_mem_sawtooth: 0/0, web_net_burst: 0/0, file_disk_fill_fast: 0/0.
* **A-B, faqat on-topic aniqlash** (n=30): ikkalasi 10, faqat chap 0, faqat o'ng 10, hech biri 10; McNemar exact p=0.002.
* **B-C, faqat on-topic aniqlash** (n=30): ikkalasi 20, faqat chap 0, faqat o'ng 0, hech biri 10; McNemar exact p=1.

## 3. Soxta musbatlar (FP) — negativlar: normal va benign level-shift

FP/soat = oynalar ichidagi mos kelmagan alertlar / negativ soatlar; aniq Poisson 95 % CI. `raw` = `match()`, `1b` = collateral (cross-node / 180 s aftermath) chiqarilgan.

| qo' | neg_level_shift raw (1b) | neg_normal_web raw (1b) | jami neg raw FP/soat [CI] | jami neg 1b FP/soat [CI] | butun run raw FP (1b) | butun run raw FP/soat |
|---|---|---|---|---|---|---|
| A | 0 (0) | 0 (0) | 0 / 2.50 h = 0.00 [0.00–1.47] | 0.00 [0.00–1.47] | 0 (0) | 0.00 [0.00–0.31] |
| B | 0 (0) | 0 (0) | 0 / 2.50 h = 0.00 [0.00–1.47] | 0.00 [0.00–1.47] | 0 (0) | 0.00 [0.00–0.31] |
| C | 0 (0) | 0 (0) | 0 / 2.50 h = 0.00 [0.00–1.47] | 0.00 [0.00–1.47] | 0 (0) | 0.00 [0.00–0.31] |

### FP ro'yxati (barcha qo'llar birlashmasi)

| vaqt (UTC) | node | detektor/qoida | joyi | 1b collateral | qo'llar |
|---|---|---|---|---|---|

## 4. Disk prognozi (limit 95 %, ufq 3600.0 s) — alohida baholanadi

| stsenariy | aniqlandi | lead → 90 % | lead → 95 % | static lead → 95 % | ETA xatosi alertda | 25 % | 50 % | 75 % |
|---|---|---|---|---|---|---|---|---|
| db_disk_fill_slow | 5/5 [57–100%] | 1689 s [1677…1691] (n=5) | 1812 s [1810…1824] (n=5) | 201 s [199…204] (n=5) | 6 s [1…12] (n=5) | 5 s [0…10] (n=5) | 7 s [1…13] (n=5) | 8 s [1…11] (n=5) |
| file_disk_fill_fast | 5/5 [57–100%] | 989 s [980…1004] (n=5) | 1071 s [1059…1079] (n=4) | 107 s [105…110] (n=4) | 100 s [32…100] (n=5) | 380 s [313…461] (n=5) | 0 s [-6…3] (n=5) | 3 s [-4…6] (n=5) |

Prognoz alertlari jami: 10; **soxta prognozlar** (hech bir disk-trend oynasiga tushmagan): 0.

Lead = (90/95 % ga yetgan vaqt) − (alert vaqti); ETA xatosi = (prognoz qilingan to'lish vaqti) − (haqiqiy), ishorali (+ = kech).

## 5. ML anomaliya: post-hoc tavsif (sozlash EMAS)

Model `20261202T171137Z-b60ec452`; xuddi shu yozilgan namunalar muzlatilgan model bilan qayta o'ynatildi: **0** alert (jonli: 0). Chegaralar: {'db-01': 0.7, 'file-01': 0.668, 'web-01': 0.625}.

| stsenariy | rep | max skor / chegara | chegaradan yuqori namuna | eng uzun ketma-ket (s) / kerak (s) |
|---|---|---|---|---|
| neg_level_shift | eng yaxshisi #4 | 0.97 | 0/320 | 0 / 120 |
| db_disk_io | eng yaxshisi #4 | 1.01 | 3/140 | 0 / 120 |
| web_cpu_mem | eng yaxshisi #4 | 1.10 | 28/180 | 60 / 120 |
| db_disk_fill_slow | eng yaxshisi #5 | 0.99 | 0/820 | 0 / 120 |
| neg_normal_web | eng yaxshisi #3 | 0.94 | 0/320 | 0 / 120 |
| db_mem_sawtooth | eng yaxshisi #5 | 0.99 | 0/220 | 0 / 120 |
| web_net_burst | eng yaxshisi #4 | 1.09 | 52/121 | 90 / 120 |
| file_disk_fill_fast | eng yaxshisi #3 | 1.08 | 37/520 | 45 / 120 |
