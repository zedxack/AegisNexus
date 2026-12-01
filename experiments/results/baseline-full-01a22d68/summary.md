# Eksperiment natijalari: `baseline` (full)

- Run ID: `01a22d68-2910-7c50-b0f6-57b3312c9970`
- Reja: `baseline` (sha256 `ed8db27649cb`)
- Rejim: **full**, yuklama profili: **normal**
- Boshlangan: 2026-11-30T17:02:13.011712Z; tugagan: 2026-12-01T02:02:24.288974Z (6.66 soat, aborted oynalar chiqarilgan)
- Qoidalar sha256: `11d2a4524f2f`; git: `62de6aef86`
- Tolerantlik: 60 s; settle: 60 s; takrorlash: 5
- Simulyatsiya qilingan operator (L3): 60 s kechikish bilan

## 1. Umumiy ko'rsatkichlar

| Ko'rsatkich | Qiymat |
|---|---|
| Nosozlik injeksiyalari (n) | 45 |
| Aniqlangan | 25 |
| **Recall (umumiy)** | 56% [41–69]% (Wilson 95%) |
| Recall: aniq (obvious) | 25/25 |
| Recall: nozik (subtle) | 0/20 |
| Alertlar jami / TP / FP | 40 / 40 / 0 |
| **Precision** | 100% |
| **FP / soat** (butun run) | 0.00 |
| FP / soat (faqat negativ stsenariylar: 0.83 soat) | 0.00 (FP: 0) |
| Aborted injeksiyalar / ularning oynasidagi chiqarilgan alertlar | 8 / 25 |

## 2. Stsenariylar bo'yicha aniqlash (MTTD, soniya)

| Stsenariy | Tur | Node | n | Aniqlangan | Recall [Wilson 95%] | MTTD mean | median | p95 | std | mean 95% CI (bootstrap) |
|---|---|---|---|---|---|---|---|---|---|---|
| `db_mem_leak` | nozik | db-01 | 5 | 0 | 0% [0–43]% | — | — | — | — | — |
| `db_service_flap` | nozik | db-01 | 5 | 0 | 0% [0–43]% | — | — | — | — | — |
| `db_stop_service` | aniq | db-01 | 5 | 5 | 100% [57–100]% | 44.4 | 46.5 | 49.5 | 5.3 | [40.0; 48.3] |
| `file_disk_trend` | nozik | file-01 | 5 | 0 | 0% [0–43]% | — | — | — | — | — |
| `web_cpu_100` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 95.8 | 94.4 | 101.6 | 5.0 | [91.9; 99.6] |
| `web_cpu_sustained` | nozik | web-01 | 5 | 0 | 0% [0–43]% | — | — | — | — | — |
| `web_disk_full` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 49.2 | 44.4 | 57.5 | 7.4 | [43.6; 54.7] |
| `web_mem_high` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 76.8 | 76.0 | 86.6 | 8.0 | [70.7; 83.6] |
| `web_stop_service` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 50.9 | 47.8 | 57.0 | 5.2 | [47.0; 55.0] |

MTTD faqat aniqlangan injeksiyalar bo'yicha (n = aniqlanganlar soni); aniqlanmagan injeksiyada kechikish yo'q. Bo'sh (—) = hech biri aniqlanmagan.

## 3. Negativ stsenariylar (nosozlik yo'q)

| Stsenariy | Node | n | Oynadagi FP alertlar |
|---|---|---|---|
| `neg_normal_web` | web-01 | 5 | 0 |
| `neg_spikes_db` | db-01 | 5 | 0 |

## 4. Kutilgan qoida mosligi

| Stsenariy | Kutilgan qoidalar bilan mos aniqlash | Mos kelgan alertlar |
|---|---|---|
| `db_mem_leak` | 0/0 | 0 |
| `db_service_flap` | 0/0 | 0 |
| `db_stop_service` | 5/5 | 10 |
| `file_disk_trend` | 0/0 | 0 |
| `web_cpu_100` | 5/5 | 5 |
| `web_cpu_sustained` | 0/0 | 0 |
| `web_disk_full` | 5/5 | 10 |
| `web_mem_high` | 5/5 | 5 |
| `web_stop_service` | 5/5 | 10 |

## 5. Avto-tuzatish (full rejim)

| Stsenariy | Aniqlangan | Avto-tiklangan | Muvaffaqiyat | MTTR mean | median | p95 | std | mean 95% CI | Amallar (bajarilgan/muvaffaqiyatli) | O'tkazib yuborilgan (sabab) |
|---|---|---|---|---|---|---|---|---|---|---|
| `db_mem_leak` | 0/5 | 0 | — | — | — | — | — | — | 0/0 | — |
| `db_service_flap` | 0/5 | 0 | — | — | — | — | — | — | 0/0 | — |
| `db_stop_service` | 5/5 | 5 | 100% | 92.5 | 91.6 | 106.8 | 10.8 | [85.6; 101.7] | 5/5 | — |
| `file_disk_trend` | 0/5 | 0 | — | — | — | — | — | — | 0/0 | — |
| `web_cpu_100` | 5/5 | 5 | 100% | 243.2 | 244.8 | 252.0 | 10.5 | [234.0; 250.0] | 5/5 | — |
| `web_cpu_sustained` | 0/5 | 0 | — | — | — | — | — | — | 0/0 | — |
| `web_disk_full` | 5/5 | 5 | 100% | 130.5 | 119.7 | 147.8 | 15.7 | [118.9; 142.1] | 10/10 | — |
| `web_mem_high` | 5/5 | 5 | 100% | 218.3 | 224.2 | 228.2 | 11.3 | [208.5; 226.4] | 5/5 | — |
| `web_stop_service` | 5/5 | 5 | 100% | 108.1 | 108.0 | 117.2 | 9.9 | [100.0; 115.0] | 5/5 | — |

**Avto-tuzatish muvaffaqiyati** (avto-tiklangan / aniqlangan): 25/25 = 100%. Amallar: bajarilgan 30, muvaffaqiyatli 30; xavfsizlik chegarasi/boshqa sabab bilan o'tkazib yuborilgan: yo`q.

MTTR = oxirgi mos alertning `resolved_at` − `injected_at`, faqat nosozlik hali faol vaqtda tiklangan holatlar uchun; qoidaning `clear_for_seconds` kechikishini o'z ichiga oladi (ADR 0007, 5-bo'lim).

## Grafiklar

![detection_rate.png](detection_rate.png)

![mttd_distribution.png](mttd_distribution.png)

![timeline_example.png](timeline_example.png)
