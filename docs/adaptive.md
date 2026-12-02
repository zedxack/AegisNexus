# Adaptiv aniqlash — foydalanish (ADR 0008)

* Konfiguratsiya: `deploy/rules/adaptive.yml` (tahrirdan keyin `analyzer` ni qayta ishga tushiring).
  Noto'g'ri fayl — analyzer ishga tushmaydi (exit 2). `ADAPTIVE_ENABLED=false` — faqat static qoidalar.
* Kalitlar: `cpu_anomaly`, `mem_anomaly`, `disk_anomaly`, `mem_drift`, `service_flapping`
  (`detector='adaptive'`, severity `warning`).
* Holatni ko'rish: `python -m app.cli detectors show [--detector KEY] [--hostname H]`.
* Qayta hisoblash: analyzer'ni to'xtating, so'ng `python -m app.cli detectors rebuild --hours 24`.
* Responder: adaptiv alert faqat `diagnostics.collect` (L1) playbook'ini ishga tushiradi.
* Parametrlar **muzlatilgan** (2a-faza): tuning run `01a23039` natijasi, `experiments/results/tuning-01a23039/`;
  qoida tanlovi — boshlang'ich qiymatlar (k=4, alpha=0.01, for_seconds=60, sigma×1, h=12). Tafsilot: `docs/thesis/08-adaptive-tuning.md`.

## Tuning: oldindan e'lon qilingan tanlash qoidasi (pre-registration, ADR 0008 §7)

> Bu bo'lim tuning ma'lumotlari **paydo bo'lishidan oldin** alohida commit sifatida yozilgan
> (git vaqti buni isbotlaydi). Qiymatlar ma'lumotni ko'rgandan keyin o'zgartirilmaydi; o'zgarsa —
> bu chetga chiqish (deviation) sifatida hisobotda ochiq yoziladi.

### Ma'lumot manbai
* Reja: `experiments/plans/tuning.yml` (baseline bilan bir xil nosozlik turlari: 4 nozik + 2 salbiy,
  lekin **boshqa** intensivlik/davomiylik; test sharoitlari qayta ishlatilmaydi).
* Bitta jonli yugurish: `detection` rejimi, `REPEAT=3`, adaptiv yoqilgan, **boshlang'ich**
  parametrlar. Yugurishdan oldin ≥ 70 daqiqalik "soak" (nosozliksiz, `normal` yuk, loadgen qayta
  ishga tushirilgandan keyin) — detektor warm-up'i (240 namuna = 1 soat) tugab, mavsumiy bucket'lar
  to'lishi uchun. Soak ham, yugurish ham `metric_samples` ga yoziladi.
* **Replay oynasi** = [soak boshlanishi, tuning yugurishining tugashi]. **Baholash oynasi** =
  [tuning yugurishining boshlanishi, tugashi]. Replay vositasi `baseline` rejasining yugurishlari
  yoki ularning vaqt oralig'i bilan kesishgan oynani rad etadi. `baseline.yml` ma'lumotlari
  (natijalar, alertlar, namunalar) tuning davomida **ko'rilmaydi**.
* Replay shu detektor kodining o'zini (`step` + `advance`) ishlatadi, DB'ga yozmaydi; jonli
  chiqish bilan bir xilligi testlarda tekshiriladi.

### Parametrlar to'ri (3⁵ = 243 konfiguratsiya)
| Parametr | Qiymatlar | Qayerga tegishli | Boshlang'ich |
|---|---|---|---|
| `k` | 3, 4, 5 | `cpu_anomaly`, `mem_anomaly`, `disk_anomaly` | 4 |
| `alpha` | 0.005, 0.01, 0.03 | shu uchtasi | 0.01 |
| `for_seconds` | 30, 60, 120 | shu uchtasi (CUSUM `for_seconds` = 30 qoladi) | 60 |
| `sigma_scale` | 0.5, 1, 2 | `min_sigma` ga ko'paytiruvchi: ewma'lar (3.0 / 1.0 / 0.5) va `mem_drift` (1.0) | 1 |
| `h` | 6, 8, 12 | `mem_drift` (CUSUM) | 12 |

Tuning **qilinmaydi** (domen cheklovlari yoki o'zgarmas): `min_value`, `min_delta`, `warmup_samples`,
`clear_for_seconds`, mavsumiylik (davr, bucket'lar), `alpha_slow`, `allowance`, `max_freeze_seconds`,
`service_flapping` (oyna 300 s, ≥ 4 o'tish).

### Maqsad funksiyasi
Har konfiguratsiya uchun tuning yugurishining yozilgan namunalari replay qilinadi, hosil bo'lgan
**barcha adaptiv alertlar** `matching.match` (Stage 7 dagi aynan shu 1–5 qoidalar, tolerantlik 60 s)
bilan injeksiyalarga bog'lanadi. Keyin:

* **R** (nozik recall) = kamida bitta adaptiv alert bilan topilgan *nozik* injeksiyalar soni /
  barcha nozik injeksiyalar (REPEAT=3 da 12 ta: cpu-sustained, mem-leak, disk-trend, service-flap).
* **FP/soat** = injeksiyaga bog'lanmagan adaptiv alertlar soni (baholash oynasida, to'xtatilgan
  oynalardan tashqari) / toza soatlar. Toza vaqt = baholash oynasi − har bir nosozlik
  injeksiyasining `[injected_at, cleared_at + tolerantlik]` oralig'i (salbiy stsenariylar toza vaqt).
* **A** = baholash oynasidagi barcha adaptiv alertlar soni (TP + FP).

**Qoida (qat'iy, leksikografik):**
1. Cheklov: `FP/soat ≤ X`, **X = 0.5** (3 serverli testbed bo'yicha jami; ≈ 2 soatda 1 ta yolg'on
   alert — operator uchun chidasa bo'ladigan daraja; real muhitda har server uchun alohida
   kuzatiladi).
2. Cheklovni qanoatlantirganlar orasidan **R ni maksimallashtirish**.
3. R teng bo'lsa — **kamroq alert** (A minimal).
4. Yana teng bo'lsa — **soddaroq parametrlar**: boshlang'ich qiymatlardan farq qiladigan
   parametrlar soni minimal (5 tadan).
5. Yana teng bo'lsa — (k, alpha, for_seconds, sigma_scale, h) kortejining leksikografik
   eng kichigi (determinizm uchun).

**Zaxira qoida:** agar hech bir konfiguratsiya 1-shartni bajarmasa, FP/soat minimal bo'lganlar
orasidan 2–5-qadamlar qo'llanadi va bu holat hisobotda alohida ta'kidlanadi.

Tanlash kod bilan bajariladi (qo'lda aralashuvsiz); hamma 243 konfiguratsiya (yomonlari ham)
jadvalda ko'rsatiladi. MTTD maqsadga kirmaydi (replay'da alert vaqti namuna vaqtiga teng, jonli
tsiklda ≤ 15 s kechikadi — bu alohida eslatiladi). **Cheklov:** REPEAT=3 da R ning ruxsat etilgan
qadami 1/12 va toza vaqt bir necha soat — natija statistik jihatdan kam ishonchli; bu hisobotda
aytiladi, ishonch oralig'i keltiriladi.

### Tuning vositasi (replay)
* `python -m app.experiments tune RUN_ID --soak-start <ISO+UTC> [--base PATH] [--out DIR]`
  (host tomonda, `cd backend`). Tuning yugurishining yozilgan `metric_samples` ni 243 konfiguratsiya
  uchun detektor kodidan **DB'ga yozmasdan** o'tkazadi, yuqoridagi qoidani qo'llaydi va
  `experiments/results/tuning-<run>/` ga `grid.csv`, `grid.md`, `selection.json`,
  `adaptive.initial.yml` yozadi.
* Replay va jonli analyzer bir xil `detectors.advance()` ni chaqiradi (yagona qaror nuqtasi).
  `tests/test_adaptive_replay_live.py` bir xil namunalarni haqiqiy analyzer tsikli (DB) va replay'dan
  o'tkazib, alertlar (qoida, qator, boshlanish/yopilish vaqti) aynan bir xilligini tekshiradi
  (boshlang'ich va boshqa parametrlarda).
* Farqlar (ataylab): replay'da alert vaqti = uni chaqirgan namuna vaqti (jonli: tsikl vaqti, ≤ 15 s
  keyin); maintenance oynalari va `_resolve_stale_alerts` (jim agent) replay qilinmaydi.
* Himoya: faqat `tuning` rejasining tugagan yugurishi qabul qilinadi; replay oynasi boshqa har qanday
  eksperiment yugurishi (xususan `baseline` — test to'plami) bilan kesishsa, vosita rad etadi
  (`tests/test_experiments_tuning.py`).

**Replay'ning ma'lum chegaralari (reviewer topilmalari):** (1) FP/soat'da FP barcha node'lardan sanaladi,
toza vaqt esa har qanday node'dagi nosozlik oynasini ayiradi — bu FP/soat'ni biroz **yuqoriga** (konservativ)
siljitadi; ta'rif oldindan e'lon qilingan, shuning uchun o'zgartirilmadi. (2) Replay har qatorni soak
boshidan toza holat bilan boshlaydi; jonli detektor saqlangan holat va backfill bilan kirgan
(tuning yugurishida mem_drift boshlanishi 27–46 s farq qildi). Replay namunalarni uzluksiz deb hisoblaydi
(backfill yo'q). (3) Soak'da qo'lda nosozlik kiritilmagan degan taxmin operator zimmasida (vosita faqat
`experiment_runs` bilan kesishishni tekshiradi). (4) `live == replay` testi yangi namuna yo'lini
qamraydi; backfill/maintenance'da jonli yo'l alohida tekshiriladi (`test_live_ignores_backfill_and_maintenance_servers`).

### 2b-faza: arm taqqoslash vositasi
`python -m app.experiments compare --a <A run> --b <B run> --soak <soak run> [--lead-hours H] [--out DIR]` —
juft McNemar (exact), aniq Poisson FP/soat CI, bootstrap median MTTD CI, A va B yozilgan metrikalari
ustida **replay** va har aniqlovchini o'chirish (ablation). Natijalar: `experiments/results/stage8-2b/`.
Replay jonli o'lchov emas (sovuq start; `--lead-hours` bilan sinab ko'riladi).
