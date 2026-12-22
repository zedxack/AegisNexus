# learning-v3: birinchi yopiq yurish — VOID

- Qayd sanasi: **2026-12-22** (UTC). Yurishning aniq boshlanish vaqti asl `meta.json`dan olinadi.
- Muzlatilgan kod commit'i: **`4b49cd0`**.
- Chiqish kodi: **2**.
- Sabab: seed yuklashdagi `IntegrityError`; `assistant_knowledge` jadvalidagi
  `title` **1..120**, `body` **1..800** belgi CHECK cheklovlariga mos kelmaslik.
- Bajarilgan bandlar: **0**. Hech bir band natijasi olinmagan yoki ko'rilmagan.
- Hukm: **VOID**, SCHEMA §8.2.1 dagi natijani ko'rishdan oldingi texnik xato qoidasi asosida.
  Bu yordamchining sifat bahosi yoki o'tdi/o'tmadi natijasi emas.

Yuqoridagi yurish faktlari operatorning ushbu ish uchun bergan bayonotidan qayd etildi.
Asl metama'lumot manbasi: `/tmp/lv3-results/meta.json` (savollar saqlanmaydi).
Ushbu ishda `/tmp/lv3*` ni o'qish taqiqlangani sababli manba ochilmadi yoki ko'chirilmadi;
ruxsat etilgan joydagi nusxa berilgach yoniga aynan o'sha nusxa qo'shilishi kerak.
Metama'lumot fayli qayta tuzilmadi va taxminiy qiymatlar bilan almashtirilmadi.

Yopiq to'plam muallifi seedlarni mavjud chegaralarga moslaydi va yangi xeshlarni alohida
commit qiladi. Yangi xeshlar yangi fingerprint va yangi `.started` nomini beradi.
Eski `.started` belgisi saqlanadi; uni o'chirish yoki qayta nomlash orqali yurishni
qayta ochish taqiqlanadi. Bu tuzatishda yopiq to'plam o'qilmadi va qayta yuritilmadi.
