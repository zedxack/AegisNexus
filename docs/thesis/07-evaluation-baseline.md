# 07 — Baholash freymvorki va baseline (Stage 7)

> Holat: freymvork qurildi va **tekshirildi** (smoke va tekshiruv run'lari, n = 1). Rasmiy baseline
> (`baseline.yml`, 5 takrorlash, detection + full) **hali tugallanmagan** — quyidagi "Baseline natijalari"
> bo'limi shuning uchun to'ldirilmagan. Bu yozuvdagi har bir raqam haqiqiy buyruq chiqishidan olingan;
> n = 1 bo'lgan raqamlar **statistika emas**, faqat freymvork ishlashining isboti.

## 1. Muammo
Adaptiv va ML aniqlash (8–9-bosqichlar) statik chegaralardan yaxshiroq ekanini ko'rsatish uchun
takrorlanadigan eksperiment kerak: qayd etilgan haqiqat (ground truth), bir xil stsenariylar, aniq
metrika formulalari, ishonch intervallari. To'liq dizayn: ADR 0007.

## 2. Usul (qisqacha)
* **Ground truth** — `fault_injections` jadvali: har bir injeksiya `injected_at`/`cleared_at`/`expected_rules`
  bilan oldindan DB'ga yoziladi (jarayon uzilsa ham yo'qolmaydi).
* **Moslashtirish**: alert shu node'da `[injected_at, cleared_at + 60 s]` oynasida boshlangan bo'lsa —
  aniqlash. Oynadan tashqari alert — false positive (kechikkanlari ham).
* **Metrikalar**: recall (Wilson 95%), MTTD (n, mean, median, p95, std, bootstrap 95% CI), precision,
  FP/soat; full rejimda MTTR va avto-tuzatish muvaffaqiyati. Asosiy metrikalar **alert/nosozlik**
  darajasida: insident-darajali MTTR kesishgan nosozliklarda buziladi (bir serverda bitta ochiq insident).
* **Izolyatsiya**: har bir injeksiyadan oldin node'da firing alert va ochiq insident yo'qligi kutiladi
  + 60 s settle; ketma-ket injeksiyalar imkon qadar turli node'larda (insident yopilishi boshqa node
  stsenariysi bilan qoplanadi).
* **Rejimlar**: `detection` (responder kill switch yoqilgan) va `full` (eval-profil: faqat playbook
  cooldown/rate-limit yumshatiladi; Telegram o'chiriladi; L3 ni simulyatsiya qilingan operator 60 s dan
  keyin tasdiqlaydi).
* **Nosozlik katalogi**: aniq — stop-service, cpu 100%, mem ~93%, disk to'lishi; nozik — cpu ~65–70%
  barqaror, xotira "oqishi" (chiziqli o'sish, 80% gacha), disk o'sishi (80% gacha), servis flapping
  (20 s/20 s); negativ — nosozliksiz yuklama (oddiy va majburiy benign burst'lar bilan).

## 3. Amalga oshirish
`backend/app/experiments/` (host-side, `python -m app.experiments run|resume|report|list`), migratsiya 0006,
`testbed/loadgen/` (fon yuklamasi), `deploy/docker-compose.eval.yml`, `experiments/plans/*.yml`.
Qayta tiklanuvchan (holat DB'da, `resume`), bitta runner (advisory lock), uyqu (suspend) aniqlanadi.
Qarang: `docs/experiments.md`.

## 4. Fon yuklamasi: o'lchangan narx
Profillar uchun testbed'ning haqiqiy yuklanishi (agentning `cpu.percent` metrikasi, node CPU limiti 0.5
yadro; 4 daqiqalik oynalar, 15 s namunalar; `docker stats` — loadgen konteyneri, bir yadroga nisbatan %):

| Profil | web-01 CPU % (o'rt. / maks.) | db-01 CPU % | file-01 CPU % | loadgen CPU (o'rt. / maks.) |
|---|---|---|---|---|
| idle | 1.5 / 2.0 | 1.6 / 4.6 | 1.2 / 1.6 | 0.3 / 0.8 |
| normal | 32.1 / 59.3 | 17.0 / 28.2 | 3.3 / 15.7 | 10.0 / 27.7 |
| busy | 55.7 / 75.7 | 50.1 / 69.4 | 3.0 / 4.3 | 14.8 / 21.5 |

Loadgen konteyneri
`cpus: 0.25` bilan cheklangan, bir yadroning ~10–15% ini ishlatadi — i5-6200U uchun qabul qilinadigan.
Oddiy/busy profillarda 4 daqiqada alert chiqmadi (oraliqdagi yagona alert — `server_offline`, men
testbed'ni qayta yaratgan paytda). Muhim dizayn qarori: dastlabki yengil yuklama (web ≈ 4%) benign
burst'larni ahamiyatsiz qilgan edi, shuning uchun nginx'da CPU-qimmat `/report` (gzip ~100 KB) va
kattaroq db so'rovlar qo'shildi: yuklamaning qimmati serverda, generatorda emas.

## 5. Tekshiruv run'lari (n = 1, statistika emas)
**Smoke (detection, 3 stsenariy)**: `web_cpu_100` (aniq) — aniqlandi, MTTD 83.9 s (alert 83.9 s da
`cpu_high`); `db_cpu_sustained` (nozik, ~62–68% CPU, 150 s) — **aniqlanmadi** (statik qoida 90% talab
qiladi); `file_neg_normal` — 0 FP. Detection rejimda `cpu_high` uchun 2 ta playbook amali
`skipped(kill_switch)` deb yozildi. Hisobot: results.csv, summary.md, 3 ta PNG yaratildi.

**Full rejim tekshiruvi (web-01, eval-profil)**:

| Stsenariy | MTTD, s | Tuzatish | MTTR, s |
|---|---|---|---|
| `web_stop_service` (nginx) | 41.3 | `restart_failed_service` (L1), post-check o'tdi | 86.6 |
| `web_cpu_100` | 87.4 | `kill_cpu_hog` (L3) 60 s dan keyin simulyatsiya qilingan operator tasdiqladi | 223.3 |
| `web_mem_high` | 70.0 | `kill_mem_hog` (L3), shu operator | 205.9 |
| `web_disk_full` (eski log fayl) | 48.8 | `cleanup_old_logs` (L2) | 124.4 |

Har bir qiymat bitta injeksiya; MTTR'ga `clear_for_seconds` (30–60 s) kechikishi va L3 uchun 60 s sun'iy
operator kechikishi kiradi.

## 6. Topilmalar (tekshiruv jarayonida aniqlangan muammolar)
1. **Eski log tuzatiladi, faol to'lish — yo'q.** Birinchi `disk` stsenariysi (yangi `.fill` fayl) uchun
   `cleanup_old_logs` 2 marta bajarildi, post-check muvaffaqiyatsiz (disk 100% qoldi): playbook faqat
   60 daqiqadan eski `*.log` ni o'chiradi (xavfsizlik uchun). Stsenariy "eskirgan log to'lib qolishi"
   ga o'zgartirildi (mtime −2 soat); faol to'layotgan log fayli bu playbook bilan **tuzatilmaydi**.
2. **Tuzatish qamrovi cheklangan.** cpu/mem/disk playbook'lari faqat `web` roli uchun: db-01/file-01 da
   cpu/mem nosozligi aniqlanadi, lekin avtomatik tuzatilmaydi (alert → faqat diagnostika).
   Shuning uchun full-rejim MTTR stsenariylari web-01 da.
3. **Kichik MTTR zaxirasi.** 240 s davomiylikda cpu uchun MTTR 223 s (17 s zaxira) chiqdi; tuzatilgan
   holatni "tiklanmadi" deb noto'g'ri belgilamaslik uchun L3 stsenariylari 360 s ga uzaytirildi.
4. **Insident yopilishi ~5 daqiqa** (`incident_resolve_after_seconds = 300`) har bir aniqlangan
   nosozlikdan keyin izolyatsiya kutishini uzaytiradi; sozlama o'zgartirilmadi, buning o'rniga
   ketma-ket stsenariylar turli node'larda joylashtirildi.
5. **Laptopning uyquga ketishi o'lchovni buzadi.** Kalibrlash paytida noutbuk ~1 soatga suspend bo'ldi
   (systemd-logind). Endi `make experiment*` `systemd-inhibit` ostida ishlaydi va runner suspend'ni
   (monotonic va devor soati farqi) aniqlab, shu injeksiyani bekor qilib qayta navbatga qo'yadi.
6. **Telegram.** Eval-profilda analyzer va responder uchun Telegram o'chiriladi (aks holda yuzlab test
   xabarlari haqiqiy chatga ketardi).
7. **Agent integratsion testi beqarorligi.** `make test` ning bir ishga tushirishida
   `test_metrics_keep_flowing_while_a_long_command_runs` muvaffaqiyatsiz bo'ldi (loadgen va testbed
   ishlayotgan laptopda); alohida qayta ishga tushirishda 5/5 o'tdi. Sabab to'liq aniqlanmagan
   (ehtimol CPU raqobati) — ochiq savol.

## 7. Baseline natijalari
**O'lchanmagan.** Rasmiy baseline run'lari (`make experiment-baseline`) ishga tushirilganda shu bo'limga
(stsenariy bo'yicha recall, MTTD, FP/soat; full rejimda MTTR va muvaffaqiyat) haqiqiy jadvallar
`experiments/results/baseline-*/summary.md` dan ko'chiriladi. Smoke natijasi (nozik cpu aniqlanmadi) —
faraz: statik chegaralar nozik nosozliklarni o'tkazib yuboradi; n = 5 gacha tasdiqlanmagan.

## 8. Cheklovlar
Kichik n (5), sintetik nosozliklar (men loyihalaganman), bitta laptop (raqobat), 15 s granulyarlik,
simulyatsiya qilingan operator, eval-profil (cooldown/rate-limit yumshatilgan), qoida kaliti hisobga
olinmaydi, tasodifiy yuklama bitta seed bilan ham aynan takrorlanmaydi. Batafsil: ADR 0007, 12-bo'lim.
