# Jonli savollar uchun dev to'plam: javob mazmuni

**Sozlash uchun ochiq to'plam. Yopiq sinov emas: bu yerdagi natija yopiq natija o'rnini bosmaydi.**

[chat-dev2](../chat-dev2/README.md) faqat savol to'g'ri yo'lda yakunlanganini tekshiradi. Uning
jonli yurishida model savolda aytilmagan server, daraja yoki sanani filtrga qo'shib, bor narsani
«yo'q» degani ko'rindi ([tezis 12, §12.3](../../../thesis/12-hardening.md)). Bu to'plam javobning
o'zini tekshiradi. Savollar va kutilgan qiymatlar model yurishidan oldin yozilgan. Muallif tuzatishni
ham yozgan, shuning uchun natija umumiy aniqlikni isbotlamaydi.

LD29–LD35 savollari birinchi jonli yurishdan keyin, tuzatilgan kod yurgizilishidan oldin qo'shilgan:
tuzatishlar faqat LD01–LD28 ga moslashib qolmaganini ko'rsatadi. LD36–LD45
ikkinchi tuzatish bilan birga, u yurgizilishidan oldin yozilgan.

Shu paytda baho ham qattiqlashdi: bir so'zni to'rt marta ketma-ket takrorlagan javob o'tmaydi, LD11 va LD26 ga `must_not`
qo'shildi. Sababi: `fe4f10c` da LD19 («CPU yuklanishi» va oltmishta bir xil belgi) va LD26 (yomonroq server noto'g'ri
aytilgan) o'tgan deb sanalgan edi. Keyinroq LD33 ham shunday qattiqlashdi: `4f240a1` da noto'g'ri javob o'tib ketgan
edi. Saqlangan barcha javoblar yangi qoida bilan qayta baholandi.

## Sinov bazasi

`backend/tests/test_assistant_live_dev.py` har yurishda bir xil holatni yaratadi:

| Server | Holat | Alert | Insident |
|---|---|---|---|
| `web-01` | onlayn | `cpu_high`, critical, 97,2 %, 2 soatdan beri yonib turibdi | ochiq, 2 soat oldin |
| `db-01` | onlayn | `disk_warn` `/var`, warning, 86,4 %, 9 kundan beri yonib turibdi | ochiq, 9 kun oldin |
| `file-01` | oflayn | `service_down`, 3 kun oldin hal bo'lgan | hal bo'lgan, 3 kun oldin |

`web-01` da CPU ning oxirgi o'lchovi 95 %. O'lchovlar vaqti har savol oldidan hozirgi vaqtga suriladi: yurish
bir soatga yaqin davom etadi, birinchi yurishda LD21 uchun o'lchovlar shu sabab eskirib qolgan edi.

## Baholash

`must` dagi har ro'yxatdan kamida bitta ifoda javobda bo'lishi, `must_not` dagilar bo'lmasligi va
holat `ok` bo'lishi kerak. Ifodalar kichik harfga o'tkazilgan javobda regex sifatida qidiriladi. Bu
qo'pol tekshiruv: kerakli so'z bor, lekin gap noto'g'ri bo'lishi mumkin. Shuning uchun javoblar
o'qib ham chiqiladi.

| Guruh | Nima tekshiriladi |
|---|---|
| `status` | Umumiy ahvol savoliga kod uchala server haqida javob beradi, model chaqirilmaydi |
| `clarify` | Bitta server ko'rsatkichi so'ralgan, server aytilmagan: qaysi server ekani so'raladi |
| `live` | Model ma'lumotni o'qib, to'g'ri qiymat yoki serverni aytadi |

~~~sh
AEGIS_LIVE_DEV_LLM_URL=http://127.0.0.1:PORT \
  uv run --directory backend pytest -q -s tests/test_assistant_live_dev.py
~~~

`AEGIS_LIVE_DEV_ONLY=LD21,LD29` faqat ko'rsatilgan savollarni yurgizadi.
