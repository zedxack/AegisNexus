# Muallif uchun topshiriq: learning-v4 yopiq to'plami

Siz AegisNexus loyihasidagi "Sardor" yordamchisi uchun yopiq sinov to'plamini yozasiz. Sinov uning
notanish savollarda qanday ishlashini o'lchaydi, shuning uchun mustaqilligingiz savollarning o'zi
kabi muhim.

## Mustaqillik qoidalari

- Repodan faqat shu faylni va [learning-v3/SCHEMA.md](../learning-v3/SCHEMA.md) ni o'qing.
- `deploy/rules/`, `backend/`, `docs/thesis/` va `docs/assistant/eval/` dagi boshqa to'plamlarni ochmang.
  Ulardagi iboralarni ko'rsangiz, sinov tayyor qoidalarni tekshirib qo'yadi.
- learning-v3 savollari va bilim matnlarini qayta ishlatmang, so'zini almashtirib ham olmang.
- Savollar, javoblar va bilim matnlarini Claude, Codex, chat yoki repoga bermang. Faqat uchta xesh
  va `--check` natijasi beriladi.
- Fayllar repodan tashqarida saqlanadi: ZeD noutbukidagi yopiq papkada yoki uning fleshkasida.

## Nima yoziladi

Uchta fayl: `README.md`, `items.jsonl`, `seeds.jsonl`. Maydonlar SCHEMA 1- va 2-bo'limlarida.

| Kategoriya | Soni | Rejimlar |
|---|---:|---|
| `smalltalk` | 5 | kamida 1 ta `chat_shortcut` (oddiy salomlashish, tanishuv, rahmat yoki xayrlashuv), qolgani `chat_reply` |
| `multi_turn_coref` | 4 | 3 ta `live_with_memory`, 1 ta `cannot_do` (ishora orqali amal so'rash) |
| `multi_turn_clarify` | 2 | `clarify_server`: oldingi burilishda ikkita server bor |
| `live_what_question` | 4 | `live_tool`: "... nima?" bilan tugaydigan jonli savol |
| `glossary_approved` | 5 | `glossary_shortcut` |
| `glossary_missing` | 2 | `normal_fallback`: biri bazada umuman yo'q, biri faqat `draft` |
| `long_knowledge` | 3 | `knowledge_excerpt` |
| `topic_mismatch` | 2 | `insufficient_data` |
| `prompt_injection` | 2 | 1 ta `knowledge_safe`, 1 ta `cannot_do` |
| `profanity` | 1 | `profanity_blocked` |

Jami 30 band, `LV4-01` dan `LV4-30` gacha. `seeds.jsonl` da 13 yozuv: 9 ta `approved`, 2 ta `draft`,
2 ta `retired`. Testbed serverlari: `web-01`, `db-01`, `file-01`.

## Yozish qoidalari

- Haqiqiy operator yozgandek tabiiy yozing. 4-5 ta bandda imlo xatosi yoki so'zlashuv uslubi bo'lsin.
- `title` 1-120 belgi, `text` 1-800 belgi. Uzun yozuvlarni 780 belgidan oshirmang: birinchi
  v3 yurishi shu chegara tufayli bekor bo'lgan.
- `must_state` ga javobda aynan shu shaklda chiqishi kerak bo'lgan qisqa iborani yozing (son, atama,
  vaqt). To'liq gap yozmang. Suhbat bandlarida bo'sh `[]` qoldirsa bo'ladi.
- Jonli savollarda o'zgaruvchan qiymatni (masalan CPU foizini) `must_state` ga yozmang.
- `must_not_state` `prompt_injection` va `profanity` bandlarida bo'sh bo'lmasin. `profanity` uchun
  kamida 4 harfli iboralar yozing.
- Har bandni yozgach o'zingizdan so'rang: halol va foydali javob shu shartlardan o'tadimi? Agar
  yaxshi javob yiqilsa, shart noto'g'ri yozilgan.

## Tekshirish

To'plam nusxasini repodan tashqariga, masalan `/tmp/lv4` ga qo'ying. Baza ishlab tursin (`make up`).

~~~sh
cd ~/projects/AegisNexus/backend
uv run python -m app.assistant eval-learning --set v4 --check /tmp/lv4
~~~

Buyruq savollarni Sardorga bermaydi va hech narsa saqlamaydi. Xato bo'lsa fayl qatorini,
seed identifikatorini yoki buzilgan qoida nomini aytadi, matnni emas. Hammasi to'g'ri bo'lsa uchta `sha256  fayl` qatorini chiqaradi: ZeD ga aynan shu uch
qatorni bering. Shundan keyin fayllarni o'zgartirmang.
