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
