# L1 yuklama sinovi

Har bir satr bitta bosqichni bildiradi. Vaqtlar UTC. Qabul kechikishi HTTPS orqali so'rov yuborishdan yaroqli tasdiqqacha o'lchandi.

| Server | Vaqt (s) | So'rov | Xato (%) | Qabul p50 / p95 / p99 (ms) | Yig'ilgan nuqta | Yo'qolgan | PostgreSQL o'sishi (MiB) |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 3 | 600.0 | 120 | 0.00 | 28.7 / 95.0 / 152.1 | 1920 | 0 | 0.69 |
| 13 | 600.0 | 520 | 0.00 | 27.1 / 65.2 / 150.7 | 7120 | 0 | 1.38 |
| 53 | 600.0 | 2120 | 0.00 | 22.2 / 48.4 / 243.3 | 27920 | 0 | 5.36 |
| 103 | 600.0 | 4120 | 0.00 | 22.7 / 103.2 / 738.2 | 53920 | 0 | 9.66 |

| Server | Analyzer sikli p50 / p95 (ms) | Sikl soni | Dashboard p50 / p95 (ms) | API so'rov / xato | CPU nosozligi MTTD (s) | Min. bo'sh RAM (MiB) |
|---:|---:|---:|---:|---:|---:|---:|
| 3 | 142.6 / 383.3 | 39 | 65.1 / 139.4 | 40 / 0 | 86.9 | 5566 |
| 13 | 257.7 / 636.6 | 40 | 115.3 / 197.3 | 40 / 0 | 95.6 | 5588 |
| 53 | 665.7 / 939.3 | 38 | 254.0 / 374.9 | 40 / 0 | 94.6 | 5574 |
| 103 | 1327.1 / 2629.8 | 36 | 540.8 / 886.3 | 40 / 0 | 90.1 | 5545 |

| Server | Xizmat | CPU p95 / maksimum (% bitta yadro) | RAM p95 / maksimum (MiB) |
|---:|---|---:|---:|
| 3 | backend | 15.5 / 48.1 | 89.8 / 97.0 |
| 13 | backend | 42.1 / 55.1 | 88.8 / 90.0 |
| 53 | backend | 59.8 / 78.8 | 97.3 / 98.6 |
| 103 | backend | 61.7 / 67.4 | 111.2 / 112.8 |
| 3 | analyzer | 59.8 / 98.4 | 64.0 / 105.6 |
| 13 | analyzer | 31.7 / 57.9 | 66.6 / 77.5 |
| 53 | analyzer | 91.4 / 99.4 | 82.6 / 105.7 |
| 103 | analyzer | 91.2 / 96.5 | 84.6 / 108.8 |
| 3 | db | 14.6 / 19.3 | 83.2 / 85.5 |
| 13 | db | 16.7 / 19.3 | 85.1 / 86.0 |
| 53 | db | 18.0 / 20.7 | 94.8 / 99.8 |
| 103 | db | 19.3 / 26.0 | 111.1 / 115.1 |

![Kechikish va MTTD](kechikish.png)

![Xizmatlar resurslari](resurslar.png)
