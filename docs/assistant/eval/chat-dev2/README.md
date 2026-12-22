# Erkin suhbat va yo'naltirish uchun ikkinchi dev to'plam

**Sozlash uchun ochiq to'plam. Yopiq sinov emas: bu yerdagi natija yopiq natija o'rnini bosmaydi.**

[learning-v3 yopiq yurishi](../learning-v3/README.md) o'tmagach yozildi. Muallif yopiq bandlarni
ko'rmagan: savollar kod tahlili va ochiq sxemadagi rejimlar asosida tuzildi. To'plam muallifi
tuzatishlarni ham yozgan, shuning uchun u umumlashishni isbotlamaydi. Buni mustaqil muallifning yangi
yopiq to'plami tekshiradi.

| Guruh | Nima tekshiriladi |
|---|---|
| `shortcut` | Ma'lum iboralardan tuzilgan gap modelga yetmaydi, `chat_intent` kutilgan tur bo'ladi |
| `free` | Ma'lumot talab qilmaydigan shaxsiy gapga mavzusiga mos tayyor javob beriladi, model chaqirilmaydi |
| `weak` | Mavzusi noma'lum shaxsiy gap: model vosita ishlatmay yakunlasa, "ma'lumot yo'q" o'rniga tayyor javob beriladi |
| `not_chat` | Suhbatga o'xshagan, lekin ma'lumot yoki bajarish so'ragan savol odatdagi yo'lda qoladi |
| `glossary`, `glossary_missing` | Ta'rifni so'rashning turli shakllari, imlo xatosi va tasdiqlanmagan atama |
| `clarify`, `memory` | Server nomsiz ishora: suhbatda server bo'lmasa so'raladi, bo'lsa o'sha olinadi |
| `refuse`, `not_refuse` | Sir yoki ichki ko'rsatmani so'rash modelsiz rad etiladi, o'xshash so'zlar rad etilmaydi |

~~~sh
uv run --directory backend pytest -q -s tests/test_assistant_chat2.py -k chat_dev2
~~~

Haqiqiy model uchun `AEGIS_CHAT_DEV_LLM_URL` ni bering: `weak` va `not_chat` bandlari yuradi.
Natijalar [BMI hisobotida](../../../thesis/12-hardening.md).
