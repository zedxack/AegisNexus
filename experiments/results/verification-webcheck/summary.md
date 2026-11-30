# Eksperiment natijalari: `webcheck` (full)

- Run ID: `01a229dc-debf-7dc3-87d3-c601c6ae1296`
- Reja: `webcheck` (sha256 `f9e31f1fc6df`)
- Rejim: **full**, yuklama profili: **normal**
- Boshlangan: 2026-11-30T00:31:10.523256Z; tugagan: 2026-11-30T00:53:49.641851Z (0.38 soat, aborted oynalar chiqarilgan)
- Qoidalar sha256: `11d2a4524f2f`; git: `67706d0fee` (dirty)
- Tolerantlik: 60 s; settle: 30 s; takrorlash: 1
- Simulyatsiya qilingan operator (L3): 60 s kechikish bilan

## 1. Umumiy ko'rsatkichlar

| Ko'rsatkich | Qiymat |
|---|---|
| Nosozlik injeksiyalari (n) | 3 |
| Aniqlangan | 3 |
| **Recall (umumiy)** | 100% [44–100]% (Wilson 95%) |
| Recall: aniq (obvious) | 3/3 |
| Recall: nozik (subtle) | 0/0 |
| Alertlar jami / TP / FP | 4 / 4 / 0 |
| **Precision** | 100% |
| **FP / soat** (butun run) | 0.00 |
| FP / soat (faqat negativ stsenariylar: 0.00 soat) | — (FP: 0) |
| Aborted injeksiyalar / ularning oynasidagi chiqarilgan alertlar | 0 / 0 |

## 2. Stsenariylar bo'yicha aniqlash (MTTD, soniya)

| Stsenariy | Tur | Node | n | Aniqlangan | Recall [Wilson 95%] | MTTD mean | median | p95 | std | mean 95% CI (bootstrap) |
|---|---|---|---|---|---|---|---|---|---|---|
| `web_cpu_100` | aniq | web-01 | 1 | 1 | 100% [21–100]% | 87.4 | 87.4 | 87.4 | — | — |
| `web_disk_full` | aniq | web-01 | 1 | 1 | 100% [21–100]% | 48.8 | 48.8 | 48.8 | — | — |
| `web_mem_high` | aniq | web-01 | 1 | 1 | 100% [21–100]% | 70.0 | 70.0 | 70.0 | — | — |

MTTD faqat aniqlangan injeksiyalar bo'yicha (n = aniqlanganlar soni); aniqlanmagan injeksiyada kechikish yo'q. Bo'sh (—) = hech biri aniqlanmagan.

## 4. Kutilgan qoida mosligi

| Stsenariy | Kutilgan qoidalar bilan mos aniqlash | Mos kelgan alertlar |
|---|---|---|
| `web_cpu_100` | 1/1 | 1 |
| `web_disk_full` | 1/1 | 2 |
| `web_mem_high` | 1/1 | 1 |

## 5. Avto-tuzatish (full rejim)

| Stsenariy | Aniqlangan | Avto-tiklangan | Muvaffaqiyat | MTTR mean | median | p95 | std | mean 95% CI | Amallar (bajarilgan/muvaffaqiyatli) | O'tkazib yuborilgan (sabab) |
|---|---|---|---|---|---|---|---|---|---|---|
| `web_cpu_100` | 1/1 | 1 | 100% | 223.3 | 223.3 | 223.3 | — | — | 1/1 | — |
| `web_disk_full` | 1/1 | 1 | 100% | 124.4 | 124.4 | 124.4 | — | — | 2/2 | — |
| `web_mem_high` | 1/1 | 1 | 100% | 205.9 | 205.9 | 205.9 | — | — | 1/1 | — |

**Avto-tuzatish muvaffaqiyati** (avto-tiklangan / aniqlangan): 3/3 = 100%. Amallar: bajarilgan 4, muvaffaqiyatli 4; xavfsizlik chegarasi/boshqa sabab bilan o'tkazib yuborilgan: yo`q.

MTTR = oxirgi mos alertning `resolved_at` − `injected_at`, faqat nosozlik hali faol vaqtda tiklangan holatlar uchun; qoidaning `clear_for_seconds` kechikishini o'z ichiga oladi (ADR 0007, 5-bo'lim).

## Grafiklar

![detection_rate.png](detection_rate.png)

![mttd_distribution.png](mttd_distribution.png)

![timeline_example.png](timeline_example.png)

