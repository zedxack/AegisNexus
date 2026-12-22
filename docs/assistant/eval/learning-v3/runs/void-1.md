# learning-v3: birinchi yopiq yurish — VOID

- Qayd sanasi: **2026-12-22** (UTC).
- Yurish boshlangan vaqt: **2026-12-20T19:23:43.221551+00:00** (UTC; metama'lumotdagi `started_at`).
- Muzlatilgan kod commit'i: **`4b49cd0`**.
- Chiqish kodi: **2**.
- Sabab: seed yuklashdagi `IntegrityError`; `assistant_knowledge` jadvalidagi
  `title` **1..120**, `body` **1..800** belgi CHECK cheklovlariga mos kelmaslik.
- Bajarilgan bandlar: **0**. Hech bir band natijasi olinmagan yoki ko'rilmagan.
- Hukm: **VOID**, SCHEMA §8.2.1 dagi natijani ko'rishdan oldingi texnik xato qoidasi asosida.
  Bu yordamchining sifat bahosi yoki o'tdi/o'tmadi natijasi emas.

Chiqish kodi, xato sababi va bajarilgan bandlar soni operatorning bayonotidan qayd etildi;
metama'lumotda bu maydonlar yo'q. Boshlanish vaqti va kod commit'i metama'lumotdan tekshirildi.

Asl metama'lumot: [`void-1.meta.json`](void-1.meta.json) — `/tmp/lv3-results/meta.json` ning
o'zgartirilmagan nusxasi (ikkala faylning sha256 qiymati bir xil; savol, javob va seed matnlari yo'q).
sha256: `de04148a801fb8c85775e9d0b98196ad51b34f36712b67416068d52a12c06e4f`.

Yopiq to'plam muallifi seedlarni mavjud chegaralarga moslaydi va yangi xeshlarni alohida
commit qiladi. Yangi xeshlar yangi fingerprint va yangi `.started` nomini beradi.
Eski `.started` belgisi saqlanadi; uni o'chirish yoki qayta nomlash orqali yurishni
qayta ochish taqiqlanadi. Bu tuzatishda yopiq to'plam o'qilmadi va qayta yuritilmadi.
