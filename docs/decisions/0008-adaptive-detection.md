# ADR 0008 — Adaptiv aniqlash (Stage 8)

Holat: qabul qilingan (Stage 8, 1-faza: yadro). Bog'liq: ADR 0004 (aniqlash), ADR 0006 (responder),
ADR 0007 (baholash).

## 1. Muammo va faraz

Stage 7 baseline'i statik chegaralar nozik nosozliklarni o'tkazib yuborishini ko'rsatdi (smoke:
CPU ≈ 65 % — `cpu_high` (> 90 %) ishlamadi; 20 s lik tez-tez o'chib-yonish `service_down` (30 s) ni
chetlab o'tadi; sekin xotira oqishi 90 % ga yetguncha jim).

**Faraz H1.** Har bir (server, metrika, label) qatori uchun o'z-o'zidan o'rganiladigan baza (baseline)
darajali siljish (level shift), sekin og'ish (drift) va flapping'ni statik qoidalardan yuqori
recall bilan, **qabul qilsa bo'ladigan** false-positive (FP/soat) darajasida aniqlaydi.
**Nol-faraz H0.** `static + adaptive` ning recall'i `static` nikidan farq qilmaydi yoki FP/soat
qabul qilib bo'lmas darajada oshadi. Tekshirish protokoli — 7-bo'lim.

## 2. Usullar va nima uchun

| Aniqlovchi | Nimani tutadi | Usul | Nega aynan shu |
|---|---|---|---|
| `cpu_anomaly`, `mem_anomaly`, `disk_anomaly` | darajali siljish | EWMA o'rtacha/dispersiya, `x > μ + k·σ` | O(1) xotira, bir o'tishda, parametrlari kam, sharhlanadi ("kutilgan 22 %, hozir 65 %") |
| (ewma ichida) mavsumiylik | kunduz/kecha tebranishi | siklning fazasi bo'yicha bucket'lar | tebranish sababli global σ juda katta bo'lib, sezgirlikni yo'qotadi |
| `mem_drift` | sekin oqish | bir tomonlama CUSUM, standartlashgan qoldiq | EWMA sekin rampani "o'zlashtirib" yuboradi (testda ko'rsatilgan) |
| `service_flapping` | tez-tez up↔down | oynadagi o'tishlar soni | `service_down` faqat uzluksiz 30 s o'chishni ko'radi |

### 2.1 EWMA
`d = x − μ`, `μ' = μ + αd`, `σ²' = (1−α)(σ² + α d²)` (West/Finch). Dastlabki namunalarda
`α_eff = max(α, 1/(n+1))` — birinchi qiymat bazani egallab olmasligi uchun. Anomaliya:
`x > μ + k·max(σ, min_sigma)` **va** `x ≥ min_value` **va** `x − μ ≥ min_delta`, hamda
`for_seconds` davomida uzluksiz (static qoidalardagi `trailing_run` mantig'i, `RunTracker`; test
ikkalasining bir xil natija berishini tasodifiy qatorlarda tekshiradi).
* `min_sigma` — bo'sh (idle) qatorda σ ≈ 0 bo'lib, 0.5 % tebranish "4σ hodisa" bo'lib qolmasligi uchun.
* `min_value`, `min_delta` — mutlaq pol: CPU 1 % → 8 % sakrashi statistik jihatdan g'alati, lekin
  operator uchun ahamiyatsiz. Bular **tuning** parametrlari emas, domen cheklovlari.
* Faqat **yuqoriga** yo'nalish (CPU/RAM/disk to'lishi). Pastga siljish bu bosqichda aniqlanmaydi.

### 2.2 Mavsumiylik
Faza = `(epoch mod period) / period`, `buckets` ta bo'lakka bo'linadi. Har bucket o'z o'rtachasini
(`alpha_bucket`), qoldiq `x − bucket_mean` esa umumiy σ ni beradi (bucket'da namuna kam bo'lgani uchun
σ ni bucket'dan emas, qoldiqdan olamiz). Bucket kamida `min_bucket_samples` namunaga ega bo'lmaguncha
**global** baza ishlatiladi (fallback). Davr: real muhitda 24 soat; testbed'da loadgen "kuni" —
`testbed/loadgen/loadgen.py` dagi `period_s = 900` (testlar `adaptive.yml` bilan mosligini tekshiradi).
**Loadgen fazasi (2-faza, hal qilindi):** loadgen sinusi endi `epoch mod period` bo'yicha hisoblanadi
(`cycle_angle`), ya'ni analyzer bucket'lari bilan bir xil faza; loadgen qayta ishga tushsa ham bucket'lar
mos qoladi (`tests/adaptive/test_loadgen_phase.py`). Eslatma: o'zgarishdan oldingi (monotonic faza)
namunalar mavsumiy bucket'lar uchun yaroqsiz — tuning/baholash faqat o'zgarishdan keyingi ma'lumot bilan.

### 2.3 CUSUM (drift)
`z = (x − μ_slow)/max(σ_slow, min_sigma)`, `S = clip(S + z − allowance, 0, cap·h)`, anomaliya `S > h`.
`μ_slow` alohida **sekin** α bilan (≈ 2 soat) yangilanadi, shuning uchun 10 daqiqalik rampa o'zlashtirilmaydi.
`S` yuqoridan `cap·h` bilan cheklanadi — aks holda uzoq oqishdan keyin tiklanish soatlarga cho'zilardi.
**O'lchangan:** sintetik N(50,1), 3000 namuna (12.5 soat) × 200 seed: `h=8` da 22/200 (11 %) yugurishda
kamida bitta yolg'on breach, `h=10` da 1/200, `h=12` da 0/200. Shu sababli boshlang'ich `h=12`
(yakuniy qiymat tuning'da tanlanadi; sintetik shovqin real shovqin emas).

### 2.4 Flapping
`service.up` ning `window_seconds` ichidagi up↔down o'tishlari soni ≥ `min_transitions` (4 = ikki to'liq
sikl, 300 s). Ma'lumotdagi tuynuk (> `sample_gap_seconds`) orqali o'tish hisoblanmaydi. Bitta
uzilish = 2 o'tish — flapping emas. 15 s namuna oralig'i 20 s sikllarni to'liq ko'rmaydi, lekin
oynada ≥ 4 o'tish yig'iladi (test shuni tasdiqlaydi).

## 3. Warm-up
Aniqlovchi `warmup_samples` (boshlang'ich: 240 = 1 soat) dan oldin **hech qachon** yonmaydi. Baza
saqlanadi (`detector_state`), shuning uchun analyzer qayta ishga tushganda warm-up qaytadan
boshlanmaydi. Holati yo'q qator uchun `adaptive_backfill_seconds` (2 soat) tarixi o'qiladi;
`detectors rebuild --hours H` — tarixdan to'liq qayta hisoblash.
**Cheklov:** warm-up paytida nosozlik bo'lsa, u bazaga kirib ketadi (hali nima normal ekanini
bilmaymiz). Warm-up oynasini yoki rebuild'ni nosozliksiz davrda ishlatish tavsiya etiladi.

**Rebuild cheklovi:** `detectors rebuild` tarixni qayta o'ynaganda maintenance holati va yonib turgan
alertlarni bilmaydi; faqat anomaliya aniqlash (warm-up'dan keyin) himoya qiladi. Tarixning birinchi
soatidagi nosozlik bazaga kiradi.
**Kech kelgan namunalar:** `ts ≤ last_ts` namunalar o'tkazib yuboriladi (statik qoidalar oynani qayta
o'qiydi, adaptiv esa oqim bo'yicha ishlaydi). Agent namunalarni tartibsiz yubormasa muammo emas.
**Izolyatsiya:** har bir adaptiv aniqlovchi savepoint ichida ishlaydi; uning xatosi statik
qoidalarni to'xtatmaydi.

## 4. Baza zaharlanishidan (poisoning) himoya
Anomal namuna yoki shu qatorda **yonib turgan alert** bor ekan, baza **yangilanmaydi** (muzlatiladi);
maintenance rejimidagi server ham o'rganilmaydi. Aks holda nosozlik "normal" bo'lib o'rganilib,
alert o'z-o'zidan o'chib ketardi (test: himoyasiz EWMA 60 namunada 80 % ni o'rganib, o'rtachasi > 70
bo'ladi; himoyali baza o'zgarmaydi). **Chegara:** muzlatish `max_freeze_seconds` (1 soat) bilan
cheklangan — doimiy daraja o'zgarishi (masalan, yangi doimiy yuklama) shu muddatdan keyin "yangi
normal" bo'ladi va alert yopiladi; aks holda alert abadiy qotib qolardi. Bu — ongli kelishuv.

## 5. Xavfsizlik: statistik alert → faqat o'qiydigan amal
Statistik aniqlovchi (`adaptive`, kelajakda `ml`, `forecast`) yolg'on ijobiy berishi mumkin. Shuning
uchun bunday alert **faqat** barcha qadamlari `diagnostics.collect` (L1, faqat o'qish) bo'lgan
playbook'larni ishga tushira oladi; kill / cleanup / restart — hech qachon. Qoida responder'da
`match_alerts` ichida kodda majburlanadi (`Playbook.statistically_safe`, `STATISTICAL_DETECTORS`), YAML
konfiguratsiyaga ishonilmaydi: bo'sh `rule_keys` ("istalgan qoida") bilan yozilgan halokatli
playbook ham adaptiv alertda ishlamaydi. Test shipped playbook'lar ustida tekshiradi.

## 6. Saqlash va konfiguratsiya
* `detector_state(server_id, metric, label, detector, bucket, state jsonb, n, updated_at)` —
  `bucket = −1` asosiy qator, `≥ 0` mavsumiy bucket. Davr/bucket soni o'zgarsa (imzo mos kelmasa)
  eski holat tashlab yuboriladi.
* `deploy/rules/adaptive.yml` — Pydantic bilan tekshiriladi (noto'g'ri fayl = analyzer ishga
  tushmaydi), har aniqlovchiga `enabled`. Kalitlar static kalitlar bilan to'qnashmaydi.
  `ADAPTIVE_ENABLED=false` — hammasi o'chiq (eksperiment A-qo'li).
* Alertlar `detector='adaptive'`; dedup/hysteresis/incident — static qoidalar bilan bir xil kod yo'li.

## 7. Baholash protokoli (2-faza)
1. **Tuning to'plami ≠ test to'plami.** `k, α, for_seconds, h` yangi `experiments/plans/tuning.yml`
   (shu nosozlik turlari, boshqa davomiylik/intensivlik/seed) bo'yicha tanlanadi.
   `experiments/plans/baseline.yml` — **test to'plami**, unda tuning qilinmaydi.
2. Yakuniy: `baseline.yml`, detection rejimi, `REPEAT=5`: (A) faqat static = Stage 7 natijasi,
   (B) static + adaptive. Parametrlar test to'plamini ko'rishdan **oldin** muzlatiladi.
3. Ablation: har aniqlovchi alohida o'chirilib (vaqt bo'lsa).
4. Hisobot: stsenariy bo'yicha recall, FP/soat, MTTD (bootstrap CI). Juft aniqlashlar (bir xil
   injeksiya A va B da) uchun McNemar / aniq (exact) test — n yetarli bo'lsa; yetmasa buni ochiq aytamiz.
5. Hisobotda ishlatilmagan/yomon natijalar ham ko'rsatiladi.

## 8. Rad etilgan variantlar
* Faqat 3σ (statik σ) — tebranish va drift'ni hisobga olmaydi.
* Holt-Winters/ARIMA — parametrlar ko'p, 1–2 soatlik tarixda ishonchsiz, tushuntirish qiyin.
* Adaptiv alertdan avtomatik tuzatish — 5-bo'lim.
