# Eksperiment natijalari: `baseline` (detection)

- Run ID: `01a22a70-d703-773b-9fc8-486f043bc14d`
- Reja: `baseline` (sha256 `ed8db27649cb`)
- Rejim: **detection**, yuklama profili: **normal**
- Boshlangan: 2026-11-30T03:12:50.212670Z; tugagan: 2026-12-01T01:18:03.176566Z (7.06 soat, aborted oynalar chiqarilgan)
- Qoidalar sha256: `11d2a4524f2f`; git: `fb452dbac4`
- Tolerantlik: 60 s; settle: 60 s; takrorlash: 5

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
| FP / soat (faqat negativ stsenariylar: 0.84 soat) | 0.00 (FP: 0) |
| Aborted injeksiyalar / ularning oynasidagi chiqarilgan alertlar | 14 / 59 |

## 2. Stsenariylar bo'yicha aniqlash (MTTD, soniya)

| Stsenariy | Tur | Node | n | Aniqlangan | Recall [Wilson 95%] | MTTD mean | median | p95 | std | mean 95% CI (bootstrap) |
|---|---|---|---|---|---|---|---|---|---|---|
| `db_mem_leak` | nozik | db-01 | 5 | 0 | 0% [0–43]% | — | — | — | — | — |
| `db_service_flap` | nozik | db-01 | 5 | 0 | 0% [0–43]% | — | — | — | — | — |
| `db_stop_service` | aniq | db-01 | 5 | 5 | 100% [57–100]% | 44.4 | 43.0 | 48.6 | 3.2 | [42.2; 47.0] |
| `file_disk_trend` | nozik | file-01 | 5 | 0 | 0% [0–43]% | — | — | — | — | — |
| `web_cpu_100` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 87.0 | 88.2 | 93.8 | 6.5 | [81.7; 92.0] |
| `web_cpu_sustained` | nozik | web-01 | 5 | 0 | 0% [0–43]% | — | — | — | — | — |
| `web_disk_full` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 40.7 | 41.0 | 44.6 | 4.5 | [36.9; 43.8] |
| `web_mem_high` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 75.7 | 74.4 | 85.6 | 7.5 | [70.6; 81.9] |
| `web_stop_service` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 42.7 | 43.4 | 45.3 | 2.8 | [40.2; 44.7] |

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

## Grafiklar

![detection_rate.png](detection_rate.png)

![mttd_distribution.png](mttd_distribution.png)

![timeline_example.png](timeline_example.png)
