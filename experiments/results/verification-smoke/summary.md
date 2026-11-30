# Eksperiment natijalari: `smoke` (detection)

- Run ID: `01a229b8-fbe2-7ac0-8bd7-a8a70b24d038`
- Reja: `smoke` (sha256 `5be5ebe269e9`)
- Rejim: **detection**, yuklama profili: **normal**
- Boshlangan: 2026-11-29T23:51:58.675755Z; tugagan: 2026-11-30T00:01:23.370893Z (0.16 soat, aborted oynalar chiqarilgan)
- Qoidalar sha256: `11d2a4524f2f`; git: `1e4a41391f` (dirty)
- Tolerantlik: 60 s; settle: 20 s; takrorlash: 1

## 1. Umumiy ko'rsatkichlar

| Ko'rsatkich | Qiymat |
|---|---|
| Nosozlik injeksiyalari (n) | 2 |
| Aniqlangan | 1 |
| **Recall (umumiy)** | 50% [9–91]% (Wilson 95%) |
| Recall: aniq (obvious) | 1/1 |
| Recall: nozik (subtle) | 0/1 |
| Alertlar jami / TP / FP | 1 / 1 / 0 |
| **Precision** | 100% |
| **FP / soat** (butun run) | 0.00 |
| FP / soat (faqat negativ stsenariylar: 0.03 soat) | 0.00 (FP: 0) |
| Aborted injeksiyalar / ularning oynasidagi chiqarilgan alertlar | 0 / 0 |

## 2. Stsenariylar bo'yicha aniqlash (MTTD, soniya)

| Stsenariy | Tur | Node | n | Aniqlangan | Recall [Wilson 95%] | MTTD mean | median | p95 | std | mean 95% CI (bootstrap) |
|---|---|---|---|---|---|---|---|---|---|---|
| `db_cpu_sustained` | nozik | db-01 | 1 | 0 | 0% [0–79]% | — | — | — | — | — |
| `web_cpu_100` | aniq | web-01 | 1 | 1 | 100% [21–100]% | 83.9 | 83.9 | 83.9 | — | — |

MTTD faqat aniqlangan injeksiyalar bo'yicha (n = aniqlanganlar soni); aniqlanmagan injeksiyada kechikish yo'q. Bo'sh (—) = hech biri aniqlanmagan.

## 3. Negativ stsenariylar (nosozlik yo'q)

| Stsenariy | Node | n | Oynadagi FP alertlar |
|---|---|---|---|
| `file_neg_normal` | file-01 | 1 | 0 |

## 4. Kutilgan qoida mosligi

| Stsenariy | Kutilgan qoidalar bilan mos aniqlash | Mos kelgan alertlar |
|---|---|---|
| `db_cpu_sustained` | 0/0 | 0 |
| `web_cpu_100` | 1/1 | 1 |

## Grafiklar

![detection_rate.png](detection_rate.png)

![mttd_distribution.png](mttd_distribution.png)

![timeline_example.png](timeline_example.png)

