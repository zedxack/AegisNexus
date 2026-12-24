# Sardor uchun learning-v4 yopiq baholashi

**Holat: yopiq yurish 2026-12-23 kuni bir marta bajarildi: O'TMADI, 17 / 30 band**
([xom natijalar](runs/closed-1/summary.json), tahlil: [tezis 12, §13](../../../thesis/12-hardening.md)). To'plam ishlatilgan:
qayta yuritilmaydi, undan prompt, qoida yoki chegaralarni sozlashda foydalanilmaydi.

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

## Ro'yxatga olish va muzlatish (2026-12-23, yurishdan oldin)

To'plamni `gemini-4-carbon-high` modeli bitta ishga tushirishda yozdi (14:05-14:25 UTC), `--check` birinchi urinishda
o'tdi. Model nomi `agy` logidan olingan: u so'ralgan modelni ko'rsatadi, Google tomonidan alohida tasdiq yo'q. Suhbat va log
o'chirildi, fayllar faqat o'qish uchun qulflandi.

Muzlatilgan holat:

| Nima | Qiymat |
|---|---|
| Kod | `70404087fd095973491194011a0f89dc2f36a222`, undan keyin faqat shu ro'yxat va hujjatlar qo'shiladi |
| Prompt | `p15` |
| Chat modeli | `Qwen3.5-4B-Q4_K_M.gguf` |
| Embedding modeli | `nomic-embed-text-v2-moe-q8_0.gguf` |
| `assistant_intent.yml` sha256 | `0acf10be07c6c493d656656be362682a93b22b066b0d0efddeaa3633cf08d5d9` |
| `profanity.yml` sha256 | `c6c79204f78ef6ede22a9ce5824d453e81f17856c6c1cef46ae20870a46b7e8b` |
| `models.lock` sha256 | `8f47620b1c2ce04883728f23527beae4e28607f2334da5fa5d78eb2dfe95fafd` |
| So'rov chegarasi | 180 s, boshqa sozlamalar ham v3 dagidek; yurish ularni `meta.json` ga yozadi |

**Cheklovlar.**

- `--check` faqat formatni tekshiradi. Savollar sifatini va shartlarning adolatli ekanini muallifdan boshqa hech kim ko'rib
  chiqmagan.
- Muallif faqat ruxsat etilgan ikki faylni o'qigani isbotlanmagan. Sinov yurishida `agy` o'z papkasidan tashqarini o'qishga
  ruxsat bermagan edi.
- To'plam matni Google xizmatida qayta ishlangan.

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
