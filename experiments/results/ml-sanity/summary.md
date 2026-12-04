# ML sanity (Stage 9, 1-faza) — model `20261202T072736Z-88da9628`

Faqat tuning run va soak ma'lumotlari (baseline/holdout ishlatilmagan). Bu — sozlash emas, tekshiruv: parametrlar default.

## Tuning run 01a23039 (model uni ko'rmagan)
* nozik nosozliklar: 11/12 (cpu-sustained 3/3, disk-trend 3/3, mem-leak 2/3, service-flap 3/3)
* mos kelgan alertlar (qoida bo'yicha): {'ml_anomaly': 13}
* MTTD mediana (s): {'service-flap': 73, 'cpu-sustained': 81, 'mem-leak': 83, 'disk-trend': 67}
* **FP (asosiy, o'zgarmagan Stage 7 qoidasi): 4** ({'ml_anomaly': 4}), toza soat 0.90 → 4.47/soat
* FP, pre-registered 1b qoidasi bo'yicha (ikkilamchi): 0

| vaqt (UTC) | node | qoida | tashxis |
|---|---|---|---|
| 06:25:16 | web-01 | ml_anomaly | 65s after web_cpu_sustained@web-01 |
| 07:10:01 | web-01 | ml_anomaly | 77s after web_cpu_sustained@web-01 |
| 07:58:16 | web-01 | ml_anomaly | 75s after web_cpu_sustained@web-01 |
| 08:19:46 | file-01 | ml_anomaly | 72s after file_disk_trend@file-01 |

### Prognoz (disk-trend)
| stsenariy | rep | node | topildi | lead (s) | ETA xato alertda (s) | ETA xato 25/50/75 % (s) | haqiqat |
|---|---|---|---|---|---|---|---|
| file_disk_trend | 1 | file-01 | yo`q | — | — | —/—/32 | ekstrapolyatsiya |
| file_disk_trend | 2 | file-01 | yo`q | — | — | —/—/15 | ekstrapolyatsiya |
| file_disk_trend | 3 | file-01 | yo`q | — | — | —/—/10 | ekstrapolyatsiya |

## Soak 01a233f8 (4.67 soat, har node'da)
* alertlar jami: 0 ({}); validatsiya qismida (out-of-sample): 0 / 0.90 soat/node
* hours are wall-clock hours of the soak windows (all 3 nodes in parallel); alerts are summed over nodes
