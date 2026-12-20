# Cheklangan suhbat uchun dev to'plam

**Sinovdan keyingi, yopiq to'plamda o'lchanmagan.**

items.jsonl faylida 14 ta yangi savol bor. Har toifadan ikki savol olingan.
Savollar API orqali yuboriladi va model navbati band turgan paytda sekundomer bilan
o'lchanadi. PostgreSQL test bazasiga ikki tasdiqlangan ta'rif, bitta qoralama va
bitta bekor qilingan ta'rif kiritiladi. O'lchov SSE javobi to'liq qabul qilinganda tugaydi.
Har bir savol uchun 2 soniyalik chegara tekshiriladi. Jadvalni qayta olish buyrug'i

~~~sh
uv run --directory backend pytest -q -s tests/test_assistant_chat.py -k chat_dev
~~~

To'g'rilik kutilgan javob bo'lagi, holat, iqtibos va insufficient_data bilan aniqlanadi.
Natijalar [BMI hisobotining 9-bo'limida](../../../thesis/12-hardening.md#9-sardorning-cheklangan-suhbati).
