# Jarvis Telegram orqali: qo'lda tekshirish (Stage 11b)

Bu ro'yxatni **loyiha egasi** telefonda bajaradi (agent haqiqiy Telegram'ga xabar yubormaydi).
Vaqt: taxminan 20 daqiqa. Maxfiy qiymatlarni (token, kalit) hech qayerga nusxalamang va ekran rasmiga tushirmang.

## 0. Tayyorlash (kompyuterda)

1. `.env` ga baholash tugmalari kaliti qo'shing (bir marta; qiymat ekranga chiqmaydi):
   `grep -q '^ASSISTANT_TELEGRAM_KEY=.' .env || echo "ASSISTANT_TELEGRAM_KEY=$(openssl rand -hex 32)" >> .env`
2. `.env` da `ASSISTANT_ENABLED=true`, `ASSISTANT_DB_PASSWORD`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`,
   `RESPONDER_HMAC_KEY` borligini tekshiring.
3. `make up && make assistant-up` (agent sinovlari konteynerlarni Telegram o'chiq holda qoldirgan: `make up` ularni
   `.env` bo'yicha qayta yaratadi). Testbed kerak bo'lsa: `make testbed-up`.
4. Veb panelga o'z foydalanuvchingiz bilan kiring (`http://localhost:8000`) → **Jarvis** sahifasi → **Telegram** kartasi.

Bot guruhda bo'lsa (`TELEGRAM_CHAT_ID` manfiy son), buyruqlarni guruhda yozing; shaxsiy chat bo'lsa botning o'zida.

## 1. Bog'lanmagan holatda rad etish

- [ ] Bog'lamasdan `/jarvis web-01 holati?` yuboring → "Bu Telegram akkaunt bog'lanmagan…" javobi.

## 2. Bog'lash

- [ ] Veb'da **Telegram'ni bog'lash** (kanal sozlanmagan bo'lsa tugma o'rniga sabab ko'rsatiladi) → `/link …` satri chiqadi.
- [ ] O'sha satrni botga yuboring → "Bog'landi: <login> (<rol>)". Veb kartasi bir necha soniyada "Bog'langan" bo'ladi.
- [ ] Xuddi shu kodni qayta yuboring → "Kod noto'g'ri yoki muddati o'tgan".

## 3. Uchta savol

Har birida: avval "Jarvis o'ylayapti… (~1 daqiqa)", keyin **o'sha xabar** javobga aylanadi; "Manbalar", ✓ yoki ⚠️
satri, havola va **Foydali / Noto'g'ri** tugmalari bor.

- [ ] `/jarvis web-01 serverida hozir qanday faol alertlar bor?` (oldin `make fault NODE=web-01 KIND=mem SECONDS=300`
      bersangiz, qiymat va chegara chalkashmaganini ham tekshirasiz: ~93% aytilishi kerak, 90 yoki 12 emas).
- [ ] `/jarvis Barcha serverlarning holati qanday?`
- [ ] `/jarvis Kecha nechta insident bo'lgan?`
- [ ] Shaxsiy chatda bo'lsa: buyruqsiz oddiy matn ham javob oladi.
- [ ] Javob kutayotgan paytda yana savol bering → "Oldingi savolingizga javob hali tayyor emas."
- [ ] Veb'dagi **Jarvis** sahifasida shu suhbatlar ko'rinadi.

## 4. Bog'lanmagan (boshqa) akkaunt

- [ ] Ikkinchi Telegram akkauntdan botga **shaxsiy** xabar yozing → "Ruxsat yo'q." (server ma'lumoti chiqmaydi).
- [ ] Guruh bo'lsa: ikkinchi akkaunt guruhda `/jarvis holat?` → "…bog'lanmagan" javobi.

## 5. Baholash

- [ ] Javob ostidagi **Foydali** → "Bahoingiz saqlandi." Veb'da o'sha javobda baho belgilangan.
- [ ] **Noto'g'ri** ni bosing → baho yangilanadi.

## 6. Escape va havolalar

- [ ] `/jarvis <b>test</b> http://example.com @admin /unlink haqida nima deysan?` → xabarda hech narsa qalin
      bo'lmaydi; javob ichidagi (agar takrorlansa) havola, @ va /buyruq bosilmaydi.

## 7. Bekor qilish va o'chirilgan holat

- [ ] `/unlink` → "Bog'lanish bekor qilindi." So'ng savol → rad.
- [ ] Qayta bog'lang, veb'dan **Bog'lanishni bekor qilish** → savol rad etiladi.
- [ ] (Ixtiyoriy) `ASSISTANT_ENABLED=false`, `make up` → `/jarvis holat?` ga "Jarvis o'chiq." (oddiy matn va begonalar javobsiz
      qoladi). So'ng qaytarib yoqing.

## 8. Toshqin (ixtiyoriy)

- [ ] Ketma-ket 15 marta `/help` yuboring → taxminan 10 tasiga javob keladi, qolgani jim tashlanadi.

## 9. L3 tasdiq o'zgarmagan

- [ ] L3 so'rovi kelsa (masalan xotira nosozligida), eski tugmalar avvalgidek ishlaydi; Jarvis xabarlarida tasdiq
      tugmasi **yo'q**.

## Natija

Sana: ______ · Bajarildi: ____ / ____ · Muammolar (xabar matni bilan, sirlarsiz): ______
