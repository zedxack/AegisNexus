# ML anomaly FP diagnosis (tuning-ml run)

## q=0.995 for=120s quiet=0: 5 FP load-restart=2, profile-shift=3

| node | UTC time | scenario | nearest injection edge (s) | to profile change (s) | cause | top features |
|---|---|---|---|---|---|---|
| file-01 | 18:09:19 | neg_shift_idle_file | +123 (start neg_shift_idle_file) | +123 | profile-shift | net.tx_bps:std z=+13.8; net.tx_bps:slope z=-11.8; net.tx_bps:dmean z=-31.1 |
| web-01 | 18:09:34 | neg_shift_busy_web | +228 (end neg_shift_busy_web) | +228 | profile-shift | net.tx_bps:std z=+13.6; net.tx_bps:dmean z=-11.5; cpu.percent:dmean z=-2.8 |
| web-01 | 18:17:04 | after neg_shift_busy_web | +678 (end neg_shift_busy_web) | +678 | load-restart | net.tx_bps:slope z=+6.6; mem.percent:std z=-3.4; net.tx_bps:std z=+12.8 |
| web-01 | 20:08:34 | neg_shift_busy_web | +183 (end neg_shift_busy_web) | +183 | profile-shift | net.tx_bps:slope z=-13.0; mem.percent:dmean z=+4.8; net.rx_bps:slope z=-7.6 |
| web-01 | 22:18:19 | after neg_normal_web | +939 (end neg_normal_web) | +2891 | load-restart | net.tx_bps:std z=+10.3; net.tx_bps:slope z=-2.3; net.rx_bps:dmean z=-5.8 |

## q=0.999 for=60s quiet=0: 12 FP load-restart=3, post-fault=3, profile-shift=6

| node | UTC time | scenario | nearest injection edge (s) | to profile change (s) | cause | top features |
|---|---|---|---|---|---|---|
| file-01 | 18:08:19 | neg_shift_idle_file | +63 (start neg_shift_idle_file) | +63 | profile-shift | net.tx_bps:std z=+16.9; net.tx_bps:slope z=-16.3; net.tx_bps:dmean z=-15.6 |
| file-01 | 20:08:19 | neg_shift_idle_file | +77 (start neg_shift_idle_file) | +77 | profile-shift | net.tx_bps:std z=+19.9; net.tx_bps:slope z=-21.2; net.rx_bps:dmean z=-6.7 |
| file-01 | 22:12:19 | neg_shift_idle_file | +97 (start neg_shift_idle_file) | +97 | profile-shift | net.tx_bps:std z=+16.5; net.tx_bps:slope z=-16.6; net.tx_bps:dmean z=-22.7 |
| web-01 | 18:08:34 | neg_shift_busy_web | +168 (end neg_shift_busy_web) | +168 | profile-shift | net.tx_bps:slope z=-15.3; net.rx_bps:slope z=-8.8; mem.percent:slope z=-2.6 |
| web-01 | 18:16:49 | after neg_shift_busy_web | +663 (end neg_shift_busy_web) | +663 | load-restart | net.tx_bps:slope z=+6.4; mem.percent:std z=-3.4; net.tx_bps:std z=+12.7 |
| web-01 | 18:55:34 | web_cpu_sustained | +73 (end web_cpu_sustained) | +2988 | post-fault | mem.percent:dmean z=+9.1; cpu.percent:std z=+6.4; mem.percent:slope z=-17.7 |
| web-01 | 20:03:34 | neg_shift_busy_web | -117 (end neg_shift_busy_web) | -117 | profile-shift | mem.percent:dmean z=+7.8; net.rx_bps:dmean z=+1.5; mem.percent:std z=+2.0 |
| web-01 | 20:07:34 | neg_shift_busy_web | +123 (end neg_shift_busy_web) | +123 | profile-shift | mem.percent:dmean z=+5.6; net.tx_bps:slope z=-9.8; net.rx_bps:slope z=-7.3 |
| web-01 | 20:39:04 | web_cpu_sustained | +60 (end web_cpu_sustained) | +2013 | post-fault | mem.percent:dmean z=+6.5; mem.percent:slope z=-21.5; cpu.percent:slope z=-10.0 |
| web-01 | 21:00:19 | web_cpu_sustained | +73 (end web_cpu_sustained) | -1188 | post-fault | mem.percent:std z=+33.9; cpu.percent:std z=+5.4; mem.percent:slope z=-20.9 |
| web-01 | 21:46:34 | after neg_shift_busy_web | -366 (start neg_normal_web) | +986 | load-restart | net.tx_bps:std z=+2.3; mem.percent:dmean z=-2.5; net.tx_bps:slope z=+2.0 |
| web-01 | 22:12:04 | after neg_normal_web | +564 (end neg_normal_web) | +2516 | load-restart | net.tx_bps:slope z=-15.4; net.rx_bps:slope z=-7.3; net.tx_bps:std z=+24.6 |

## q=0.99 for=30s quiet=0: 18 FP load-restart=9, profile-shift=9

| node | UTC time | scenario | nearest injection edge (s) | to profile change (s) | cause | top features |
|---|---|---|---|---|---|---|
| db-01 | 19:57:05 | after neg_spikes_db | +184 (end neg_spikes_db) | - | load-restart | net.tx_bps:slope z=+5.4; disk.write_bps:dmean z=-541.4; cpu.percent:slope z=+10.1 |
| db-01 | 20:06:20 | after neg_spikes_db | -733 (start db_mem_leak) | - | load-restart | disk.write_bps:dmean z=-373.1; net.tx_bps:slope z=-3.5; cpu.percent:std z=+8.3 |
| db-01 | 21:21:50 | after db_disk_fill_slow | +192 (end db_disk_fill_slow) | - | load-restart | net.tx_bps:slope z=+3.9; mem.percent:dmean z=-82.0; cpu.percent:slope z=+7.5 |
| db-01 | 21:31:05 | after db_disk_fill_slow | +747 (end db_disk_fill_slow) | - | load-restart | cpu.percent:std z=+9.3; net.tx_bps:slope z=-3.8; cpu.percent:slope z=-7.3 |
| file-01 | 17:25:34 | - | -2502 (start neg_shift_idle_file) | -2502 | load-restart | net.tx_bps:slope z=+7.5; net.tx_bps:dmean z=-7.0; net.tx_bps:std z=+11.4 |
| file-01 | 18:07:49 | neg_shift_idle_file | +33 (start neg_shift_idle_file) | +33 | profile-shift | net.tx_bps:slope z=-9.8; net.rx_bps:slope z=-4.4; net.tx_bps:std z=+11.5 |
| file-01 | 20:07:49 | neg_shift_idle_file | +47 (start neg_shift_idle_file) | +47 | profile-shift | net.tx_bps:std z=+19.4; net.tx_bps:slope z=-20.2; net.tx_bps:dmean z=-14.1 |
| file-01 | 20:21:19 | neg_shift_idle_file | +257 (end neg_shift_idle_file) | +257 | profile-shift | net.tx_bps:slope z=+16.5; net.tx_bps:dmean z=-12.1; net.tx_bps:std z=+17.4 |
| file-01 | 22:11:49 | neg_shift_idle_file | +67 (start neg_shift_idle_file) | +67 | profile-shift | net.tx_bps:std z=+16.9; net.tx_bps:slope z=-17.1; net.rx_bps:dmean z=-4.9 |
| file-01 | 22:19:34 | neg_shift_idle_file | -68 (end neg_shift_idle_file) | -68 | profile-shift | net.tx_bps:dmean z=-24.9; net.tx_bps:std z=+9.1; net.rx_bps:dmean z=-7.6 |
| web-01 | 17:56:49 | neg_shift_busy_web | +64 (start neg_shift_busy_web) | +64 | profile-shift | net.tx_bps:slope z=+2.8; net.rx_bps:slope z=+2.7; net.tx_bps:std z=+2.6 |
| web-01 | 18:08:04 | neg_shift_busy_web | +138 (end neg_shift_busy_web) | +138 | profile-shift | net.tx_bps:slope z=-13.0; cpu.percent:std z=+2.3; net.rx_bps:slope z=-9.9 |
| web-01 | 18:15:34 | after neg_shift_busy_web | +588 (end neg_shift_busy_web) | +588 | load-restart | net.tx_bps:std z=+10.6; cpu.percent:dmean z=-2.2; net.tx_bps:slope z=+2.1 |
| web-01 | 19:50:04 | after neg_normal_web | -327 (start neg_shift_busy_web) | -327 | load-restart | cpu.percent:std z=+3.8; net.tx_bps:std z=+2.4; cpu.percent:dmean z=+2.4 |
| web-01 | 20:03:04 | neg_shift_busy_web | -147 (end neg_shift_busy_web) | -147 | profile-shift | mem.percent:dmean z=+6.2; mem.percent:slope z=+3.7; net.tx_bps:std z=-2.0 |
| web-01 | 20:07:04 | neg_shift_busy_web | +93 (end neg_shift_busy_web) | +93 | profile-shift | net.tx_bps:slope z=-2.7; net.rx_bps:slope z=-2.6; mem.percent:dmean z=+3.9 |
| web-01 | 21:46:04 | after neg_shift_busy_web | -396 (start neg_normal_web) | +956 | load-restart | net.tx_bps:slope z=+2.2; mem.percent:dmean z=-3.5; net.tx_bps:std z=+2.5 |
| web-01 | 22:11:34 | after neg_normal_web | +534 (end neg_normal_web) | +2486 | load-restart | net.tx_bps:slope z=-12.7; net.rx_bps:slope z=-7.5; net.tx_bps:std z=+21.6 |
