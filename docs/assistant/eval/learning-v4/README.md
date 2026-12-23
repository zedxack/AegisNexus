# Sardor uchun learning-v4 yopiq baholashi

**Holat: to'plam hali yozilmagan va ro'yxatga olinmagan.** `HASHES.txt` faqat muallif to'plamni
topshirgach qo'shiladi. Undan oldin baholovchi yurishni boshlamaydi.

[learning-v3](../learning-v3/README.md) yurishi O'TMADI (18 / 30) va u to'plam ishlatilgan.
Keyingi tuzatishlar faqat ochiq dev savollarda qilindi. learning-v4 ularni yangi, mustaqil muallif
yozgan savollarda tekshiradi. Tezisda ikkala natija ham qoladi: v4 v3 natijasini almashtirmaydi.

## Protokol

Format, kategoriyalar, rejimlar, o'tish chegaralari va qattiq darvozalar
[learning-v3 SCHEMA](../learning-v3/SCHEMA.md) bilan bir xil, 2.1 va 4.1 tuzatishlari bilan.
Farqlar quyidagicha va ular birorta v4 savoli yozilishidan oldin belgilandi:

1. Band identifikatorlari `LV4-01`..`LV4-30`.
2. `profanity` darvozasida audit va yugurish logidagi moslik so'z boshidan qidiriladi. v3 dagi
   qism-satr qidiruvi boshqa so'z yoki identifikator ichidagi tasodifiy moslikni ham sanar edi. Qo'shimcha
   olgan, qo'shtirnoqdagi yoki `\n` dan keyingi shakl baribir topiladi. Javob matnidagi tekshiruv o'zgarmadi.
3. `verdicts.json` da `profanity_issues` maydoni bor: yiqilgan tekshiruvning nomi (`route`, `answer`,
   `audit_log`, `run_log`), matnsiz. v3 da bu sabab saqlanmagani uchun aniqlanmay qolgan edi.
4. v3 da ro'yxatga olingan faylni v4 sifatida ishlatib bo'lmaydi.

Muallif uchun topshiriq: [AUTHOR.md](AUTHOR.md). Kod muallifi (Claude, Codex) savollarni yurishdan
oldin ham, keyin ham o'qimaydi.

### Saqlash bo'yicha tuzatish (2026-12-23, to'plam yozilishidan oldin)

Muallif Gemini modeli bo'lib, uni ZeD ruxsati bilan noutbukdagi Claude sessiyasi Google'ning Antigravity CLI (`agy`)
dasturida ishga tushiradi: Gemini CLI bu hisobda endi ishlamaydi. Model nomi ochiq ko'rsatiladi va yurish yozuvida
qoladi, chunki `agy` da Claude modellari ham bor. Gemini alohida papkada ishlaydi, unda faqat `AUTHOR.md` va SCHEMA nusxasi
bor, buyruq bajarishga ruxsati yo'q. Uning ekranga chiqargan matni saqlanmaydi, `agy` saqlagan suhbat o'chiriladi. Claude faqat
`--check` natijasini, fayl nomlarini va uchta xeshni ko'radi. To'plam repodan tashqarida, noutbukdagi yopiq papkada
turadi, shuning uchun AUTHOR.md dagi «faqat fleshkada» qoidasi kengaytirildi.

**Cheklov.** Papka noutbukdagi Claude sessiyasi uchun texnik jihatdan yopilmagan: uni o'qimaslik qoida bilan ta'minlanadi.

## Tartib

1. Sardor tuzatishlari `main` ga qo'shiladi va dev o'lchovlari tugaydi.
2. Muallif to'plamni yozadi, `--check` bilan formatini tekshiradi va uchta xeshni beradi.
3. Xeshlar `HASHES.txt` ga alohida commit bilan yoziladi: commit qilinmagan ro'yxat bilan yurish boshlanmaydi. Shundan keyin kod, prompt, qoidalar va model
   o'zgarmaydi.
4. Yopiq yurish bir marta bajariladi:

~~~sh
cd backend
uv run python -m app.assistant eval-learning --set v4 \
  --set-dir /tmp/lv4 --users viewer=eval_viewer,operator=eval_operator \
  --out /tmp/lv4-results
~~~

Natija O'TDI yoki O'TMADI bo'lishidan qat'i nazar `runs/closed-1/` ga yoziladi.
