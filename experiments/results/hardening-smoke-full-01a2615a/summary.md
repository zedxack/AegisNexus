# Eksperiment natijalari: `hardening-smoke` (full)

- Run ID: `01a2615a-0295-78f6-8310-fdf9dac2c846`
- Reja: `hardening-smoke` (sha256 `e44e6adb2cdb`)
- Rejim: **full**, yuklama profili: **normal**
- Boshlangan: 2026-12-10T19:07:01.568274Z; tugagan: 2026-12-10T19:15:02.320232Z (0.13 soat, aborted oynalar chiqarilgan)
- Qoidalar sha256: `11d2a4524f2f`; git: `133408bbe3` (dirty)
- Tolerantlik: 60 s; settle: 60 s; takrorlash: 1
- Simulyatsiya qilingan operator (L3): 60 s kechikish bilan

## 1. Umumiy ko'rsatkichlar

| Ko'rsatkich | Qiymat |
|---|---|
| Nosozlik injeksiyalari (n) | 1 |
| Aniqlangan | 1 |
| **Recall (umumiy)** | 100% [21–100]% (Wilson 95%) |
| Recall: aniq (obvious) | 1/1 |
| Recall: nozik (subtle) | 0/0 |
| Alertlar jami / TP / FP | 2 / 2 / 0 |
| **Precision** | 100% |
| **FP / soat** (butun run) | 0.00 |
| FP / soat (faqat negativ stsenariylar: 0.00 soat) | — (FP: 0) |
| Aborted injeksiyalar / ularning oynasidagi chiqarilgan alertlar | 0 / 0 |

## 2. Stsenariylar bo'yicha aniqlash (MTTD, soniya)

| Stsenariy | Tur | Node | n | Aniqlangan | Recall [Wilson 95%] | MTTD mean | median | p95 | std | mean 95% CI (bootstrap) |
|---|---|---|---|---|---|---|---|---|---|---|
| `web_cpu_100` | aniq | web-01 | 1 | 1 | 100% [21–100]% | 76.8 | 76.8 | 76.8 | — | — |

MTTD faqat aniqlangan injeksiyalar bo'yicha (n = aniqlanganlar soni); aniqlanmagan injeksiyada kechikish yo'q. Bo'sh (—) = hech biri aniqlanmagan.

## 4. Kutilgan qoida mosligi

| Stsenariy | Kutilgan qoidalar bilan mos aniqlash | Mos kelgan alertlar |
|---|---|---|
| `web_cpu_100` | 1/1 | 2 |

## 5. Avto-tuzatish (full rejim)

| Stsenariy | Aniqlangan | Avto-tiklangan | Muvaffaqiyat | MTTR mean | median | p95 | std | mean 95% CI | Amallar (bajarilgan/muvaffaqiyatli) | O'tkazib yuborilgan (sabab) |
|---|---|---|---|---|---|---|---|---|---|---|
| `web_cpu_100` | 1/1 | 1 | 100% | 257.9 | 257.9 | 257.9 | — | — | 1/1 | — |

**Avto-tuzatish muvaffaqiyati** (avto-tiklangan / aniqlangan): 1/1 = 100%. Amallar: bajarilgan 1, muvaffaqiyatli 1; xavfsizlik chegarasi/boshqa sabab bilan o'tkazib yuborilgan: yo`q.

MTTR = oxirgi mos alertning `resolved_at` − `injected_at`, faqat nosozlik hali faol vaqtda tiklangan holatlar uchun; qoidaning `clear_for_seconds` kechikishini o'z ichiga oladi (ADR 0007, 5-bo'lim).

## Grafiklar

![detection_rate.png](detection_rate.png)

![mttd_distribution.png](mttd_distribution.png)

![timeline_example.png](timeline_example.png)
