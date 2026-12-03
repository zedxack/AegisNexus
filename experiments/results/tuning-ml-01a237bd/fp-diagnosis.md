# ML anomaly FP diagnosis (tuning-ml run)

## q=0.999 for=120s quiet=0: 0 FP

| node | UTC time | scenario | nearest injection edge (s) | to profile change (s) | cause | top features |
|---|---|---|---|---|---|---|

## q=0.999 for=30s quiet=0: 11 FP load-restart=5, profile-shift=6

| node | UTC time | scenario | nearest injection edge (s) | to profile change (s) | cause | top features |
|---|---|---|---|---|---|---|
| db-01 | 21:31:05 | after db_disk_fill_slow | +747 (end db_disk_fill_slow) | - | load-restart | net.rx_bps:std z=+5.2; net.tx_bps:std z=+5.9; net.tx_bps:slope z=-3.8 |
| file-01 | 18:08:19 | neg_shift_idle_file | +63 (start neg_shift_idle_file) | +63 | profile-shift | net.tx_bps:std z=+16.6; net.tx_bps:mean z=-15.5; net.tx_bps:slope z=-15.9 |
| file-01 | 20:07:49 | neg_shift_idle_file | +47 (start neg_shift_idle_file) | +47 | profile-shift | net.tx_bps:mean z=-14.2; net.tx_bps:std z=+19.1; net.tx_bps:slope z=-19.7 |
| file-01 | 20:21:19 | neg_shift_idle_file | +257 (end neg_shift_idle_file) | +257 | profile-shift | net.tx_bps:slope z=+16.1; net.tx_bps:std z=+17.2; net.tx_bps:mean z=-27.6 |
| file-01 | 22:11:49 | neg_shift_idle_file | +67 (start neg_shift_idle_file) | +67 | profile-shift | net.tx_bps:mean z=-15.4; net.tx_bps:std z=+16.6; net.tx_bps:slope z=-16.6 |
| web-01 | 18:08:04 | neg_shift_busy_web | +138 (end neg_shift_busy_web) | +138 | profile-shift | mem.percent:slope z=-3.2; net.tx_bps:slope z=-12.8; cpu.percent:std z=+2.2 |
| web-01 | 18:18:04 | after neg_shift_busy_web | +738 (end neg_shift_busy_web) | +738 | load-restart | net.tx_bps:slope z=+9.6; net.rx_bps:std z=+12.0; net.tx_bps:std z=+14.9 |
| web-01 | 20:07:49 | neg_shift_busy_web | +138 (end neg_shift_busy_web) | +138 | profile-shift | net.rx_bps:slope z=-8.4; net.tx_bps:std z=+23.9; net.tx_bps:mean z=-3.8 |
| web-01 | 20:17:49 | after neg_shift_busy_web | -734 (start web_cpu_sustained) | +738 | load-restart | net.tx_bps:slope z=+13.6; net.rx_bps:std z=+10.8; net.tx_bps:std z=+24.7 |
| web-01 | 22:11:34 | after neg_normal_web | +534 (end neg_normal_web) | +2486 | load-restart | net.rx_bps:slope z=-7.5; net.tx_bps:std z=+21.6; net.tx_bps:slope z=-12.5 |
| web-01 | 22:21:34 | after neg_normal_web | +1134 (end neg_normal_web) | +3086 | load-restart | mem.percent:slope z=+2.8; net.tx_bps:slope z=+15.4; net.tx_bps:mean z=-8.8 |

## q=0.99 for=30s quiet=0: 16 FP load-restart=8, post-fault=1, profile-shift=7

| node | UTC time | scenario | nearest injection edge (s) | to profile change (s) | cause | top features |
|---|---|---|---|---|---|---|
| db-01 | 21:31:05 | after db_disk_fill_slow | +747 (end db_disk_fill_slow) | - | load-restart | net.rx_bps:std z=+5.2; net.tx_bps:std z=+5.9; net.tx_bps:slope z=-3.8 |
| db-01 | 22:12:05 | db_service_flap | +173 (end db_service_flap) | - | post-fault | disk.write_bps:mean z=+1352144.8; mem.percent:mean z=+16.2; disk.write_bps:std z=+3824443.1 |
| file-01 | 17:25:34 | - | -2502 (start neg_shift_idle_file) | -2502 | load-restart | net.tx_bps:slope z=+7.4; mem.percent:mean z=+9.5; net.tx_bps:mean z=-5.6 |
| file-01 | 18:07:19 | neg_shift_idle_file | +3 (start neg_shift_idle_file) | +3 | profile-shift | mem.percent:mean z=+10.2; cpu.percent:std z=+8.4; net.rx_bps:std z=+2.6 |
| file-01 | 20:07:49 | neg_shift_idle_file | +47 (start neg_shift_idle_file) | +47 | profile-shift | net.tx_bps:mean z=-14.2; net.tx_bps:std z=+19.1; net.tx_bps:slope z=-19.7 |
| file-01 | 20:21:19 | neg_shift_idle_file | +257 (end neg_shift_idle_file) | +257 | profile-shift | net.tx_bps:slope z=+16.1; net.tx_bps:std z=+17.2; net.tx_bps:mean z=-27.6 |
| file-01 | 22:11:49 | neg_shift_idle_file | +67 (start neg_shift_idle_file) | +67 | profile-shift | net.tx_bps:mean z=-15.4; net.tx_bps:std z=+16.6; net.tx_bps:slope z=-16.6 |
| file-01 | 22:21:19 | neg_shift_idle_file | +37 (end neg_shift_idle_file) | +37 | profile-shift | net.tx_bps:slope z=+9.8; net.tx_bps:mean z=-27.3; net.tx_bps:std z=+17.4 |
| web-01 | 18:08:04 | neg_shift_busy_web | +138 (end neg_shift_busy_web) | +138 | profile-shift | mem.percent:slope z=-3.2; net.tx_bps:slope z=-12.8; cpu.percent:std z=+2.2 |
| web-01 | 18:17:19 | after neg_shift_busy_web | +693 (end neg_shift_busy_web) | +693 | load-restart | net.tx_bps:slope z=+5.9; net.tx_bps:std z=+12.3; mem.percent:mean z=+18.3 |
| web-01 | 19:53:04 | after neg_normal_web | -147 (start neg_shift_busy_web) | -147 | load-restart | net.tx_bps:slope z=-2.5; mem.percent:mean z=+17.8; cpu.percent:std z=+2.5 |
| web-01 | 20:07:19 | neg_shift_busy_web | +108 (end neg_shift_busy_web) | +108 | profile-shift | net.rx_bps:slope z=-5.9; net.tx_bps:slope z=-9.0; net.tx_bps:mean z=-1.1 |
| web-01 | 20:16:04 | after neg_shift_busy_web | +633 (end neg_shift_busy_web) | +633 | load-restart | net.tx_bps:std z=+9.7; net.tx_bps:slope z=-2.2; mem.percent:mean z=+20.1 |
| web-01 | 22:11:34 | after neg_normal_web | +534 (end neg_normal_web) | +2486 | load-restart | net.rx_bps:slope z=-7.5; net.tx_bps:std z=+21.6; net.tx_bps:slope z=-12.5 |
| web-01 | 22:17:34 | after neg_normal_web | +894 (end neg_normal_web) | +2846 | load-restart | net.tx_bps:slope z=+3.6; net.tx_bps:std z=+11.0; mem.percent:mean z=+20.5 |
| web-01 | 22:20:04 | after neg_normal_web | +1044 (end neg_normal_web) | +2996 | load-restart | mem.percent:slope z=-3.2; net.tx_bps:slope z=-8.2; net.tx_bps:std z=+11.7 |

## q=0.995 for=60s quiet=0: 12 FP load-restart=3, post-fault=3, profile-shift=6

| node | UTC time | scenario | nearest injection edge (s) | to profile change (s) | cause | top features |
|---|---|---|---|---|---|---|
| file-01 | 18:08:49 | neg_shift_idle_file | +93 (start neg_shift_idle_file) | +93 | profile-shift | net.tx_bps:std z=+17.0; net.tx_bps:mean z=-24.1; net.tx_bps:slope z=-16.7 |
| file-01 | 20:08:19 | neg_shift_idle_file | +77 (start neg_shift_idle_file) | +77 | profile-shift | net.tx_bps:std z=+19.6; net.tx_bps:mean z=-24.3; net.tx_bps:slope z=-20.7 |
| file-01 | 20:21:49 | neg_shift_idle_file | +287 (end neg_shift_idle_file) | +287 | profile-shift | net.tx_bps:slope z=+19.0; net.tx_bps:mean z=-15.9; net.tx_bps:std z=+17.8 |
| file-01 | 22:12:19 | neg_shift_idle_file | +97 (start neg_shift_idle_file) | +97 | profile-shift | net.tx_bps:std z=+16.3; net.tx_bps:mean z=-24.7; net.tx_bps:slope z=-16.2 |
| web-01 | 18:08:34 | neg_shift_busy_web | +168 (end neg_shift_busy_web) | +168 | profile-shift | mem.percent:slope z=-2.6; net.tx_bps:std z=+25.3; net.rx_bps:slope z=-8.8 |
| web-01 | 18:18:04 | after neg_shift_busy_web | +738 (end neg_shift_busy_web) | +738 | load-restart | net.tx_bps:slope z=+9.6; net.rx_bps:std z=+12.0; net.tx_bps:std z=+14.9 |
| web-01 | 18:55:34 | web_cpu_sustained | +73 (end web_cpu_sustained) | +2988 | post-fault | mem.percent:std z=+33.9; mem.percent:slope z=-17.5; mem.percent:mean z=+23.6 |
| web-01 | 20:07:49 | neg_shift_busy_web | +138 (end neg_shift_busy_web) | +138 | profile-shift | net.rx_bps:slope z=-8.4; net.tx_bps:std z=+23.9; net.tx_bps:mean z=-3.8 |
| web-01 | 20:18:19 | after neg_shift_busy_web | -704 (start web_cpu_sustained) | +768 | load-restart | net.tx_bps:slope z=+17.9; cpu.percent:std z=+2.6; net.tx_bps:std z=+27.8 |
| web-01 | 20:39:19 | web_cpu_sustained | +75 (end web_cpu_sustained) | +2028 | post-fault | mem.percent:std z=+30.3; mem.percent:mean z=+23.2; mem.percent:slope z=-15.6 |
| web-01 | 21:00:19 | web_cpu_sustained | +73 (end web_cpu_sustained) | -1188 | post-fault | mem.percent:std z=+34.5; mem.percent:slope z=-20.8; cpu.percent:std z=+5.2 |
| web-01 | 22:12:04 | after neg_normal_web | +564 (end neg_normal_web) | +2516 | load-restart | net.rx_bps:slope z=-7.3; mem.percent:mean z=+19.6; net.tx_bps:slope z=-15.2 |
