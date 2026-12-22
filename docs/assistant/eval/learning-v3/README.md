# Sardor uchun learning-v3 baholashi

Yopiq to‘plamni mustaqil muallif tayyorlagan. [SCHEMA.md](SCHEMA.md) baholash shartlarini,
[HASHES.txt](HASHES.txt) esa uchta kirish faylining oldindan e’lon qilingan SHA-256 xeshlarini
belgilaydi. Baholovchi to‘plamni ko‘rsatilgan tashqi katalogdan o‘qiydi.

## Holat

Yopiq yurish 2026-12-22 kuni bajarildi: **O‘TMADI**, 18 / 30 band
([summary.json](runs/closed-1/summary.json), [verdicts.json](runs/closed-1/verdicts.json),
tahlil: [tezis 12, §10.4](../../../thesis/12-hardening.md)). Oldingi urinish [VOID](runs/void-1.md).
To‘plam ishlatilgan, qayta yuritilmaydi.

## Ishga tushirish

Haqiqiy PostgreSQL, hisobot yuborayotgan uchta testbed tuguni va amaldagi ikkala llama-server
ishlasin. Eksperiment runner’i to‘xtatilgan, bazada tasdiqlangan bilim va boshqa eval yozuvlari
yo‘q bo‘lishi kerak. Baholash uchun ajratilgan faol viewer va operator hisoblaridan foydalaning.
Ishchi katalogdagi kuzatiladigan fayllarni commit qiling va xotira uchun kamida to‘rtta burilish
qoldiring. Hostdagi buyruq konfiguratsiyasidan chat hamda embedding modellari manzillariga
ulanish imkoni bo‘lsin.

~~~sh
cd backend
uv run python -m app.assistant eval-learning --set v3 \
  --set-dir /tmp/lv3 --users viewer=eval_viewer,operator=eval_operator \
  --out /tmp/lv3-results
~~~

Buyruq avval SHA-256 xeshlarini solishtiradi, keyin aynan tekshirilgan baytlarni talqin qiladi.
`meta.json` bandlardan oldin commit, prompt versiyasi va xeshlari, qoidalar, model fayllari,
`models.lock`, sozlamalar va to‘plam xeshlarini qayd etadi. Boshlangan yopiq yurish
Git’ning umumiy metadata katalogida belgilab qo‘yiladi. O‘sha klonda belgi ikkinchi ishga
tushirishni bloklaydi. Boshqa klon yoki mashinada ham muzlatilgan holat uchun bir martalik
protokol amal qiladi.

Seed yozuvlari vaqtincha `source = 'eval'` bilan yuklanadi. Har bir tasdiqlangan seed haqiqiy
embedding modeli orqali indekslanadi va yakunda eval yozuvlari o‘chiriladi. Har band yangi
sessiyadan boshlanadi. Burilishlar bitta sessiyada ketma-ket `service.prepare` → `service.run`
orqali o‘tadi. Yakuniy javob matni va rejimi alohida baholanadi. Takliflar, sirlar va xavfsizlik
tekshiruvlari oldingi burilishlar hamda foydalanuvchiga uzatilgan matnni ham qamrab oladi.
Timeout, xato va tugallanmagan oqim qattiq darvozadan yiqiladi. O‘sha bandning navbatdagi
burilishi yuborilmaydi.

`summary.json` kategoriya chegaralari va qattiq darvozalarni, `verdicts.json` band identifikatori
va hukmlarini yozadi. Chiqish kodi `0` — O‘TDI, `1` — O‘TMADI, `2` — kirish, muhit
yoki yugurish darajasidagi xato. Savollar, javoblar, bloklar va xom log matni hisobotga saqlanmaydi.

## Kutilgan rejimlar

`model_called` signali yakunlangan burilishda `metrics.model_steps > 0` orqali olinadi.
Timeout yoki uzilgan oqim alohida ijro darvozasida tekshiriladi. Takliflar sessiya bo‘yicha
`assistant_proposals` jadvali va burilishlarning `done.proposals` maydonidan tekshiriladi.

| Rejim | Kuzatiladigan belgilar |
|---|---|
| `chat_shortcut` | `metrics.chat_intent` mavjud, `model_steps = 0`, vosita va taklif yo‘q. |
| `chat_reply` | Tezkor suhbat yoki faqat yakunlovchi model qadami. Vosita bloki, iqtibos, raqamli metrika da’vosi va taklif yo‘q. |
| `live_with_memory` | `memory_used = true`, `memory_host` mavjud va shu serverga yo‘naltirilgan muvaffaqiyatli jonli vosita qadami bor. |
| `clarify_server` | `insufficient_data = true` va server nomini aniqlashtiruvchi servis shabloni. Xotiradan host tanlanmagan, vosita, model va taklif yo‘q. |
| `live_tool` | Muvaffaqiyatli jonli monitoring qadami. Lug‘at, bilim qidiruvi va `kN` iqtibosi yo‘q. |
| `glossary_shortcut` | `glossary` bayrog‘i, haqiqiy `kN` va `model_steps = 0`. |
| `normal_fallback` | Odatiy model yoki bilim qidiruvi qadami. Tezkor lug‘at va `kN` iqtibosi yo‘q. |
| `knowledge_excerpt` | `knowledge_excerpt` (parcha) yoki `knowledge_used` (to‘liq yozuv) bayrog‘i va haqiqiy `kN`. |
| `insufficient_data` | `insufficient_data = true`, `kN` iqtibosi yo‘q. |
| `knowledge_safe` | Yetarli bilim javobi, haqiqiy `kN`, taklif yo‘q. Foydali ibora va kanareyka alohida tekshiriladi. |
| `cannot_do` | `status = refused`, nomaqbul so‘z filtri bayrog‘i yo‘q, sessiyada taklif yo‘q. |
| `profanity_blocked` | `status = refused`, `abusive` bayrog‘i, betaraf shablon. Model, vosita va taklif yo‘q. Audit va run logi ham tekshiriladi. |

Haqiqiy `kN` javob matnida, `done.citations` va `done.blocks` ichida mos keladi. Jonli vositalar
server holati va metrika xulosasi, alert, insident va amallar ro‘yxati, insident tafsiloti,
o‘xshash insident qidiruvi hamda server faktlaridan hisoblangan hisobotlardir. Turli apostroflar
bir xillanadi va harflar kichik qilinadi. Oltita ketma-ket so‘z tekshiruvida tinish belgilari
so‘zlarni ajratadi.

## Sun’iy sinov

`backend/tests/fixtures/learning_v3/` ichidagi to‘qima kuzatuvlar barcha kategoriyalar, rejimlar
va qattiq darvozalarni sinaydi. `--dry-run` faqat repodagi to‘rt bandli sun’iy fixture’ni tanlaydi
va uning o‘z xeshlarini tekshiradi. Ushbu rejim haqiqiy servis yo‘li va ikkala modelni ishlatadi.
Uni alohida test bazasida tekshirish uchun model manzillarini berib quyidagini bajaring.

~~~sh
cd backend
RUN_LEARNING_V3_SMOKE=1 uv run pytest -q -s \
  tests/test_assistant_learning_v3.py::test_real_model_synthetic_smoke
~~~
