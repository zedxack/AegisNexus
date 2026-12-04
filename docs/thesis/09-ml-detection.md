# 09 — ML aniqlash: Isolation Forest va disk prognozi (Stage 9, 1-faza)

> Holat: 1-faza (yadro, offline sanity, §1–6) va **2a/2b-faza (tuning, FP diagnozi, bitta dizayn iteratsiyasi, muzlatish, §7)**
> bajarildi. Jonli holdout (3 arm) **bajarilmagan**. Raqamlar: `experiments/results/ml-sanity/` (1-faza),
> `experiments/results/tuning-ml-01a237bd{,-v2}/` (2-faza), ADR 0009 §13–14.
> **Xulosa: disk prognozi ishlaydi; anomaliya detektori hozircha foydali emas** (FP byudjetida recall 1/15).

## 1. Muammo va faraz
Static + adaptive (Stage 8) bitta signal bo'yicha ishlaydi. ML bo'lsa: (a) bir nechta signalning birga
biroz og'ishi, (b) qoida yozilmagan yangi shakllar (disk I/O, tarmoq, xotira "arra-tishi") topiladimi?
(c) disk to'lishini qolgan vaqt bilan oldindan aytib bera olamizmi? Nol-faraz: holdout'da recall farqi yo'q
yoki FP/soat > 0.5. Tekshiruv 2-fazada.

## 2. Test to'plamini oldindan muzlatish
`experiments/plans/holdout.yml` — birinchi commit (`ea5c972`), ML kodidan oldin: cpu+mem birga (har biri
statik chegaradan past), disk I/O (30 MB/s o'qish+yozish, disk to'lmaydi), tarmoq chiqishi (4 MB/s UDP),
xotira arra-tishi (5 sikl), ikki chiziqli disk to'lish tezligi (1500 s va 2400 s, 95 % gacha), negativ:
normal yuk va benign daraja siljishi (loadgen `busy`, 900 s). Tarmoq metrikasi agentda mavjud
(`net.rx_bps/tx_bps`), alternativa kerak bo'lmadi. Yangi nosozliklar injektor va `fault.sh` ga qo'shildi;
testlar to'g'ridan-to'g'ri bajaradi va ta'sirni o'lchaydi; testbed'da smoke: cpu-mem (CPU +20, RAM →30 %+),
net-burst (tx ≈4,3 MB/s), disk-io (smoke `target_mbps=20` bilan: ≈20 MB/s; rejadagi 30 MB/s **o'lchanmagan**), mem-sawtooth, tozalashdan keyin qoldiq jarayon yo'q.
Narx: bir repetitsiya ≈2,4–2,7 soat; `REPEAT=5` ≈12–13 soat.

## 3. Usul
Node uchun IsolationForest; 18 feature (6 signal × mean/std/slope, 120 s oyna); toza ma'lumotda o'qitish
(soak/tuning negativlari, test to'plamlari bilan kesishish texnik jihatdan taqiqlangan); chegara —
validatsiya skorlarining 99.5 % kvantili; counterfactual tushuntirish; prognoz — Theil-Sen. Barcha alertlar
faqat diagnostika playbook'ini ishga tushiradi. Batafsil: ADR 0009.

## 4. Natijalar (offline, default parametrlar)
Model faqat soak (4.67 soat) bilan o'qitilgan; tuning run `01a23039` modelga ko'rinmagan.

| O'lchov | Qiymat |
|---|---|
| Nozik nosozliklar (tuning run) | **11/12**: cpu-sustained 3/3, disk-trend 3/3, service-flap 3/3, mem-leak 2/3 (barchasini `ml_anomaly` topdi; disk-trend'ni **prognoz emas**, u 0/3) |
| MTTD mediana | 67–83 s |
| **FP (o'zgarmagan Stage 7 qoidasi)** | **4** / 0.90 toza soat = **4.47/soat** (byudjet 0.5/soat) |
| FP, pre-registered 1b qoidasi (ikkilamchi) | 0 (asosiy natija emas) |
| Soak | 0 alert / 4.67 soat (o'qitish ma'lumoti, in-sample). Validatsiya qismi (0 alert / 0.90 soat/node) chegarani kalibrlagan ma'lumot — **dalil emas**; haqiqiy out-of-sample son faqat tuning run (4 FP) |
| Prognoz, 420 s ramp | **0/3 alert** (ETA xatosi ramp 75 % da 10–32 s, lekin alert yo'q) |

FP tashxisi (per-alert): 4 alertning hammasi **o'sha node**dagi nosozlik tugagach 65–77 s da boshlangan —
60 s tolerantlikdan 5–17 s tashqarida, 120 s feature oynasi ichida. Ya'ni model nosozlikdan *tiklanish
o'tishini* anomaliya deb ko'rmoqda. Moslashtirish qoidasi natijani ko'rgach **o'zgartirilmadi**; yangi qoida
1b ADR 0009 da holdout'ga nisbatan oldindan e'lon qilindi (tuning FP'lari ko'rilgandan **keyin** yozilgan) va 2-fazada ikkala son beriladi.
Prognoz tashxisi: 600 s oyna ramp'dan oldingi tekis tarixni o'z ichiga oladi; musbat juftlar ulushi 0.54→0.90
(90 % shartidan faqat ramp deyarli tugagach o'tadi), qiyalik kam baholanadi (48→462 %/soat, haqiqiy 514).

## 5. Cheklovlar va tahdidlar
* Sanity — bitta tuning run (12 nozik nosozlik, har tur 3 ta) va 4.67 soatlik soak: kichik n, ishonch
  oraliqlari keng; bu "ishlaydi" degan da'vo emas.
* 4.47/soat FP — byudjetdan ~9× yuqori; hozircha ML alertlari ishlab chiqarishga yaroqsiz, 2-faza tuning shart.
* Feature suyulishi: 18 o'lchamda 2 feature'ning og'ishi IF skorini chegaradan oshirmasligi mumkin
  (sintetik testda 0.43–0.62 < 0.53–0.73). Multivariate faraz holdout'da tekshiriladi.
* Soak ma'lumoti baseline run'idan 5 s keyin boshlangan; birinchi 5 daq. (nosozlik +300 s) qirqilgan.
* Model drifti: avtomatik monitoring yo'q, qo'lda qayta o'qitish.
* Prognoz oynasi/gate qisqa (420 s) ramp'ga mos emas; holdout 1500–2400 s ramp'lari boshqacha holat.

## 6. Qayta ishlab chiqarish
`cd backend && uv run python -m app.analyzer.ml train --run 01a233f8-3f75-7331-a9d9-36b349becc19`,
so'ng `uv run python -m app.experiments ml-replay --tuning-run 01a23039-7882-7263-b510-fee573ab7f6f
--soak-run 01a233f8-3f75-7331-a9d9-36b349becc19`. Model manifesti: `experiments/results/ml-sanity/model-manifest.json`.

## 7. 2-faza: tuning, FP diagnozi, bitta iteratsiya, muzlatish
Barcha son va jadvallar real; yomon natijalar ham kiritilgan. Protokol oldindan e'lon qilingan (ADR 0009 §13, §14).

### 7.1 Ma'lumot
* O'qitish: Stage 8 soak `01a233f8` (4.67 soat) + yangi ML soak `01a235f7`. **Soak uzildi:** noutbuk 12 segmentdan 5 tasi
  tugagach (08:56:07 → 11:26:13 UTC, 2.50 soat) qotdi/o'chdi; run DB'da `interrupted`, faqat tugagan 1–5-segmentlar
  ishlatildi, soak qayta ishga tushirilmadi. Image build oynasi (09:15:07–09:18:16 UTC) o'qitishdan chiqarilgan.
* Tuning run `01a237bd` (`tuning-ml.yml`, REPEAT=3, detection): 27 injeksiya, 2.26 toza soat. Model uni ko'rmagan.

### 7.2 Disk prognozi (muvaffaqiyat)
9/9 nuqta shartni bajardi (soxta prognoz 0); tanlangan `(window=600 s, gate=0.7)`: **6/6** disk-trend (720 s va 1080 s ramp'lar)
topildi, lead-vaqt mediana **554 s** (default `(600, 0.9)` ham 6/6, 427 s). Panjara: `grid-forecast.csv`.

### 7.3 Anomaliya, v1 (xom daraja feature'lari) — yomon natija
27 nuqtadan **3 tasi** FP ≤ 0.5/soat byudjetiga sig'di; tanlangan `(q=0.999, for=120 s, quiet=0)`: recall **1/15**, 0 FP.
Eng yuqori recall — 5/15 (cpu-sustained 3/3, disk-trend 2/6, mem-leak 0/3, service-flap 0/3) faqat `for=30 s` da, FP **4.9–7.1/soat**
(byudjetdan 10–14× yuqori). mem-leak va service-flap hech bir nuqtada topilmadi.

### 7.4 FP diagnozi (`ml-fpdiag`; `fp-diagnosis.md`)
| Konfiguratsiya | FP | benign profil siljishi | yuk qayta tiklanishi (scenariylar orasida idle→yuk) | post-fault | boshqa |
|---|---|---|---|---|---|
| v1 tanlangan (0.999, 120, 0) | 0 | – | – | – | – |
| v1 eng yuqori recall (0.999, 30, 0) | 11 | 6 | 5 | 0 | 0 |
| v1 default (0.995, 60, 0) | 12 | 6 | 3 | 3 | 0 |
| v1 (0.99, 30, 0) | 16 | 7 | 8 | 1 | 0 |
Yuk qayta tiklanishi: runner scenariylar orasida node'ni bo'sh qoldiradi (izolyatsiya/incident yopilishini kutadi), keyin loadgen
yana ko'tariladi (xom ma'lumotda tekshirilgan bitta holat: cpu 1 % → 51 %; qolganlari bir xil ~+738 s ofset va bir xil feature'lar
asosida **xulosa**, alohida o'lchanmagan). **Deyarli barcha FP — benign yuk o'zgarishi** va asosiy omillari `net.tx_bps`/`net.rx_bps`:
mean z = −15…−27 (idle darajasi o'qitishda yo'q: soak faqat normal/busy), std/slope z = +10…+25 (oyna ichidagi pog'ona).
Post-fault FP — web-01 `web_cpu_sustained` dan ~75 s keyin (`mem.percent`).

### 7.5 Bitta dizayn iteratsiyasi (v2) — oldindan e'lon qilingan (ADR 0009 §14), natijasi: yordam bermadi
v2: `mean` feature'lari `mean(oyna) − EWMA baza` (alpha 0.01/15 s, ≥ 900 s tarix), std/slope o'zgarmagan; model v1 bilan bir xil
ma'lumotda (`20261203T002205Z-f4485237`). Xuddi shu run, xuddi shu 27 nuqta, xuddi shu qoida.
| | v1 | v2 |
|---|---|---|
| byudjetga (≤ 0.5 FP/soat) sig'gan nuqtalar | 3/27 | **0/27** (fallback: eng kichik FP/soat) |
| tanlangan nuqta | (0.999, 120, 0): recall 1/15, FP 0 | (0.995, 120, 0): recall 3/15, **FP 5 = 2.21/soat** |
| eng yuqori recall | 5/15 (FP 4.9–7.1/soat) | 5/15 (FP 7.9/soat, (0.99, 30, 0)) |
v2 FP'lari: tanlangan nuqtada 5 FP = 3 profil siljishi + 2 yuk qayta tiklanishi; yetakchi omillar endi `net.tx_bps:std/slope`
(oynadagi pog'ona), `dmean` kamroq — oldindan aytilgan: residual faqat darajani tuzatadi, pog'onani emas.
**Oldindan e'lon qilingan qoida bo'yicha v2 g'olib emas** (byudjetga sig'adigan nuqtasi yo'q) ⇒ **v1 muzlatildi**.

### 7.6 Muzlatilgan parametrlar va xulosa
`deploy/rules/ml.yml`: anomaliya `(q=0.999, for_seconds=120, quiet=0)`, prognoz `(window=600, gate=0.7)`; faol model — v1
`20261202T171137Z-b60ec452`. **«Foydali recall» ostonasi (oldindan: ≥ 8/15 FP ≤ 0.5/soatda) bajarilmadi — na v1 (1/15), na v2.**
Demak anomaliya detektori hozirgi shaklda foydali emas (ML default `ML_ENABLED=false`); disk prognozi foydali. Eng yuqori recall
nuqtalarida ham mem-leak/service-flap 0/3. Ehtimoliy yo'nalish (bajarilmagan, yangi tuning protokoli kerak): o'qitishga
idle profil va profil o'tishlarini kiritish, yoki pog'onaga chidamli feature'lar (masalan medianali oyna). Holdout bu muzlatilgan
parametrlar bilan, hech narsa o'zgartirilmasdan o'tkaziladi.

### 7.7 Qayta ishlab chiqarish
`python -m app.experiments ml-tune 01a237bd-96a7-7df1-9762-21c0301622e4 [--version V --out DIR]`;
`python -m app.experiments ml-fpdiag 01a237bd-96a7-7df1-9762-21c0301622e4 --config-set 0.999,30,0 ... [--version V]`;
v2 modeli: `python -m app.analyzer.ml train --run 01a233f8-… --run 01a235f7-… --exclude 2026-12-02T09:15:07Z/2026-12-02T09:18:16Z --feature-spec v2 --no-activate`.

## 8. 2b-faza: jonli holdout (bitta run, muzlatilgan konfiguratsiya)
**Protokol.** `holdout.yml` (plan sha256 `08c868a4…`, run'dagi bilan bir xil), `detection` rejimi, `REPEAT=5`, **bitta** jonli run
(`01a23aec-cf81-77d7-9219-d9d8e3d3d360`, 2026-12-03 08:02 → 19:45 UTC, 11.7 soat, 40/40 injeksiya, uzilish yo'q), barcha
detektorlar yoqilgan, `ML_ENABLED=true`, muzlatilgan model v1 `20261202T171137Z-b60ec452`, anomaliya `(0.999, 120 s, quiet 0)`,
prognoz `(600 s, 0.7)`. Parametrlar run'dan oldin ham, keyin ham o'zgartirilmadi. Smoke (5+ daqiqa, run'dan oldin): `run_ml` xatosiz,
3 node baholandi, prognoz «o'sish yo'q», 0 alert. **Qo'llar bitta run alertlarini `detector` bo'yicha filtrlash bilan olingan**
(bir xil injeksiyalar): A = static, B = static + adaptive, C = B + ML anomaliya; prognoz hech bir qo'lga kirmaydi, alohida baholanadi.
Moslashtirish — o'zgarmagan `match()` (qoida 1); qoida 1b — ikkilamchi. Hisobot: `experiments/results/holdout-detection-01a23aec/`
(`summary.md`, `results.json`, `injections.csv`, `first-alerts.csv`, `mem-effect.csv`, `forecast.csv`, `false-positives.csv`, `ml-posthoc.csv`).
Jonli alertlar: adaptive 25 (`mem_drift` 17, `mem_anomaly` 8), static 10 (`disk_warn`), forecast 10 (`disk_forecast`), **ml 0**.

### 8.1 Recall (Wilson 95 %) va MTTD (mediana, bootstrap 95 % CI; n = 5 takror)
| stsenariy | A static | B +adaptive | C +ML | MTTD B (s) |
|---|---|---|---|---|
| web_cpu_mem (ko'p o'zgaruvchan) | 0/5 [0–43 %] | **5/5** [57–100 %] | 5/5 | 69 [66–76] |
| db_disk_io | 0/5 | 2/5 [12–77 %] | 2/5 | 209 [56–363] (n=2) |
| web_net_burst | 0/5 | 0/5 | 0/5 | — |
| db_mem_sawtooth | 0/5 | **5/5** [57–100 %] | 5/5 | 93 [78–112] |
| file_disk_fill_fast (1500 s) | 5/5 | 5/5 | 5/5 | 1386 [1381–1392] (A ham) |
| db_disk_fill_slow (2400 s) | 5/5 | 5/5 | 5/5 | 499 [52–760]; A: 2185 [2180–2191] |
| **jami (30)** | **10/30** [19–51 %] | **22/30** [56–86 %] | **22/30** [56–86 %] | 103 [76–601] |

**McNemar exact.** A→B: ikkalasi 10, faqat B 12, faqat A 0, hech biri 8, **p = 0.00049**. B→C: diskordant juft **0**
(ikkalasi 22, hech biri 8), p = 1 — test ma'lumotsiz: **ML anomaliya detektori bitta ham injeksiyani qo'shmadi (ML yolg'iz 0/30,
Wilson [0–11 %])**. Oldindan e'lon qilingan «foydali recall» ostonasi (§14) ML uchun bajarilmadi.

**Atribusiya: qoida 1 (shu node'dagi ISTALGAN alert) va kutilgan detektor.** Yuqoridagi jadval o'zgarmagan qoida 1 bo'yicha. Har bir
aniqlash kutilgan detektordan kelganmi? «On-topic» = nosozlik buzadigan metrika oilasining qoidasi (`cpu-mem`: `cpu_*`/`mem_*`;
`disk-io`, `disk-trend`: `disk_*`; `net-burst`: `net_*`; `mem-sawtooth`: `mem_*`; ko'p o'zgaruvchan `ml_anomaly` hamma joyda).
**Bu xaritalash holdout natijalari ko'rilgandan KEYIN yozilgan** (birinchi hisobotda disk stsenariylarida `mem_drift` ko'rindi), shuning
uchun u ikkilamchi hisobot; asosiy raqamlar qoida 1 da qoladi.
| stsenariy | A: qoida 1 → on-topic | B: qoida 1 → on-topic | C: qoida 1 → on-topic | disk_forecast |
|---|---|---|---|---|
| web_cpu_mem | 0/5 → 0/5 | 5/5 → **5/5** | 5/5 → 5/5 | 0/5 |
| db_disk_io | 0/5 → 0/5 | 2/5 → **0/5** | 2/5 → 0/5 | 0/5 |
| web_net_burst | 0/5 → 0/5 | 0/5 → 0/5 | 0/5 → 0/5 | 0/5 |
| db_mem_sawtooth | 0/5 → 0/5 | 5/5 → **5/5** | 5/5 → 5/5 | 0/5 |
| file_disk_fill_fast | 5/5 → 5/5 | 5/5 → 5/5 | 5/5 → 5/5 | 5/5 |
| db_disk_fill_slow | 5/5 → 5/5 | 5/5 → 5/5 | 5/5 → 5/5 | 5/5 |
| **jami (30)** | 10/30 → **10/30** | 22/30 → **20/30** | 22/30 → **20/30** | 10/30 |
On-topic McNemar exact: A→B faqat B 10, faqat A 0, **p = 0.002** (qoida 1: 12/0, p = 0.0005); B→C diskordant 0 (p = 1). Xulosa o'zgarmadi
(adaptiv qatlam nozik nosozliklarni qo'shadi; ML hech narsa qo'shmaydi), lekin B ning haqiqiy hissasi 12 emas, **10 ta** injeksiya:
`cpu-mem` 5 va `mem-sawtooth` 5; qolgan 2 ta (`db_disk_io`) — off-topic `mem_drift` tasodifi.

**Disk to'ldirish: qaysi detektor birinchi.** `file_disk_fill_fast` (5/5 takror): birinchi alert **`disk_forecast`** (413–433 s). `db_disk_fill_slow`:
birinchi alert 3/5 da **`adaptive/mem_drift`** (52, 384, 499 s), 2/5 da `disk_forecast`; lekin birinchi **on-topic** alert 5/5 da
`disk_forecast` (568–578 s), static `disk_warn` esa ~2185 s da. Ya'ni B ning slow-fill MTTD medianasi (499 s) disk detektori emas, `mem_drift`
hisobiga; disk uchun haqiqiy erta ogohlantirish — faqat prognoz. **Lead time faqat `disk_forecast` alertlaridan** hisoblanadi (§8.3);
static `disk_warn` lead — taqqoslash uchun alohida ustun, hech qachon aralashtirilmaydi.

### 8.2 Soxta musbatlar (negativlar: normal 5×900 s + benign level-shift 5×900 s = 2.50 soat)
| qo' | neg_normal_web | neg_level_shift | jami FP/soat [aniq Poisson 95 % CI] | butun run raw FP (1b) |
|---|---|---|---|---|
| A, B, C | 0 (1b: 0) | 0 (1b: 0) | **0.00 [0.00–1.47]** (1b: bir xil) | 0 (0), 0.00 [0.00–0.31]/soat |
Barcha qo'llarda butun run (11.7 soat) davomida mos kelmagan alert yo'q — shu sababli qoida 1b raw bilan bir xil. Yuqori chegara keng
(2.5 soat): «FP ≤ 1.47/soat» deyish mumkin, «FP yo'q» deb bo'lmaydi.

### 8.3 Disk prognozi (alohida; limit 95 %, ufq 3600 s; har sath uchun n=5)
| stsenariy | aniqlandi | lead → 90 % | lead → 95 % | static `disk_warn` lead → 95 % | ETA xatosi alertda | 25 % | 50 % | 75 % |
|---|---|---|---|---|---|---|---|---|
| 2400 s (db_disk_fill_slow) | 5/5 [57–100 %] | 1689 s [1677…1691] | 1812 s [1810…1824] | 201 s | +6 s [1…12] | +5 s | +7 s | +8 s |
| 1500 s (file_disk_fill_fast) | 5/5 [57–100 %] | 989 s [980…1004] | 1071 s [1059…1079] (n=4) | 107 s | +100 s [32…100] | **+380 s** | −0 s | +3 s |
**Soxta prognoz: 0** (10 alert, hammasi disk-trend oynalarida). Prognoz ogohlantirishi ramp'ning ~24–29 % ida (569 s / 413–433 s)
beradi: diskning 95 % ga yetishidan 1071–1812 s (18–30 daqiqa) oldin, static `disk_warn` esa atigi 107–201 s oldin. Kamchilik: tez ramp'da
erta ETA **kech** (+380 s 25 % da): 600 s oyna ramp boshidagi tekis qismni ham o'z ichiga oladi (**gipoteza**: Theil-Sen median qiyalikni past
baholaydi; sintetik chiziqda `tests/test_experiments_holdout.py` buni xarakterlaydi — ETA xatosi musbat — lekin jonli run'da alohida
tekshirilmagan); 50 % dan keyin xato ±3 s. `file_disk_fill_fast` #5 da disk 94.5 % ga yetmadi (ekstrapolyatsiya; 95 % lead uchun n=4).

### 8.4 ML anomaliya nima uchun 0 (post-hoc tavsif, sozlash emas)
Muzlatilgan model xuddi shu yozilgan namunalarda qayta o'ynatildi: **0 alert; jonli run ham 0 alert berdi — mos keladi**. Bu jonli ML yo'li
ishlaganini **mustaqil isbotlamaydi** (ikkala son 0): faqat bilvosita dalil bor — `run_ml` bir chaqiruvda anomaliya va prognozni
ishga tushiradi va 10 ta `disk_forecast` alerti chiqdi, ya'ni ML runtime yuklangan va chaqirilgan; anomaliya shoxchasidagi istisnolar
log'ga yoziladi, lekin run'ning analyzer log'lari saqlanmagan (konteyner runner tomonidan qayta yaratiladi). Run oldidagi smoke (5+ daqiqa:
`run_ml` xatosiz, 3 node baholandi) buyruq chiqishi sessiya log'ida, repoga commit qilinmagan. Replay esa o'z `gap`/`tolerance` sozlamalari
bilan ishlaydi. Skor/chegara eng yuqori: web_net_burst 1.09 (121 namunadan 52 tasi chegaradan yuqori, eng
uzun ketma-ket **90 s**, kerak 120 s), web_cpu_mem 1.10 (28/180; 60 s), file_disk_fill_fast 1.08 (37/520; 45 s), db_disk_io 1.01
(3/140; 0 s); db_mem_sawtooth 0.99, db_disk_fill_slow 0.99, negativlar 0.94–0.97 (chegaradan yuqori 0 namuna). Ya'ni model
yangi nosozliklarni «sezadi» (skor chegaraga yaqinlashadi/oshadi), lekin `for_seconds=120` + 0.999 kvantili ularni alertga aylantirmaydi.
Bu raqamlar **holdout'dan olingan**, shuning uchun ular bilan parametr tanlanmaydi (tuning'ga qaytarish — ma'lumot oqishi); faqat
kelgusi ishda yangi tuning to'plamida tekshiriladigan gipoteza.

### 8.5 Cheklovlar (halol)
* **n = 5 takror/stsenariy**: Wilson/bootstrap intervallari keng; per-stsenariy McNemar'da diskordant juftlar < 6.
* **Qoida 1 — «shu node'dagi istalgan alert»** (validlikka tahdid): off-topic alertlar ham aniqlash hisoblanadi. Disk to'ldirish
  stsenariylarida bu **tmpfs yon ta'siri**: `/data` — 32 MB tmpfs (`deploy/docker-compose.testbed.yml`), shuning uchun to'ldirish xotira
  sifatida ham hisoblanadi: `mem.percent` har bir to'ldirishda ~12 punktga o'sdi (`mem-effect.csv`, nosozlik oynasida oxirgi − birinchi namuna: `db_disk_fill_slow`
  +11.8…+12.1, `file_disk_fill_fast` +11.6…+11.9; 5/5 takrorda). Sekin (2400 s) to'ldirishda bu `adaptive/mem_drift` ni 5/5 takrorda ishga tushirdi (birinchi alert 3/5 da) — shuning uchun
  B ning slow-fill MTTD'si «tezroq disk detektori» emas. Tez (1500 s) to'ldirishda `mem_drift` chiqmadi. **`db_disk_io`** dagi 2/5 `mem_drift`
  boshqa hodisa: bu stsenariyda `mem.percent` tekis (`mem-effect.csv`: −0.9…0.0 punkt), ya'ni I/O xotirani siljitmagan; sababi aniqlanmadi (adaptiv bazaning
  oldingi stsenariydan qolgan holati taxmin, tekshirilmagan). Atribusiya jadvali (§8.1) buni ochiq ko'rsatadi; A, B, C uchun qoida bir xil.
* **`file_disk_fill_fast` #5 disk 94.5 % ga yetmadi** (ramp tugadi, ekstrapolyatsiya qilingan «haqiqiy» vaqt): 95 % ga lead faqat **n = 4**
  takror bo'yicha; ETA xatosi va 90 % lead 5/5 bo'yicha (90 % ga yetgan). Disk-fill stsenariylar soni (2 tezlik × 5) kichik.
* **Filtrlash bitta run'da**: har qo' alohida run emas; detektorlar bir-biriga ta'sir qilmaydi (detection rejimi, responder o'chiq,
  quiet=0), lekin ML/adaptive jonli yukini baham ko'radi.
* **Holdout to'plami kichik va sintetik**: 6 nosozlik turi, 3 node; 0 FP — keng CI (≤ 1.47/soat); web_net_burst hech bir detektorda yo'q.
* v2 holdout'da sinalmadi (§14: g'olib emas, muzlatilmagan).

### 8.6 Xulosa
Adaptiv qatlam (B) static'ga nisbatan nozik nosozliklarni sezilarli yaxshiladi (asosiy, oldindan belgilangan qoida 1: 10/30 → 22/30, p=0.0005;
**ikkilamchi, natijadan keyin kiritilgan** kutilgan-detektor xaritalashi bo'yicha 10/30 → 20/30, p=0.002; ko'p o'zgaruvchan va sawtooth 5/5). ML anomaliya detektori muzlatilgan shaklda **hech narsa qo'shmadi** (0/30, FP ham 0). Disk prognozi esa aniq foyda berdi:
to'lishdan 18–30 daqiqa oldin, soxta signalsiz. Tezis uchun halol xulosa: ML'ning isbotlangan hissasi — prognoz; anomaliya
detektori — salbiy natija, sabablari §7 va §8.4.

### 8.7 Qayta ishlab chiqarish
`cd backend && uv run python -m app.experiments holdout-report 01a23aec-cf81-77d7-9219-d9d8e3d3d360` (faqat o'qiydi; muzlatilgan
`deploy/rules/ml.yml` + `deploy/ml/CURRENT` kerak). Test: `tests/test_experiments_holdout.py` (arm filtrlash, recall/FP-soat, `forecast_core`: lead/ETA xatosi/soxta prognoz, `posthoc_core`: haqiqiy mayda Isolation Forest).
