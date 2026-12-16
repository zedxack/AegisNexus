# Eksperiment natijalari: `baseline` (full)

- Run ID: `01a27c5a-c5f1-7d1b-8c80-eea8b59c1689`
- Reja: `baseline` (sha256 `ed8db27649cb`)
- Rejim: **full**, yuklama profili: **normal**
- Boshlangan: 2026-12-16T00:57:37.982189Z; tugagan: 2026-12-16T07:31:14.228657Z (6.56 soat, aborted oynalar chiqarilgan)
- Qoidalar sha256: `11d2a4524f2f`; git: `282ff6b7ad`
- Tolerantlik: 60 s; settle: 60 s; takrorlash: 5
- Simulyatsiya qilingan operator (L3): 60 s kechikish bilan

## 1. Umumiy ko'rsatkichlar

| Ko'rsatkich | Qiymat |
|---|---|
| Nosozlik injeksiyalari (n) | 45 |
| Aniqlangan | 45 |
| **Recall (umumiy)** | 100% [92–100]% (Wilson 95%) |
| Recall: aniq (obvious) | 25/25 |
| Recall: nozik (subtle) | 20/20 |
| Alertlar jami / TP / FP | 85 / 85 / 0 |
| **Precision** | 100% |
| **FP / soat** (butun run) | 0.00 |
| FP / soat (faqat negativ stsenariylar: 0.84 soat) | 0.00 (FP: 0) |
| Aborted injeksiyalar / ularning oynasidagi chiqarilgan alertlar | 0 / 0 |

## 2. Stsenariylar bo'yicha aniqlash (MTTD, soniya)

| Stsenariy | Tur | Node | n | Aniqlangan | Recall [Wilson 95%] | MTTD mean | median | p95 | std | mean 95% CI (bootstrap) |
|---|---|---|---|---|---|---|---|---|---|---|
| `db_mem_leak` | nozik | db-01 | 5 | 5 | 100% [57–100]% | 134.8 | 147.4 | 175.3 | 52.2 | [88.0; 167.4] |
| `db_service_flap` | nozik | db-01 | 5 | 5 | 100% [57–100]% | 73.7 | 73.6 | 76.5 | 2.2 | [72.1; 75.7] |
| `db_stop_service` | aniq | db-01 | 5 | 5 | 100% [57–100]% | 46.6 | 44.7 | 55.4 | 6.5 | [43.0; 52.4] |
| `file_disk_trend` | nozik | file-01 | 5 | 5 | 100% [57–100]% | 191.6 | 194.3 | 196.0 | 6.2 | [185.8; 195.2] |
| `web_cpu_100` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 77.3 | 75.1 | 87.4 | 7.4 | [72.7; 84.0] |
| `web_cpu_sustained` | nozik | web-01 | 5 | 5 | 100% [57–100]% | 85.5 | 88.1 | 88.4 | 5.9 | [80.2; 88.2] |
| `web_disk_full` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 45.5 | 45.5 | 46.3 | 0.7 | [45.0; 46.0] |
| `web_mem_high` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 43.8 | 44.0 | 46.7 | 2.7 | [41.6; 46.0] |
| `web_stop_service` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 43.9 | 42.3 | 48.4 | 3.4 | [41.6; 46.9] |

MTTD faqat aniqlangan injeksiyalar bo'yicha (n = aniqlanganlar soni); aniqlanmagan injeksiyada kechikish yo'q. Bo'sh (—) = hech biri aniqlanmagan.

## 3. Negativ stsenariylar (nosozlik yo'q)

| Stsenariy | Node | n | Oynadagi FP alertlar |
|---|---|---|---|
| `neg_normal_web` | web-01 | 5 | 0 |
| `neg_spikes_db` | db-01 | 5 | 0 |

## 4. Kutilgan qoida mosligi

| Stsenariy | Kutilgan qoidalar bilan mos aniqlash | Mos kelgan alertlar |
|---|---|---|
| `db_mem_leak` | 0/0 | 10 |
| `db_service_flap` | 0/0 | 10 |
| `db_stop_service` | 5/5 | 10 |
| `file_disk_trend` | 0/0 | 5 |
| `web_cpu_100` | 5/5 | 10 |
| `web_cpu_sustained` | 0/0 | 5 |
| `web_disk_full` | 5/5 | 10 |
| `web_mem_high` | 5/5 | 15 |
| `web_stop_service` | 5/5 | 10 |

## 5. Avto-tuzatish (full rejim)

| Stsenariy | Aniqlangan | Avto-tiklangan | Muvaffaqiyat | MTTR mean | median | p95 | std | mean 95% CI | Amallar (bajarilgan/muvaffaqiyatli) | O'tkazib yuborilgan (sabab) |
|---|---|---|---|---|---|---|---|---|---|---|
| `db_mem_leak` | 5/5 | 0 | 0% | — | — | — | — | — | 0/0 | — |
| `db_service_flap` | 5/5 | 0 | 0% | — | — | — | — | — | 0/0 | — |
| `db_stop_service` | 5/5 | 5 | 100% | 94.9 | 90.0 | 112.8 | 13.2 | [88.3; 106.7] | 5/5 | — |
| `file_disk_trend` | 5/5 | 0 | 0% | — | — | — | — | — | 0/0 | — |
| `web_cpu_100` | 5/5 | 5 | 100% | 240.3 | 240.7 | 243.1 | 2.4 | [238.3; 242.1] | 5/5 | — |
| `web_cpu_sustained` | 5/5 | 0 | 0% | — | — | — | — | — | 0/0 | — |
| `web_disk_full` | 5/5 | 5 | 100% | 123.9 | 120.9 | 133.8 | 7.3 | [120.4; 130.5] | 10/10 | — |
| `web_mem_high` | 5/5 | 5 | 100% | 279.2 | 272.5 | 298.0 | 14.6 | [268.4; 291.4] | 5/5 | — |
| `web_stop_service` | 5/5 | 5 | 100% | 92.2 | 90.6 | 101.0 | 6.7 | [87.5; 97.7] | 5/5 | — |

**Avto-tuzatish muvaffaqiyati** (avto-tiklangan / aniqlangan): 25/45 = 56%. Amallar: bajarilgan 30, muvaffaqiyatli 30; xavfsizlik chegarasi/boshqa sabab bilan o'tkazib yuborilgan: yo`q.

MTTR = oxirgi mos alertning `resolved_at` − `injected_at`, faqat nosozlik hali faol vaqtda tiklangan holatlar uchun; qoidaning `clear_for_seconds` kechikishini o'z ichiga oladi (ADR 0007, 5-bo'lim).

## Grafiklar

![detection_rate.png](detection_rate.png)

![mttd_distribution.png](mttd_distribution.png)

![timeline_example.png](timeline_example.png)

