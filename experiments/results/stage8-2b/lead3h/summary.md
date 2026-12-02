### Umumiy (jonli arm'lar)

| Arm | Nosozliklar | Nozik | Aniq | Alertlar | FP | FP (salbiy) |
|---|---|---|---|---|---|---|
| A: static (Stage 7, live) | 25/45 | 0/20 | 25/25 | 40 | 0 | 0 |
| B: static+adaptive (live) | 45/45 | 20/20 | 25/25 | 89 | 0 | 0 |
| B static only | 25/45 | 0/20 | 25/25 | 40 | 0 | 0 |
| B adaptive only | 35/45 | 20/20 | 15/25 | 49 | 0 | 0 |

### Stsenariy bo'yicha recall va MTTD (median [bootstrap 95 % CI], s)

| Stsenariy | A recall | B recall | B Wilson 95 % | B faqat adaptiv | MTTD A | MTTD B |
|---|---|---|---|---|---|---|
| db_mem_leak | 0/5 | 5/5 | [0.57; 1.00] | 5/5 | — | 113 [104; 135] s |
| db_service_flap | 0/5 | 5/5 | [0.57; 1.00] | 5/5 | — | 76 [72; 81] s |
| db_stop_service | 5/5 | 5/5 | [0.57; 1.00] | 0/5 | 43 [41; 49] s | 43 [33; 56] s |
| file_disk_trend | 0/5 | 5/5 | [0.57; 1.00] | 5/5 | — | 184 [179; 195] s |
| web_cpu_100 | 5/5 | 5/5 | [0.57; 1.00] | 5/5 | 88 [77; 95] s | 74 [67; 88] s |
| web_cpu_sustained | 0/5 | 5/5 | [0.57; 1.00] | 5/5 | — | 91 [80; 96] s |
| web_disk_full | 5/5 | 5/5 | [0.57; 1.00] | 5/5 | 41 [33; 45] s | 43 [31; 59] s |
| web_mem_high | 5/5 | 5/5 | [0.57; 1.00] | 5/5 | 74 [69; 88] s | 45 [42; 50] s |
| web_stop_service | 5/5 | 5/5 | [0.57; 1.00] | 0/5 | 43 [38; 46] s | 43 [40; 47] s |

### Juftlashgan taqqoslash (scenario, repetition) — McNemar exact

* **all**: ikkalasi 25, faqat A 0, faqat B 20, hech biri 0 (n=45); McNemar exact p=1.9e-06.
* **subtle**: ikkalasi 0, faqat A 0, faqat B 20, hech biri 0 (n=20); McNemar exact p=1.9e-06.
* **obvious**: ikkalasi 25, faqat A 0, faqat B 0, hech biri 0 (n=25); McNemar exact p=1. Diskordant juftlar < 6: test ma'lumotsiz (n kichik).

### B: har bir nosozlik turiga bog'langan alertlar (aniqlovchi bo'yicha)

* cpu: adaptive:cpu_anomaly ×5, static:cpu_high ×5
* cpu-sustained: adaptive:cpu_anomaly ×5
* disk: static:disk_crit ×5, static:disk_warn ×5, adaptive:disk_anomaly ×5
* disk-trend: adaptive:disk_anomaly ×5
* mem: adaptive:mem_drift ×5, adaptive:mem_anomaly ×5, static:mem_high ×5
* mem-leak: adaptive:mem_drift ×5, adaptive:mem_anomaly ×4
* service-flap: adaptive:service_flapping ×10
* stop-service: static:service_down ×20
* Bir nechta injeksiyaga bog'langan alertlar: 0

### Yolg'on ijobiy (FP)

* Soak (segment 1–4): 0 ta FP / 4.67 soat → 0.00/soat, 95 % aniq Poisson [0.00; 0.79]
* A salbiy stsenariylar: 0 ta / 0.84 soat = 0.00/soat, 95 % aniq Poisson [0.00; 4.41]
* B salbiy stsenariylar: 0 ta / 0.83 soat = 0.00/soat, 95 % aniq Poisson [0.00; 4.42]
* B butun run: 0 ta / 6.74 soat = 0.00/soat, 95 % aniq Poisson [0.00; 0.55]
* B salbiy + soak: 0 ta / 5.50 soat = 0.00/soat, 95 % aniq Poisson [0.00; 0.67]

### REPLAY (ikkilamchi tahlil; jonli o'lchov EMAS) va ablation

| Arm | Konfiguratsiya | Nosozlik | Nozik | cpu-sust. | mem-leak | disk-trend | flap | alertlar | FP |
|---|---|---|---|---|---|---|---|---|---|
| A | static + replay(all adaptive) | 42/45 | 17/20 | 2/5 | 5/5 | 5/5 | 5/5 | 86 | 0 |
| A | static only | 25/45 | 0/20 | 0/5 | 0/5 | 0/5 | 0/5 | 40 | 0 |
| A | replay adaptive ONLY (without static) | 32/45 | 17/20 | 2/5 | 5/5 | 5/5 | 5/5 | 46 | 0 |
| A | static + replay, WITHOUT cpu_anomaly | 40/45 | 15/20 | 0/5 | 5/5 | 5/5 | 5/5 | 79 | 0 |
| A | static + replay, WITHOUT mem_anomaly | 42/45 | 17/20 | 2/5 | 5/5 | 5/5 | 5/5 | 77 | 0 |
| A | static + replay, WITHOUT disk_anomaly | 37/45 | 12/20 | 2/5 | 5/5 | 0/5 | 5/5 | 76 | 0 |
| A | static + replay, WITHOUT mem_drift | 41/45 | 16/20 | 2/5 | 4/5 | 5/5 | 5/5 | 76 | 0 |
| A | static + replay, WITHOUT service_flapping | 37/45 | 12/20 | 2/5 | 5/5 | 5/5 | 0/5 | 76 | 0 |
| B | static + replay(all adaptive) | 45/45 | 20/20 | 5/5 | 5/5 | 5/5 | 5/5 | 89 | 0 |
| B | static only | 25/45 | 0/20 | 0/5 | 0/5 | 0/5 | 0/5 | 40 | 0 |
| B | replay adaptive ONLY (without static) | 35/45 | 20/20 | 5/5 | 5/5 | 5/5 | 5/5 | 49 | 0 |
| B | static + replay, WITHOUT cpu_anomaly | 40/45 | 15/20 | 0/5 | 5/5 | 5/5 | 5/5 | 79 | 0 |
| B | static + replay, WITHOUT mem_anomaly | 45/45 | 20/20 | 5/5 | 5/5 | 5/5 | 5/5 | 80 | 0 |
| B | static + replay, WITHOUT disk_anomaly | 40/45 | 15/20 | 5/5 | 5/5 | 0/5 | 5/5 | 79 | 0 |
| B | static + replay, WITHOUT mem_drift | 44/45 | 19/20 | 5/5 | 4/5 | 5/5 | 5/5 | 79 | 0 |
| B | static + replay, WITHOUT service_flapping | 40/45 | 15/20 | 5/5 | 5/5 | 5/5 | 0/5 | 79 | 0 |

* A jonli vs A+replay (juft): ikkalasi 25, faqat jonli A 0, faqat A+replay 17, hech biri 3 (n=45); McNemar exact p=1.5e-05.
* B: jonli adaptiv alertlar / replay: (49, 49)
