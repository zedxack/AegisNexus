# Eksperiment natijalari: `fullcheck` (full)

- Run ID: `01a229c3-084c-7f13-a7db-b3272edc84fc`
- Reja: `fullcheck` (sha256 `e447e5528bd1`)
- Rejim: **full**, yuklama profili: **normal**
- Boshlangan: 2026-11-30T00:02:57.222341Z; tugagan: 2026-11-30T00:30:37.415944Z (0.43 soat, aborted oynalar chiqarilgan)
- Qoidalar sha256: `11d2a4524f2f`; git: `1e4a41391f` (dirty)
- Tolerantlik: 60 s; settle: 30 s; takrorlash: 1
- Simulyatsiya qilingan operator (L3): 60 s kechikish bilan

## 1. Umumiy ko'rsatkichlar

| Ko'rsatkich | Qiymat |
|---|---|
| Nosozlik injeksiyalari (n) | 4 |
| Aniqlangan | 4 |
| **Recall (umumiy)** | 100% [51–100]% (Wilson 95%) |
| Recall: aniq (obvious) | 4/4 |
| Recall: nozik (subtle) | 0/0 |
| Alertlar jami / TP / FP | 6 / 6 / 0 |
| **Precision** | 100% |
| **FP / soat** (butun run) | 0.00 |
| FP / soat (faqat negativ stsenariylar: 0.00 soat) | — (FP: 0) |
| Aborted injeksiyalar / ularning oynasidagi chiqarilgan alertlar | 1 / 0 |

## 2. Stsenariylar bo'yicha aniqlash (MTTD, soniya)

| Stsenariy | Tur | Node | n | Aniqlangan | Recall [Wilson 95%] | MTTD mean | median | p95 | std | mean 95% CI (bootstrap) |
|---|---|---|---|---|---|---|---|---|---|---|
| `db_cpu_100` | aniq | db-01 | 1 | 1 | 100% [21–100]% | 99.0 | 99.0 | 99.0 | — | — |
| `file_mem_high` | aniq | file-01 | 1 | 1 | 100% [21–100]% | 81.5 | 81.5 | 81.5 | — | — |
| `web_disk_full` | aniq | web-01 | 1 | 1 | 100% [21–100]% | 31.3 | 31.3 | 31.3 | — | — |
| `web_stop_service` | aniq | web-01 | 1 | 1 | 100% [21–100]% | 41.3 | 41.3 | 41.3 | — | — |

MTTD faqat aniqlangan injeksiyalar bo'yicha (n = aniqlanganlar soni); aniqlanmagan injeksiyada kechikish yo'q. Bo'sh (—) = hech biri aniqlanmagan.

## 4. Kutilgan qoida mosligi

| Stsenariy | Kutilgan qoidalar bilan mos aniqlash | Mos kelgan alertlar |
|---|---|---|
| `db_cpu_100` | 1/1 | 1 |
| `file_mem_high` | 1/1 | 1 |
| `web_disk_full` | 1/1 | 2 |
| `web_stop_service` | 1/1 | 2 |

## 5. Avto-tuzatish (full rejim)

| Stsenariy | Aniqlangan | Avto-tiklangan | Muvaffaqiyat | MTTR mean | median | p95 | std | mean 95% CI | Amallar (bajarilgan/muvaffaqiyatli) | O'tkazib yuborilgan (sabab) |
|---|---|---|---|---|---|---|---|---|---|---|
| `db_cpu_100` | 1/1 | 0 | 0% | — | — | — | — | — | 0/0 | — |
| `file_mem_high` | 1/1 | 0 | 0% | — | — | — | — | — | 0/0 | — |
| `web_disk_full` | 1/1 | 0 | 0% | — | — | — | — | — | 2/0 | — |
| `web_stop_service` | 1/1 | 1 | 100% | 86.6 | 86.6 | 86.6 | — | — | 1/1 | — |

**Avto-tuzatish muvaffaqiyati** (avto-tiklangan / aniqlangan): 1/4 = 25%. Amallar: bajarilgan 3, muvaffaqiyatli 1; xavfsizlik chegarasi/boshqa sabab bilan o'tkazib yuborilgan: yo`q.

MTTR = oxirgi mos alertning `resolved_at` − `injected_at`, faqat nosozlik hali faol vaqtda tiklangan holatlar uchun; qoidaning `clear_for_seconds` kechikishini o'z ichiga oladi (ADR 0007, 5-bo'lim).

## Grafiklar

![detection_rate.png](detection_rate.png)

![mttd_distribution.png](mttd_distribution.png)

![timeline_example.png](timeline_example.png)

