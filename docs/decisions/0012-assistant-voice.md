# ADR 0012 — Jarvis uchun ovoz (oflayn nutq) va Alloma modeli bo'yicha qaror (Stage 12c)

- Holat: **qabul qilingan** (2026-12-23, foydalanuvchi qarori: "ovozi va modelini sinab, qo'shamiz"); shu kuni o'zgartirilgan: erkak ovoz va suhbat rejimi (§3.1)
- Bog'liq: ADR 0010 (rollar, CSRF, CSP), ADR 0011 (yordamchi). O'lchovlar: `docs/thesis/12-hardening.md` §14.

## 1. Muammo
Foydalanuvchining alohida shaxsiy dasturida ikki narsa bor edi: o'zbekcha Alloma-3B modeli va oflayn o'zbekcha ovoz. Savol:
ulardan qaysi biri AegisNexus yordamchisiga foyda beradi? O'sha dasturning o'zi ko'chirilmaydi: unda serverlar,
alertlar, rollar va audit yo'q, litsenziyasi ham ko'rsatilmagan. Faqat ochiq modellar alohida sinaldi.

## 2. Alloma-3B: olinmadi
`uzlm/alloma-3B-Instruct` (Q4_K_M, litsenziya: Llama 3.2) ochiq `live-dev` to'plamida 45 savoldan **22** tasidan o'tdi, amaldagi
Qwen3.5-4B esa **44** tasidan. Birinchi 28 savoldan 12 tasi o'tgani uchun oldindan qo'yilgan 15 chegarasi bajarilmadi va
qolgan dev to'plamlar yuritilmadi. O'tgan 22 tadan 17 tasini kod yozgan javoblar tashkil qiladi. Model o'zi yozgan jonli
javoblarda buzilgan qadamlar, o'ylab topilgan sana va serverlar uchradi. **Qaror: Qwen3.5-4B qoladi.**

Bu Allomaning umumiy bahosi emas: promptlar, qadam formati va qoidalar Qwen bilan sozlangan.

## 3. Ovoz: ixtiyoriy xizmat sifatida qo'shildi
| | Nutqni tanish (STT) | O'qib berish (TTS) |
|---|---|---|
| Model | Ovoz STT v1 220M (`ali10x/ovoz-stt-v1-220m`, int8 ONNX, 234,6 MB) | Gapiring Edge v2 (`islomov/gapi-uz-gapiring-v2`, int8 ONNX, 117,6 MB), erkak ovozi `m1` |
| Litsenziya | Apache-2.0 | model CC BY 4.0: muallif ko'rsatiladi (Gapi, gapi.uz; Kyutai Pocket TTS asosida); kodi MIT |
| Qadash | reviziya + sha256, `voice/models.lock` | shu fayl |

**Muqobillar.** Brauzerning o'z nutq API'si (Web Speech) audioni brauzer ishlab chiqaruvchisining serveriga yuborishi mumkin, bu
oflayn talabga zid. Bulut xizmatlari ham shu sababli ko'rilmadi. Whisper oilasi sinalmagan.

### 3.1 Nega ovoz almashtirildi
Birinchi variantda o'qish ovozi Gapiring Nano edi: tez, lekin bitta, ayol ovozli. Foydalanuvchi namunalarni tinglab rad etdi va
filmdagi Jarvis kabi ishlaydigan erkak ovozli suhbatni so'radi. Tanlov:

| Variant | Qaror |
|---|---|
| Gapiring Edge v2, `m1` | **olindi**: tayyor erkak ovozi, vazmin ohang (`assistant_formal`, `calm`), ONNX, birinchi so'zlar butun javobni kutmaydi |
| Gapiring Large v2, `m1` | olinmadi: ikki baravar sekin, xotirasi ko'proq va 12 ta qisqa namunaning 10 tasida ortiqcha yoki noto'g'ri so'z aytdi (Edge: 0; thesis 12 §14.3) |
| Lumo (`jasur`, `bekzod`) | olinmadi: faqat PyTorch vazni bor, xizmatga og'ir bog'liqlik qo'shiladi |
| Filmdagi aktyor ovozini nusxalash | **qilinmaydi**: bu haqiqiy odamning ovozi, uning roziligi yo'q |
| Tayyor "hey jarvis" uyg'otish modeli (openWakeWord) | olinmadi: inglizcha talaffuzga o'rgatilgan, litsenziyasi tijoratni taqiqlaydi; ismni o'zimizning STT ham taniydi |

"Jarvis" ohangini `voice/aegis_voice/tts.py` beradi. Avval ovoz 7 % sekinroq va shuncha past o'qiladi (`DEPTH = 0.93`), keyin bitta impuls javobi qo'llanadi: past gumburlash kesiladi, uchta yaqin aks-sado va juda past
xona dumi qo'shiladi. Energiyaning 90 % dan ko'pi birinchi 5 ms da qoladi, ya'ni so'zlar tiniqligicha turadi (testda tekshiriladi).

**Tuzilishi.** `voice/` da kichik FastAPI xizmati (`onnxruntime`; tanish 4, o'qish 2 oqim: ikki yadroli noutbukda 4 oqim o'qishni ikki baravardan ko'proq sekinlashtirdi) bor. U `assistant-voice` nomi bilan alohida `voice` compose
profilida, o'zining `voice` tarmog'ida (`internal`) ishlaydi. Bu tarmoqda undan boshqa faqat backend bor. Modellar `:ro` ulanadi, konteyner root'siz va read-only.

## 4. Qoidalar
1. **Ikki yo'l.** Mikrofon tugmasi matnni savol maydoniga yozadi, foydalanuvchi o'qiydi, tuzatadi va o'zi yuboradi. **Suhbat rejimini**
   esa foydalanuvchi alohida yoqadi: ism aytiladi, savol eshitiladi, ekranda 1,5 soniya turadi ("Bekor qilish" bilan), so'ng o'zi yuboriladi va
   javob ovoz bilan aytiladi. Javobdan keyin 8 soniya davomida navbatdagi savol ismsiz ham qabul qilinadi.
2. **Ovoz so'raydi, lekin hech narsani bajarmaydi.** Taklifni qabul qilish va L3 tasdig'i faqat qo'lda, avvalgi yo'l bilan. Sabab: modelda
   taxminan har oltinchi-yettinchi so'z xato (§5), xato tanilgan savol zararsiz, xato tanilgan amal esa yo'q.
3. **Begona gap tashlanadi.** Ismsiz aytilgan gapni backend tanib oladi va o'sha zahoti tashlaydi: u sahifaga qaytmaydi, log va auditga tushmaydi.
   Jimlik brauzerdan chiqmaydi. Yordamchi gapirayotgan yoki o'ylayotgan paytda mikrofondan yozilmaydi.
4. **Faqat saqlangan javob yoki tayyor ibora o'qiladi.** Brauzer javob id'sini yoki ibora kalitini yuboradi, matn yubormaydi. Boshqa odamning
   javobi `404` (admin uchun ham).
5. **Audio saqlanmaydi.** Matn ham, audio ham log yoki auditga yozilmaydi: auditda davomiylik, vaqt va belgilar soni bor.
6. **Ikki qavatli yoqish.** `ASSISTANT_VOICE_ENABLED=false` standart. Xizmat javob bermasa, sahifada tugmalar ko'rinmaydi.
7. **Server nomlari.** Kod aytilgan nomni ro'yxatdagi nomga aylantiradi ("veb nol birda" → "web-01 da"), faqat u aynan bitta serverga
   mos kelsa va undan keyin yana son kelmasa ("veb o'n ikki" web-10 emas, "veb bir necha marta" web-01 emas). "Baza serveri" kabi iboralar
   taxmin qilinmaydi.
8. **Tez javob.** Og'zaki ko'p so'raladigan savollar ("serverlar qanday", "ogohlantirish bormi") kod javob beradigan shaklga keltiriladi
   ("Serverlar holati qanday?"), shuning uchun modelni kutmaydi. Qolgan savollar avvalgidek modelga boradi; 2,5 soniyadan oshsa "Tekshiryapman" deyiladi.
9. **Mikrofon.** `Permissions-Policy: microphone=(self)`, ruxsatni brauzer so'raydi. Tugma yozuvi 29, suhbat bo'lagi 15 soniyada to'xtaydi.
10. Eksperiment vaqtida ovoz ham yordamchi bilan birga to'xtaydi (`503`).

## 5. O'lchov (i5-6200U, tanish 4 oqim, o'qish 2 oqim, Qwen yuklangan, bo'sh turgan holatda)
| Ko'rsatkich | Natija |
|---|---:|
| FLEURS uz, 100 yozuv, 1134 s: so'z xatosi (WER) / belgi xatosi (CER), normallashtirilgan | 16,8 % / 5,5 % |
| shundan raqamsiz 81 yozuv | 11,8 % / 2,5 % |
| Operatorning 10 ta savol yozuvi | 14,0 % / 4,2 % (5 tasi aynan) |
| Tanish vaqti, 1 s audio uchun | 0,109 s |
| O'qib berish: birinchi tovush / 15 soniyalik matnning hammasi | 0,10–0,14 s / 6,0–6,6 s |
| Suhbatda gap tugashidan javobning birinchi tovushigacha (kod javob beradigan savol, 1,5 s kutish bilan) | 3,6–3,8 s |
| Xizmatning ishga tushishi / xotira cho'qqisi | 2,9–5,4 s / 663 MB |

## 6. Oqibatlar va cheklovlar
- Yozib bo'lingan savol bu noutbukda yarim soniya atrofida matnga aylanadi. Til modeli kerak bo'lgan javobning o'zi avvalgidek sekin (mediana 68,2 s).
- WER kichik namunada o'lchangan. FLEURS'dan tanlangan 100 yozuvning hammasi ayol ovozi deb belgilangan. Operator yozuvlari bitta odamniki.
  FLEURS model o'quv ma'lumotiga kirgan-kirmagani noma'lum.
- Qwen javob yozayotganda nutqni tanish 2 baravar sekinlashadi (mediana 1,34 s o'rniga 2,66–3,01 s). Sahifa o'sha paytda eshitmaydi, "Tekshiryapman" iborasi esa
  oldindan, salomlashish paytida tayyorlanadi.
- Ism va suhbat faqat sintez qilingan ovozda sinalgan (thesis 12 §14.3): operatorning o'z ovozi va shovqinli xona o'lchanmagan.
- O'qish ovozining tabiiyligi faqat tinglab baholanadi, unga son berilmagan.
- Ishga tushirish: `make voice-models` (bir marta), `make voice-up`, `.env` da `ASSISTANT_VOICE_ENABLED=true`, `make up`.
