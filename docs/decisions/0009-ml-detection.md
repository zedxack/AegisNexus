# ADR 0009 — ML aniqlash: Isolation Forest + disk-to'lish prognozi (Stage 9)

Holat: qabul qilingan (Stage 9, 1-faza: yadro + offline sanity). Bog'liq: ADR 0004, 0006, 0007, 0008.
2-faza (tuning, muzlatish, jonli holdout, 3 qo'l) — foydalanuvchi ko'rigidan keyin.

## 1. Faraz
**H1.** Static + adaptive'ga ML qo'shilsa, ikki sinf nosozlik topiladi: (a) **ko'p o'zgaruvchili**
(bir nechta signal birga biroz og'adi, har biri o'z chegarasidan/3σ dan past) va (b) **yangi shakllar**
(disk I/O, tarmoq chiqishi, xotira arra-tishi), ular uchun qoida yozilmagan. Prognoz (c) disk
to'lishini *oldindan* — qolgan vaqt bilan — aytadi.
**H0.** `static+adaptive+ML` ning holdout recall'i `static+adaptive` nikidan farq qilmaydi, yoki FP/soat
byudjetdan (0.5/soat) oshadi. Tekshiruv — 8-bo'lim; test to'plami `experiments/plans/holdout.yml`
(ML kodidan **oldin** commit qilingan, birinchi commit `ea5c972`).

## 2. Model
Har node uchun alohida `IsolationForest` (200 daraxt, `max_samples=256`, `contamination="auto"`,
seed qayd etilgan). Sabab: nodelar (web/db/file) baza darajasi bilan keskin farq qiladi; bitta global
model "web uchun normal"ni "db uchun anomal" deb ko'radi. IF tanlandi: nazoratsiz, ~1000 qatorda
ishlaydi, GPU kerak emas, skorlash millisekund.

## 3. Feature'lar (`FEATURE_SPEC v1`)
6 signal: `cpu.percent`, `mem.percent`, `disk.read_bps`, `disk.write_bps`, `net.rx_bps`, `net.tx_bps`
(bps — `log1p`, NIC'lar yig'iladi). Oxirgi 120 s (≥6 qator, teshiksiz; teshik > 40 s oynani yaroqsiz
qiladi) uchun **mean, std, slope (birlik/min)** → 18 feature. Bir xil kod o'qitish, jonli skorlash va
replay uchun (`features.py`) — training/serving skew yo'q. Feature ro'yxati va oyna manifestga yoziladi;
mos kelmasa model rad etiladi.

## 4. O'qitish — faqat toza ma'lumot
Toza = `soak` (+ ixtiyoriy `tuning`) run'ining **negativ** (`kind: none`) oynalari. Vosita rad etadi:
boshqa reja run'i; `baseline`/`holdout` bilan vaqt kesishishi (test to'plami modelga ko'rinmaydi);
istalgan run'ning nosozligidan ±300 s ichidagi qism (chet qirqiladi; oyna ichida nosozlik bo'lsa —
rad). Audit: manba oynalar manifestda. **Contamination:** toza ma'lumotda sklearn `contamination`
anomaliya ulushini aniqlamaydi, shuning uchun `auto`; ogohlantirish **chegarasi** xronologik oxirgi
20 % (purge 120 s) validatsiya skorlarining `q=0.995` kvantili (node bo'yicha). Provisional: 2-fazada
FP byudjeti (0.5/soat) bo'yicha tuning rejasida tanlanadi.

## 5. Versiyalash va qayta o'qitish
`ML_MODEL_DIR/<YYYYMMDDThhmmssZ-hash8>/{manifest.json,<node>.joblib}`, `CURRENT` ko'rsatkichi;
`activate VERSION` = rollback. Manifest: parametrlar, manba oynalar, node bo'yicha chegara/kvantillar,
sklearn/numpy versiyasi, har fayl sha256. **joblib = pickle**: yuklashdan oldin sha256 tekshiriladi,
versiya mos kelmasa rad. Model buzilsa faqat `ml_anomaly` o'chadi (static qoidalar ishlayveradi).
Qayta o'qitish siyosati: (i) infratuzilma o'zgarsa (yangi servis/rol), (ii) sklearn yangilansa,
(iii) ≥7 kun (testbed) / ≥30 kun (prod), (iv) toza davrda anomaliya ulushi o'qitishdagidan keskin oshsa.
Avtomatik drift-monitoring bu bosqichda **yo'q** (faqat siyosat; `ml status` yoshni ko'rsatadi).
Runtime'da model o'zgarmaydi ⇒ adaptive'dagi kabi baza "zaharlanishi" yo'q, lekin drift qo'lda
qayta o'qitishni talab qiladi.

## 6. Ogohlantirish va tushuntirish
Jonli: stateless — har sikl oxirgi oynalar skorini qayta hisoblab `window.trailing_run` (static
qoidalar bilan bir xil: `for_seconds=60`, hysteresis, dedup, incident). Alert: `detector='ml'`,
`rule_key=ml_anomaly`, node darajasida (`metric=ml.anomaly_score`, label bo'sh). **Tushuntirish:**
counterfactual — har feature'ni o'qitish medianasiga almashtirib skor qancha tushishini o'lchaymiz,
eng katta 3 tasi xabarda ("cpu.percent:mean 62 (norm. 18)"). Replay (`RunTracker`) va jonli
(`trailing_run`) bir xil qarorni berishi testlangan (8 tasodifiy seriya + DB'da jonli==replay).

## 7. Prognoz (`disk_forecast`, `detector='forecast'`)
`disk.used_percent` ning oxirgi 600 s ida **Theil-Sen** (juft qiyaliklar medianasi; outlier va bir martalik
"zina"ga chidamli). Alert: ≥20 nuqta, qiyalik ≥1 %/soat, daraja ≥20 %, qiyaliklarning ≥90 % i musbat
(monotonlik), prognoz `limit` (testbed: 95 %, prod: 100 %) gacha ≤ `horizon` (3600 s), 60 s davom etsa.
Xabarda: qolgan vaqt (daq.), hozirgi daraja, %/soat.
**Metrikalar.** *Ogohlantirish lead-vaqti* = `t_limit − t_alert`. *ETA xatosi* = `(t + ETA) − t_limit`
(ishorali), alert paytida va ramp'ning 25/50/75 % ida. `t_limit` — disk ≥ limit−0,5 bo'lgan birinchi
namuna; ramp limitga yetmasa — injektor chizig'ining ekstrapolyatsiyasi (jadvalda "ekstrapolyatsiya"
deb belgilanadi).

## 8. Baholash protokoli
1. Tuning to'plami = `tuning.yml` + soak; **hech qachon** `baseline.yml`/`holdout.yml`. Replay vositasi
   (`python -m app.experiments ml-replay`) faqat tuning/soak run'ni qabul qiladi va oyna boshqa
   run'lar bilan kesishsa to'xtaydi.
2. 2-faza: parametrlar muzlatiladi → `holdout.yml`, `REPEAT=5`, 3 qo'l (A static, B +adaptive, C +ML).
3. **Moslashtirish qoidasi (o'zgarmagan, asosiy):** Stage 7 `match()` — alert faqat **shu node**da,
   `[injected_at, cleared_at+60 s]` ichida boshlansa TP; qolgani FP. Bu 1-fazada o'lchangan 4 FP'ni
   aniqlaydi (9-bo'lim); qoida ko'rishdan keyin **o'zgartirilmadi**.
4. **Qoida 1b (holdout'ga nisbatan oldindan e'lon qilingan; tuning FP'lari ko'rilgandan keyin yozilgan; faqat 2-faza, ikkilamchi hisobot):** oynali aniqlovchi nosozlik tugagach ham
   `window_seconds` (120 s) davomida uni "ko'radi". 1b: FP *collateral* hisoblanadi, agar (i) boshqa node'dagi
   nosozlik oynasi (+60 s) ichida boshlansa (cross-node) yoki (ii) istalgan nosozlik tugashidan
   `tolerance + window_seconds` (=180 s) ichida boshlansa (aftermath). Natijalar **ikkala** qoida bo'yicha
   beriladi: asosiy raqam — o'zgarmagan qoida; 1b — qo'shimcha ustun. Kodi: `matching.diagnose_false_positives`
   (`match()` tegilmagan), testi `tests/ml/test_model_detect.py`.
5. Statistika Stage 7/8 dagidek (Wilson, bootstrap, McNemar exact; n kichik bo'lsa ochiq aytiladi).

## 9. 1-faza offline sanity (parametrlar default, hech narsa sozlanmagan)
Model faqat soak (4.67 soat, 4 oyna) bilan o'qitilgan (`20261202T072736Z-88da9628`), tuning run
`01a23039` ga **ko'rinmagan** holda replay qilindi (`experiments/results/ml-sanity/`):
* Nozik nosozliklar **11/12** (cpu-sustained 3/3, disk-trend 3/3 — hammasini `ml_anomaly` topdi, prognoz emas, mem-leak 2/3,
  service-flap 3/3). MTTD mediana 67–83 s. Tuning run nomuvofiqligi: ML bu run'da *tuning* ma'lumotini ko'rmagan.
* **FP: 4 (asosiy qoida), 0.90 toza soatda = 4.47/soat — 0.5/soat byudjetidan ~9 baravar yuqori.**
  Per-alert tashxis: 06:25:16 web-01 (65 s keyin `web_cpu_sustained`@web-01 tugaganidan), 07:10:01 web-01
  (77 s), 07:58:16 web-01 (75 s), 08:19:46 file-01 (72 s `file_disk_trend`@file-01 dan keyin). Hammasi
  **o'sha node**dagi nosozlik tugagach 65–77 s, ya'ni 60 s tolerantlikdan **5–17 s** tashqarida va 120 s
  feature oynasi ichida: nosozlik tugashi (slope/std feature'lari) tiklanish o'tishini anomaliya deb ko'rmoqda.
  Cross-node holat kuzatilmadi (avvalgi taxminim noto'g'ri edi). 1b qoidasi bo'yicha 4 → 0, lekin bu
  **asosiy natija emas**; 2-fazada ikkala son beriladi. Bu — haqiqiy kamchilik: tiklanish o'tishi uchun
  yoki tolerantlik, yoki aniqlovchining o'zi (masalan oyna qisqartirish) hal qilishi kerak — tuning'da.
* Soak: 0 alert / 4.67 soat (in-sample). Validatsiya qismi (0.90 soat/node, 0 alert) chegarani kalibrlagan ma'lumot —
  dalil emas; haqiqiy out-of-sample son faqat tuning run (4 FP).
* **Prognoz 420 s ramp'ni o'tkazib yubordi (0/3 alert).** Tashxis (yangi sozlash emas): 600 s oyna ramp'dan
  oldingi tekis tarixni ham o'z ichiga oladi; juftlarning musbat ulushi 0.54 (187 s) → 0.90 (397 s) —
  90 % monotonlik shartidan faqat ramp deyarli tugagach o'tadi, Theil-Sen qiyaligi ham kam baholanadi
  (48→462 %/soat, haqiqiy 514). ETA xatosi 75 % da 10–32 s (eng yaxshi holat), lekin alert yo'q.
  `holdout` ramp'lari 1500–2400 s ⇒ oyna ramp bilan to'ladi, ammo bu **isbotlanmagan**; 2-fazada
  oyna/gate tuning'da (faqat tuning ma'lumotida) ko'riladi.
* **Cheklov — feature suyulishi:** 18 o'lchamli fazoda faqat 2 feature'ning (masalan CPU va RAM o'rtachasi)
  og'ishi IF skorini chegaradan oshirmasligi mumkin (sintetik test: 0.43–0.62 < chegara 0.53–0.73).
  Haqiqiy tuning nosozliklari ko'p feature'ni (std, slope) o'zgartirgani uchun topildi. Multivariate
  gipotezasi (a) holdout'da haqiqiy sinovdan o'tadi.

## 10. Xavfsizlik
`ml`, `forecast` — `STATISTICAL_DETECTORS`: faqat `diagnostics.collect` (L1) playbook'lari ishga tushadi
(test: statistik-xavfsiz playbook faqat `collect_diagnostics`). `ML_ENABLED=false` (default) — analyzer
numpy/sklearn'ni import ham qilmaydi (test). ml.yml noto'g'ri bo'lsa analyzer ishga tushmaydi (exit 2);
model noto'g'ri bo'lsa faqat `ml_anomaly` o'chadi.

## 11. Narx (i5-6200U, 14 GB)
O'qitish: 3 node × ~1000 qator ≈ **4 s**, model ~1,9 MB/versiya. Replay (2.5 + 4.7 soat ma'lumot,
6 signal × 3 node): ~10 s. Jonli sikl: node boshiga ~10 oyna × 18 feature — millisekundlar.
Qaramlik: scikit-learn+numpy+scipy (~165 qator uv.lock).

## 12. Rad etilgan variantlar
Global model (rol farqi); LSTM/autoencoder (ma'lumot ~1000 qator, GPU yo'q, tushuntirish qiyin);
`contamination` bilan chegara (toza ma'lumotda ma'nosiz); LinearRegression prognozi (outlier'ga sezgir);
SHAP (qaramlik og'ir, counterfactual almashtirish yetarli va tez).

## Reviewer (1-faza) tuzatishlari
Resolve qilinmay qolgan `ml_anomaly` alertlari (model/detektor o`chganda, node modeldan tushganda) endi `no_model` sababi bilan yopiladi; manifestdagi fayl nomi tekshiriladi; `faultcode` CLI diapazonni tekshiradi. Qoldirildi: o`qitishda oyna boshidagi qisqa oynalar (kichik skew), sha256 autentifikatsiya emas (model katalogi `:ro`).

## 13. 2a-faza: tuning protokoli (OLDINDAN e'lon qilingan — hech qanday tuning natijasi ko'rilmasdan yozilgan)
Bu bo'lim tuning ma'lumoti paydo bo'lishidan oldin commit qilinadi. Keyin o'zgartirilmaydi.

**Ma'lumot.** (a) O'qitish: Stage 8 soak (`01a233f8`) + yangi 6 soatlik toza soak (`experiments/plans/soak-ml.yml`:
normal/busy segmentlar, nosozliksiz) — faqat shular. (b) Tuning to'plami: `experiments/plans/tuning-ml.yml`, `REPEAT=3`,
`detection` rejimi: Stage 8 nozik turlari (cpu-sustained, mem-leak, service-flap) yangi intensivlikda + disk-trend
**720 s va 1080 s** (holdout 1500/2400 s emas) + benign profil o'zgarishlari (`busy`, `idle`) + normal/burst negativlar.
**Holdout turlari (cpu-mem, disk-io, net-burst, mem-sawtooth) kiritilmagan.** Model tuning run'ni ko'rmaydi ⇒
barcha replay out-of-sample. `baseline.yml` va `holdout.yml` ma'lumoti hech qayerda ishlatilmaydi (vositalar rad etadi).

**Panjara (anomaliya, 27 nuqta).** skor chegarasi kvantili `q ∈ {0.99, 0.995, 0.999}` (node bo'yicha validatsiya
skorlaridan, manifestdagi `score_quantiles`); `for_seconds ∈ {30, 60, 120}`; **post-incident sokinlik oynasi**
`quiet_after_seconds ∈ {0, 120, 180}`: shu node'da *ML bo'lmagan* (static/adaptive/forecast) alert hozir firing
bo'lsa yoki `resolved_at` dan beri `quiet_after_seconds` o'tmagan bo'lsa, yangi `ml_anomaly` ochilmaydi (breach davom
etsa, sokinlik tugagach ochiladi). Default (nuqta tuplei): `(0.995, 60, 0)`.
**Panjara (prognoz, 9 nuqta).** `window_seconds ∈ {600, 900, 1200}`, `min_positive_fraction ∈ {0.7, 0.8, 0.9}`;
qolgani qat'iy (`min_points=20`, `horizon=3600`, `limit=95`). Default: `(600, 0.9)`.

**Maqsad (anomaliya).** Nozik nosozliklar bo'yicha recall'ni maksimallashtirish (`ml_anomaly` alertlari, Stage 7
`match()`, 3 repetitsiya birlashtirilgan), shart: **FP/soat ≤ 0.5** (xom `match()` soni / tuning-ml'ning toza soatlari).
Hech biri shartni bajarmasa — FP/soat eng kichigi (fallback, hisobotda aytiladi). Teng bo'lsa: kamroq FP →
defaultdan kamroq farq qiladigan parametr → leksikografik eng kichik tuple ("soddaroq").
**Maqsad (prognoz).** Shart: **soxta prognoz yo'q** — `disk_forecast` alerti hech bir disk-trend injeksiyasining
oynasiga (shu node, `[injected_at, cleared_at+60 s]`) to'g'ri kelmasa, u soxta. Shartni bajarganlar orasida:
topilgan disk-trend injeksiyalari soni ↑, so'ng **lead-vaqt mediana** ↑ (`t(disk ≥ 94.5 %) − t_alert`), so'ng soddaroq.
**Hisobot.** Xom FP **va** 1b qoidasi bo'yicha son (ikkilamchi, §8); panjaraning hammasi (CSV/MD) — yomon
natijalar ham. Tanlangan qiymatlar `deploy/rules/ml.yml` ga yoziladi va **"chore: freeze ML params"**
commit'i bilan muzlatiladi; shundan keyin `holdout.yml` gacha o'zgartirilmaydi.

## 14. 2b-faza: BITTA dizayn iteratsiyasi (OLDINDAN e'lon qilingan — v2 natijasi hisoblanmasdan yozilgan)
Bu bo'lim v2 kodi va v2 natijasidan oldin commit qilinadi. Keyin o'zgartirilmaydi.

**Boshlang'ich holat (v1, §13 bo'yicha).** Tuning run `01a237bd` (27 injeksiya, 2.26 toza soat): anomaliya 3/27 nuqta
byudjetga (FP ≤ 0.5/soat) sig'adi; tanlangan `(q=0.999, for=120 s, quiet=0)` — recall **1/15**, 0 FP. Eng yuqori
recall (5/15) faqat `for_seconds=30` da, FP 4.9–7.1/soat. Prognoz yaxshi (6/6, 9/9 nuqta feasible, soxta 0).

**FP diagnozi (v2 dan oldin, faqat tuning to'plamida: `experiments/results/tuning-ml-01a237bd/fp-diagnosis.md`).**
`(0.999, 30, 0)` — 11 FP: **11/11 benign yuk o'zgarishi** (6 profil siljishi `neg_shift_*` ichida yoki uning orqaga
qaytishida, 5 «yuk qayta tiklanishi»: scenariylar orasida node bo'sh turgach loadgen yana ko'tariladi; xom
ma'lumotda tekshirildi: cpu 1 % → 51 %, tx 0.4 → 1200 kB/s). Post-fault 0. `(0.995, 60, 0)` — 12 FP: 9 yuk
o'zgarishi, 3 post-fault (web-01, mem.percent). Deyarli har bir FP'ning asosiy omillari `net.tx_bps`/`net.rx_bps`
(mean z = −15…−27: **idle** darajasi o'qitishda hech ko'rilmagan — soak faqat normal/busy; std/slope z = +10…+25:
oyna ichida pog'ona). **Dominant sabab: xom daraja (level) feature'lari — profil o'zgarganda tarmoq o'tkazuvchanligi
darajasi o'qitish taqsimotidan tashqariga chiqadi.**

**Iteratsiya (v2 = `FEATURE_SPEC v2`): baza chizig'idan farq sifatida «mean» feature'lari.** Faqat bitta o'zgarish:
har signal uchun `mean` o'rniga `mean(oyna) − B`, bu yerda `B` — oyna boshigacha bo'lgan (oynaning o'zi kirmaydi)
qatorlar bo'yicha **EWMA** (vaqt-vaznli: `alpha = 1−(1−0.01)^(dt/15 s)`, ya'ni Stage 8 adaptiv detektori bilan bir xil
`alpha=0.01`/15 s; birinchi qator bilan boshlanadi). `std` va `slope` o'zgarmaydi (18 feature, nomlari `…:dmean`).
Baza tarixi: ≥ 900 s (undan kam bo'lsa oyna yaroqsiz = dalil yo'q); jonli rejimda 7200 s tarix o'qiladi. Model,
`n_estimators`, `max_samples`, seed, `val_fraction`, `threshold_quantile=0.995` — o'zgarmaydi. **Yangi parametr tuning
qilinmaydi** (alpha=0.01 oldindan qat'iy). O'qitish ma'lumoti aynan v1 bilan bir xil (Stage 8 soak + ML soak, xuddi shu
build-oynasi chiqarilgan); feature spec model manifestida saqlanadi, v1 modellar o'zgarishsiz ishlayveradi.
**Halol kutilma:** residual faqat daraja (mean) ni tuzatadi; oyna ichidagi pog'ona (std/slope) qoladi — shuning uchun
FP qisman kamayishi mumkin, to'liq yo'qolishi shart emas. Bu iteratsiya natijadan qat'i nazar *yagona*.

**Baholash.** Xuddi shu tuning run `01a237bd`, xuddi shu 27 nuqtali panjara, xuddi shu tanlash qoidasi (§13). Prognoz
panjarasi feature'larga bog'liq emas: qayta hisoblanmaydi, v1 natijasi qoladi. `holdout.yml` va baseline ma'lumoti ishlatilmaydi.
**G'olib qoidasi (oldindan):** v2 faqat shunda g'olib, agar uning tanlangan nuqtasi FP ≤ 0.5/soat shartida v1 tanlaganidan
**qat'iy ko'p** subtle injeksiyani topsa (v1: 1/15). Teng yoki kam bo'lsa — **v1 (asl) muzlatiladi** (kamroq harakatlanuvchi qism).
**«Foydali recall» ostonasi (oldindan):** FP ≤ 0.5/soat da subtle recall ≥ 8/15 (≥ 50 %). G'olibda ham shu ostona
bajarilmasa, hisobotda va tezisda «anomaliya detektori hozircha foydali emas» deb yoziladi; parametrlar baribir
muzlatiladi (ML default `ML_ENABLED=false` qoladi). Ikkala panjara (v1 va v2), yomon natijalar bilan, tezis 09 ga yoziladi.
