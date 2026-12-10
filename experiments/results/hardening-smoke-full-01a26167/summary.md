# Eksperiment natijalari: `hardening-smoke` (full)

- Run ID: `01a26167-96be-72ae-8ff0-0de75c1bac32`
- Reja: `hardening-smoke` (sha256 `e44e6adb2cdb`)
- Rejim: **full**, yuklama profili: **normal**
- Boshlangan: 2026-12-10T19:21:51.071288Z; tugagan: 2026-12-10T19:49:49.017168Z (0.47 soat, aborted oynalar chiqarilgan)
- Qoidalar sha256: `11d2a4524f2f`; git: `133408bbe3` (dirty)
- Tolerantlik: 60 s; settle: 60 s; takrorlash: 3
- Simulyatsiya qilingan operator (L3): 60 s kechikish bilan

## 1. Umumiy ko'rsatkichlar

| Ko'rsatkich | Qiymat |
|---|---|
| Nosozlik injeksiyalari (n) | 3 |
| Aniqlangan | 3 |
| **Recall (umumiy)** | 100% [44–100]% (Wilson 95%) |
| Recall: aniq (obvious) | 3/3 |
| Recall: nozik (subtle) | 0/0 |
| Alertlar jami / TP / FP | 6 / 6 / 0 |
| **Precision** | 100% |
| **FP / soat** (butun run) | 0.00 |
| FP / soat (faqat negativ stsenariylar: 0.00 soat) | — (FP: 0) |
| Aborted injeksiyalar / ularning oynasidagi chiqarilgan alertlar | 0 / 0 |

## 2. Stsenariylar bo'yicha aniqlash (MTTD, soniya)

| Stsenariy | Tur | Node | n | Aniqlangan | Recall [Wilson 95%] | MTTD mean | median | p95 | std | mean 95% CI (bootstrap) |
|---|---|---|---|---|---|---|---|---|---|---|
| `web_cpu_100` | aniq | web-01 | 3 | 3 | 100% [44–100]% | 74.6 | 74.6 | 76.6 | 2.2 | [72.4; 76.9] |

MTTD faqat aniqlangan injeksiyalar bo'yicha (n = aniqlanganlar soni); aniqlanmagan injeksiyada kechikish yo'q. Bo'sh (—) = hech biri aniqlanmagan.

## 4. Kutilgan qoida mosligi

| Stsenariy | Kutilgan qoidalar bilan mos aniqlash | Mos kelgan alertlar |
|---|---|---|
| `web_cpu_100` | 3/3 | 6 |

## 5. Avto-tuzatish (full rejim)

| Stsenariy | Aniqlangan | Avto-tiklangan | Muvaffaqiyat | MTTR mean | median | p95 | std | mean 95% CI | Amallar (bajarilgan/muvaffaqiyatli) | O'tkazib yuborilgan (sabab) |
|---|---|---|---|---|---|---|---|---|---|---|
| `web_cpu_100` | 3/3 | 3 | 100% | 235.5 | 238.4 | 240.3 | 6.9 | [227.7; 240.5] | 3/3 | — |

**Avto-tuzatish muvaffaqiyati** (avto-tiklangan / aniqlangan): 3/3 = 100%. Amallar: bajarilgan 3, muvaffaqiyatli 3; xavfsizlik chegarasi/boshqa sabab bilan o'tkazib yuborilgan: yo`q.

MTTR = oxirgi mos alertning `resolved_at` − `injected_at`, faqat nosozlik hali faol vaqtda tiklangan holatlar uchun; qoidaning `clear_for_seconds` kechikishini o'z ichiga oladi (ADR 0007, 5-bo'lim).

## Grafiklar

![detection_rate.png](detection_rate.png)

![mttd_distribution.png](mttd_distribution.png)

![timeline_example.png](timeline_example.png)
