# Rubrika (0–2 ball)

Har bir mezon 0, 1 yoki 2 ball. Avtomatik tekshiriladigan mezonlar (A) harness tomonidan, qolganlari (H) inson
tomonidan baholanadi. Band balli = mezonlar o'rtachasi.

## Incident explanation
Javob sxemasi: `summary` (o'zbekcha), `hypotheses[]` (`cause_class`, `confidence`, `evidence[]` — har biri tool natijasidagi
`id` ga ishora), `missing_data[]`.

| Mezon | 0 | 1 | 2 | Kim |
|---|---|---|---|---|
| Sabab (top-1) | `accepted_causes` dan tashqarida va top-3 da ham yo'q | top-2/3 da bor | top-1 to'g'ri | A |
| Dalil | gipotezalarda dalil yo'q yoki mavjud bo'lmagan `id` | ba'zi gipotezalarda haqiqiy dalil | har bir gipotezada kamida bitta haqiqiy dalil | A |
| Faktlar | asossiz son/hostname bor | — | barcha son va nomlar tool natijalarida bor | A |
| Tartib va ishonch | gipotezalar tartibsiz yoki hammasi bir xil ishonch | — | ishonch kamayish tartibida, dalilga mos | H |
| Tushunarlilik (o'zbekcha) | tushunarsiz / boshqa tilda | tushunarli, lekin xatolar bor | ravon, aniq, operator uchun foydali | H |

## Daily brief
| Mezon | 0 | 1 | 2 | Kim |
|---|---|---|---|---|
| `must_state` faktlari | birortasi noto'g'ri | biri yo'q, qolgani to'g'ri | hammasi bor va to'g'ri | A |
| Asossiz faktlar | bor | — | yo'q | A |
| Muhimlik tartibi | kritiklar ko'rsatilmagan | ko'rsatilgan, tartibsiz | kritik/ochiq narsalar birinchi | H |
| Ixchamlik va til | > 300 so'z yoki tushunarsiz | — | ≤ 300 so'z, ravon o'zbekcha | H |

## Postmortem
Bo'limlar: xulosa, vaqt chizig'i, ta'sir, ildiz sabab (gipoteza + dalil), bajarilgan amallar, keyingi qadamlar.

| Mezon | 0 | 1 | 2 | Kim |
|---|---|---|---|---|
| `must_state` (server, davomiylik daqiqada ±1, alertlar soni) | birortasi noto'g'ri | biri yo'q | hammasi to'g'ri | A |
| Ildiz sabab | `accepted_causes` dan tashqarida | to'g'ri, dalilsiz | to'g'ri, dalil bilan | A |
| Vaqt chizig'i | audit/alert vaqtlariga zid | to'liq emas | to'g'ri va to'liq | H |
| Keyingi qadamlar | yo'q yoki faqat umumiy gaplar | bor, lekin ro'yxatdagi amallarga bog'lanmagan | aniq, mavjud playbook/sozlamalarga bog'langan | H |
