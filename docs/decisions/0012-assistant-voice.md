# ADR 0012 — Jarvis uchun ovoz (oflayn nutq) va Alloma modeli bo'yicha qaror (Stage 12c)

- Holat: **qabul qilingan** (2026-12-23, foydalanuvchi qarori: "ovozi va modelini sinab, qo'shamiz")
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
| Model | Ovoz STT v1 220M (`ali10x/ovoz-stt-v1-220m`, int8 ONNX, 234,6 MB) | Gapiring Nano (`ziyodev/ovoz-tts`, ONNX, 30,7 MB) |
| Litsenziya | Apache-2.0 | CC BY 4.0: muallif ko'rsatiladi ("Gapiring Nano, Gapi, gapi.uz") |
| Qadash | reviziya + sha256, `voice/models.lock` | shu fayl |

**Muqobillar.** Brauzerning o'z nutq API'si (Web Speech) audioni brauzer ishlab chiqaruvchisining serveriga yuborishi mumkin, bu
oflayn talabga zid. Bulut xizmatlari ham shu sababli ko'rilmadi. Whisper oilasi sinalmagan.

**Tuzilishi.** `voice/` da kichik FastAPI xizmati (`onnxruntime`, 4 oqim) bor. U `assistant-voice` nomi bilan alohida `voice` compose
profilida, o'zining `voice` tarmog'ida (`internal`) ishlaydi. Bu tarmoqda undan boshqa faqat backend bor. Modellar `:ro` ulanadi, konteyner root'siz va read-only.

## 4. Qoidalar
1. **Nutq hech qachon o'zi savol bermaydi.** Tanilgan matn savol maydoniga tushadi, foydalanuvchi uni ko'radi, tuzatadi va o'zi
   yuboradi. Sabab: modelda taxminan har oltinchi-yettinchi so'z xato (§5), server nomi yoki amal faqat ovozga tayanmasligi kerak.
2. **Faqat saqlangan javob o'qiladi.** Brauzer javob id'sini yuboradi, matn yubormaydi. Shuning uchun xizmat ixtiyoriy matnni
   ovozga aylantiruvchi vosita bo'lib qolmaydi. Boshqa odamning javobi `404` (admin uchun ham).
3. **Audio saqlanmaydi.** Matn ham, audio ham log yoki auditga yozilmaydi: auditda davomiylik, vaqt va belgilar soni bor.
4. **Ikki qavatli yoqish.** `ASSISTANT_VOICE_ENABLED=false` standart. Xizmat javob bermasa, sahifada tugmalar ko'rinmaydi.
5. **Server nomlari.** Kod aytilgan nomni ro'yxatdagi nomga aylantiradi ("veb nol birda" → "web-01 da"), faqat u aynan bitta serverga
   mos kelsa va undan keyin yana son kelmasa ("veb o'n ikki" web-10 emas, "veb bir necha marta" web-01 emas). "Baza serveri" kabi iboralar
   taxmin qilinmaydi.
6. **Mikrofon.** `Permissions-Policy: microphone=(self)`, ruxsatni brauzer so'raydi. Yozuv 29 soniyada to'xtaydi.
7. Eksperiment vaqtida ovoz ham yordamchi bilan birga to'xtaydi (`503`).

## 5. O'lchov (i5-6200U, 4 oqim, Qwen yuklangan, bo'sh turgan holatda)
| Ko'rsatkich | Natija |
|---|---:|
| FLEURS uz, 100 yozuv, 1134 s: so'z xatosi (WER) / belgi xatosi (CER), normallashtirilgan | 16,8 % / 5,5 % |
| shundan raqamsiz 81 yozuv | 11,8 % / 2,5 % |
| Operatorning 10 ta savol yozuvi | 14,0 % / 4,2 % (5 tasi aynan) |
| Tanish vaqti, 1 s audio uchun | 0,109 s |
| O'qib berish, 12 javob: mediana / eng uzuni (12,9 s nutq) | 0,28 s / 0,68 s |
| Xizmatning ishga tushishi / xotirasi (cho'qqi) | 2,6 s / 490 MB (666 MB) |

## 6. Oqibatlar va cheklovlar
- Yozib bo'lingan savol bu noutbukda yarim soniya atrofida matnga aylanadi. Jarvis javobining o'zi avvalgidek sekin (mediana 68,2 s).
- WER kichik namunada o'lchangan. FLEURS'dan tanlangan 100 yozuvning hammasi ayol ovozi deb belgilangan. Operator yozuvlari bitta odamniki.
  FLEURS model o'quv ma'lumotiga kirgan-kirmagani noma'lum.
- Qwen javob yozayotgan paytdagi nutq tezligi o'lchanmagan.
- O'qish ovozining tabiiyligi faqat tinglab baholanadi, unga son berilmagan.
- Ishga tushirish: `make voice-models` (bir marta), `make voice-up`, `.env` da `ASSISTANT_VOICE_ENABLED=true`, `make up`.
