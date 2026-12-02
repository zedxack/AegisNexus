# 09 — ML aniqlash: Isolation Forest va disk prognozi (Stage 9, 1-faza)

> Holat: **1-faza** — yadro va offline sanity. Tuning, muzlatish va jonli holdout (2-faza) **bajarilmagan**.
> Raqamlar: `experiments/results/ml-sanity/` (`python -m app.experiments ml-replay`), ADR 0009.
> Hech narsa sozlanmagan: parametrlar oldindan tanlangan default'lar.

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
