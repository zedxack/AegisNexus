# Eksperiment natijalari: `baseline` (full)

- Run ID: `01a2a468-2f86-7f8e-a794-35a659408a46`
- Reja: `baseline` (sha256 `ed8db27649cb`)
- Rejim: **full**, yuklama profili: **normal**
- Boshlangan: 2026-12-23T19:37:11.740691Z; tugagan: 2026-12-24T02:20:10.922482Z (6.72 soat, aborted oynalar chiqarilgan)
- Qoidalar sha256: `11d2a4524f2f`; git: `d5586537c5`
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
| Alertlar jami / TP / FP | 85 / 84 / 1 |
| **Precision** | 99% |
| **FP / soat** (butun run) | 0.15 |
| FP / soat (faqat negativ stsenariylar: 0.84 soat) | 0.00 (FP: 0) |
| Aborted injeksiyalar / ularning oynasidagi chiqarilgan alertlar | 0 / 0 |

## 2. Stsenariylar bo'yicha aniqlash (MTTD, soniya)

| Stsenariy | Tur | Node | n | Aniqlangan | Recall [Wilson 95%] | MTTD mean | median | p95 | std | mean 95% CI (bootstrap) |
|---|---|---|---|---|---|---|---|---|---|---|
| `db_mem_leak` | nozik | db-01 | 5 | 5 | 100% [57–100]% | 89.9 | 57.9 | 152.0 | 56.9 | [46.7; 133.1] |
| `db_service_flap` | nozik | db-01 | 5 | 5 | 100% [57–100]% | 73.4 | 73.6 | 74.9 | 1.3 | [72.4; 74.4] |
| `db_stop_service` | aniq | db-01 | 5 | 5 | 100% [57–100]% | 48.1 | 45.3 | 56.1 | 7.2 | [42.4; 53.7] |
| `file_disk_trend` | nozik | file-01 | 5 | 5 | 100% [57–100]% | 177.3 | 176.0 | 179.9 | 2.3 | [175.6; 179.0] |
| `web_cpu_100` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 82.3 | 85.5 | 90.8 | 8.4 | [75.4; 88.6] |
| `web_cpu_sustained` | nozik | web-01 | 5 | 5 | 100% [57–100]% | 78.4 | 75.9 | 86.5 | 7.3 | [72.7; 84.0] |
| `web_disk_full` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 45.9 | 44.0 | 54.1 | 6.1 | [42.5; 51.3] |
| `web_mem_high` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 46.6 | 44.3 | 56.9 | 7.6 | [42.2; 53.6] |
| `web_stop_service` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 43.7 | 44.4 | 46.6 | 3.1 | [41.3; 46.1] |

MTTD faqat aniqlangan injeksiyalar bo'yicha (n = aniqlanganlar soni); aniqlanmagan injeksiyada kechikish yo'q. Bo'sh (—) = hech biri aniqlanmagan.

## 3. Negativ stsenariylar (nosozlik yo'q)

| Stsenariy | Node | n | Oynadagi FP alertlar |
|---|---|---|---|
| `neg_normal_web` | web-01 | 5 | 0 |
| `neg_spikes_db` | db-01 | 5 | 0 |

## 4. Kutilgan qoida mosligi

| Stsenariy | Kutilgan qoidalar bilan mos aniqlash | Mos kelgan alertlar |
|---|---|---|
| `db_mem_leak` | 0/0 | 9 |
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
| `db_stop_service` | 5/5 | 5 | 100% | 99.5 | 90.7 | 116.5 | 15.4 | [87.8; 111.1] | 5/5 | — |
| `file_disk_trend` | 5/5 | 0 | 0% | — | — | — | — | — | 0/0 | — |
| `web_cpu_100` | 5/5 | 5 | 100% | 239.4 | 237.8 | 242.8 | 2.9 | [237.2; 241.7] | 5/5 | — |
| `web_cpu_sustained` | 5/5 | 0 | 0% | — | — | — | — | — | 0/0 | — |
| `web_disk_full` | 5/5 | 5 | 100% | 124.4 | 119.5 | 141.7 | 12.8 | [118.1; 135.9] | 10/10 | — |
| `web_mem_high` | 5/5 | 5 | 100% | 276.3 | 271.6 | 286.4 | 8.9 | [269.6; 283.2] | 5/5 | — |
| `web_stop_service` | 5/5 | 5 | 100% | 92.1 | 89.8 | 103.9 | 8.7 | [86.7; 99.5] | 5/5 | — |

**Avto-tuzatish muvaffaqiyati** (avto-tiklangan / aniqlangan): 25/45 = 56%. Amallar: bajarilgan 30, muvaffaqiyatli 30; xavfsizlik chegarasi/boshqa sabab bilan o'tkazib yuborilgan: yo`q.

MTTR = oxirgi mos alertning `resolved_at` − `injected_at`, faqat nosozlik hali faol vaqtda tiklangan holatlar uchun; qoidaning `clear_for_seconds` kechikishini o'z ichiga oladi (ADR 0007, 5-bo'lim).

## Grafiklar

![detection_rate.png](detection_rate.png)

![mttd_distribution.png](mttd_distribution.png)

![timeline_example.png](timeline_example.png)

