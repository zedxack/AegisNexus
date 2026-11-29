# ADR 0002: Metrikalarni saqlash — tor jadval + native kunlik partitsiya

- Holat: qabul qilingan
- Sana: 2026-11-29

## Kontekst

Agent har 15 soniyada serverdan metrikalar yuboradi (CPU, RAM, disk, tarmoq, servislar).
Testbed: 3 server × taxminan 20 metrika (disk va tarmoq interfeyslari uchun alohida `label`).

Hajm hisobi (taxminiy, o'lchanmagan):

| Ko'rsatkich | Qiymat |
|---|---|
| Yozuvlar tezligi | 3 × 20 / 15 s = 4 qator/s |
| Bir kunda | 4 × 86 400 ≈ 345 600 qator |
| 30 kunda (retention) | ≈ 10,4 mln qator |
| Qator hajmi (ma'lumot + PK indeksi + `ts` indeksi) | ≈ 120–180 bayt (baho) |
| 30 kunlik umumiy hajm | ≈ 1,2–1,9 GB (baho) |

Bu hajm bitta PostgreSQL uchun juda kichik; muammo — eski ma'lumotni **tez va arzon o'chirish**
hamda vaqt oralig'i bo'yicha so'rovlarni tez bajarish.

## Qaror

1. **Tor (narrow) jadval:** `metric_samples(server_id, ts, metric, label, value)`.
   Yangi metrika qo'shish sxema o'zgartirishni talab qilmaydi (keng jadvalda har bir metrika — yangi ustun).
2. **Native deklarativ partitsiya:** `PARTITION BY RANGE (ts)`, har kun uchun bitta partitsiya
   (`metric_samples_pYYYYMMDD`, UTC chegaralari).
3. **Default partitsiya yo'q.** Partitsiyasi yo'q kun uchun INSERT aniq xato bilan
   (`no partition of relation ...`) yiqiladi — ma'lumot jimgina noto'g'ri joyga tushmaydi.
4. Partitsiyalarni `app/services/partitions.py` boshqaradi (`ensure` — oldindan yaratish,
   `prune` — retention'dan eskilarini DROP qilish). Rejalashtirish (scheduler) keyingi bosqichda.
5. PK: `(server_id, metric, label, ts)` — partitsiya kaliti `ts` PK ichida bo'lishi shart; bu
   dublikat nuqtalardan ham himoya qiladi. Qo'shimcha indeks: `(ts)`.

## Nima uchun TimescaleDB emas

- **Qo'shimcha komponent:** rasmiy `postgres:18` image'ida yo'q; alohida image/extension, versiya
  mosligi (PG 18 qo'llab-quvvatlashi) va yangilash xavfi paydo bo'ladi. Bitta dissertatsiya loyihasi uchun ortiqcha.
- **Hajm kichik:** ~10 mln qator/30 kun — oddiy partitsiyalangan jadval bemalol uddalaydi.
  Hypertable, avtomatik compression va continuous aggregates katta hajm uchun foydali, bizda kerak emas.
- **Retention allaqachon hal:** eski kunni `DROP TABLE` qilish `DELETE` + VACUUM'dan tez va
  bloat yaratmaydi — TimescaleDB'ning asosiy foydasi shu, native partitsiya ham beradi.
- **Soddalik va qayta ishlab chiqarish:** faqat standart PostgreSQL, standart SQL; tezis
  o'quvchisi istalgan PG'da qayta ishga tushira oladi.

## Oqibatlar

- (+) Qo'shimcha dependency yo'q; retention — O(1) DROP.
- (−) Partitsiyalarni o'zimiz yaratishimiz kerak: scheduler ishlamasa, bir necha kundan keyin
  INSERT'lar yiqiladi. `days_ahead=3` zaxira beradi; keyingi bosqichda monitoring/scheduler qo'shiladi.
- (−) Compression va downsampling yo'q. Agar hajm sezilarli oshsa (yuzlab server),
  yangi ADR bilan TimescaleDB yoki rollup jadvallarini qayta ko'rib chiqamiz.
- (−) Tor jadvalda bitta "snapshot" so'rovi bir nechta qatorni o'qiydi; bu hajmda muammo emas.
