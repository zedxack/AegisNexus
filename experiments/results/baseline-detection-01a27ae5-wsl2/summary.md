# Eksperiment natijalari: `baseline` (detection)

- Run ID: `01a27ae5-fd43-7738-bf2a-e64e41751cc8`
- Reja: `baseline` (sha256 `ed8db27649cb`)
- Rejim: **detection**, yuklama profili: **normal**
- Boshlangan: 2026-12-15T18:10:30.055866Z; tugagan: 2026-12-16T00:53:52.836953Z (6.72 soat, aborted oynalar chiqarilgan)
- Qoidalar sha256: `11d2a4524f2f`; git: `282ff6b7ad`
- Tolerantlik: 60 s; settle: 60 s; takrorlash: 5

## 1. Umumiy ko'rsatkichlar

| Ko'rsatkich | Qiymat |
|---|---|
| Nosozlik injeksiyalari (n) | 45 |
| Aniqlangan | 44 |
| **Recall (umumiy)** | 98% [88–100]% (Wilson 95%) |
| Recall: aniq (obvious) | 25/25 |
| Recall: nozik (subtle) | 19/20 |
| Alertlar jami / TP / FP | 88 / 88 / 0 |
| **Precision** | 100% |
| **FP / soat** (butun run) | 0.00 |
| FP / soat (faqat negativ stsenariylar: 0.84 soat) | 0.00 (FP: 0) |
| Aborted injeksiyalar / ularning oynasidagi chiqarilgan alertlar | 0 / 0 |

## 2. Stsenariylar bo'yicha aniqlash (MTTD, soniya)

| Stsenariy | Tur | Node | n | Aniqlangan | Recall [Wilson 95%] | MTTD mean | median | p95 | std | mean 95% CI (bootstrap) |
|---|---|---|---|---|---|---|---|---|---|---|
| `db_mem_leak` | nozik | db-01 | 5 | 5 | 100% [57–100]% | 80.3 | 44.9 | 172.1 | 66.3 | [42.5; 141.1] |
| `db_service_flap` | nozik | db-01 | 5 | 5 | 100% [57–100]% | 82.0 | 86.4 | 89.5 | 8.2 | [75.3; 88.1] |
| `db_stop_service` | aniq | db-01 | 5 | 5 | 100% [57–100]% | 43.8 | 43.7 | 46.9 | 2.6 | [41.8; 45.9] |
| `file_disk_trend` | nozik | file-01 | 5 | 5 | 100% [57–100]% | 188.4 | 194.1 | 195.9 | 9.0 | [181.7; 195.0] |
| `web_cpu_100` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 77.2 | 76.2 | 85.6 | 6.4 | [72.8; 82.8] |
| `web_cpu_sustained` | nozik | web-01 | 5 | 4 | 80% [38–96]% | 81.3 | 80.5 | 89.6 | 8.0 | [74.6; 88.0] |
| `web_disk_full` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 43.0 | 43.2 | 44.1 | 1.0 | [42.2; 43.8] |
| `web_mem_high` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 55.3 | 56.9 | 71.4 | 13.1 | [45.7; 65.4] |
| `web_stop_service` | aniq | web-01 | 5 | 5 | 100% [57–100]% | 47.0 | 46.1 | 54.0 | 5.2 | [43.7; 51.4] |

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
| `web_cpu_sustained` | 0/0 | 4 |
| `web_disk_full` | 5/5 | 15 |
| `web_mem_high` | 5/5 | 15 |
| `web_stop_service` | 5/5 | 10 |

## Grafiklar

![detection_rate.png](detection_rate.png)

![mttd_distribution.png](mttd_distribution.png)

![timeline_example.png](timeline_example.png)

