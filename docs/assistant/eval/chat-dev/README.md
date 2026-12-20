# Cheklangan suhbat uchun dev to'plam

**Sinovdan keyingi, yopiq to'plamda o'lchanmagan.**

items.jsonl to'plamida qisqa suhbat, lug'at, jonli savol, server tanlash,
ketma-ket ishora va mavzu nomuvofiqligi holatlari bor. Sinovlar haqiqiy PostgreSQL'da
o'tadi. Vaqt API so'rovi yuborilishidan SSE javobi to'liq kelguncha o'lchanadi.

- Tezkor javob va uzun ta'riflar model navbati band holatda tekshiriladi. Tasdiqlangan
  ta'rifi topilmagan va jonli savollar uchun oddiy navbatga kirish tekshiriladi.
- Standart yugurishda chat modeli manzili yopiq portga qaratiladi. Bu yo'nalish
  tekshiruvini model javobi sifatidan ajratadi. Xotira sinovi bitta suhbatda aniq
  server bilan boshlanadi va to'rtta ketma-ket ishorani tekshiradi.
- Real embedding sinovida noto'g'ri mavzudagi tasdiqlangan yozuvlar indekslanadi.
  So'rov ularni iqtibos qilmasligi kerak. Real chat modeli yugurishida to'rtta jonli
  savolning modelga yetishi va jonli ma'lumot o'qigan vositalar qayd etiladi.

~~~sh
uv run --directory backend pytest -q -s tests/test_assistant_chat.py -k chat_dev
~~~

Real xizmatlar bilan o'lchash uchun pytest jarayoniga AEGIS_CHAT_DEV_LLM_URL va
AEGIS_CHAT_DEV_EMBED_URL ni bering. Navbat va yo'nalish tekshiruvlari bu manzillarga
bog'liq emas. Natijalar [BMI hisobotining 9-bo'limida](../../../thesis/12-hardening.md#9-sardorning-cheklangan-suhbati).
