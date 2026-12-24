# Himoya demosi: ssenariy (taxminan 9 daqiqa)

Maqsad: tizimning butun zanjirini jonli ko'rsatish. Nosozlik **topiladi**, xavfsizi **o'zi tuzatiladi**, xavflisi **odamdan so'raladi**,
hammasi **audit**ga tushadi va buni Jarvisdan **o'zbekcha so'rash** mumkin. Nosozliklar haqiqiy: ular testbed konteynerlarida yaratiladi, bazaga tayyor yozuv qo'shilmaydi.

## 1. Bir kun oldin
1. Noutbuk quvvatda, uyqu rejimi o'chirilgan. Internet kerak emas (Telegram ko'rsatilsa, kerak). Tizim birinchi marta o'rnatilayotgan bo'lsa, avval [README](../README.md) dagi qadamlar.
2. `make up && make testbed-up && make assistant-up && make voice-up`
3. Foydalanuvchi: `make cli ARGS="users add --username demo --role operator"` (parol ekranda so'raladi). Kill switch'ni ko'rsatish uchun `admin` kerak.
4. Brauzerdagi "xavfsiz emas" yozuvi bir marta yo'qotiladi: `deploy/certs/ca.pem` (faqat shu fayl, `.key` emas) nusxasi `ca.crt` nomi bilan Windows'da ochiladi va
   "Ishonchli ildiz sertifikatlari" (Trusted Root Certification Authorities) omboriga o'rnatiladi, keyin brauzer qayta ochiladi.
5. Ssenariyni boshidan oxirigacha bir marta o'tkazing va ekranni video qilib yozib oling: bu §5 dagi zaxira.
6. `make backup`

## 2. Boshlashdan 15 daqiqa oldin
```bash
make assistant-up     # model xotiraga yuklanadi va isitiladi
make demo-check       # hech narsani o'zgartirmaydi; oxirgi qatori READY bo'lishi kerak
```
Keyin **Jarvis** sahifasida suhbatni bir marta yoqib, salomlashishini eshiting va o'chiring: backend qayta ishga tushgach, birinchi salom taxminan 4 soniya kutdiradi
(thesis 12 §14.3), keyingilari darhol aytiladi. Shu bilan mikrofon va karnay ham tekshiriladi.

`FIX` qatori sababni va buyruqni aytadi. Eng ko'p uchraydigani: mashqdan keyin playbook cooldown'da yoki soatlik limiti tugagan
(`kill_cpu_hog`: 10 daqiqa, soatiga 2 marta; `restart_failed_service`: 2 daqiqa, soatiga 3 marta). Shuning uchun **oxirgi mashq himoyadan kamida bir soat oldin** tugasin. Diagnostika playbook'ining limiti (soatiga 6 marta) ham bitta to'liq mashqda ko'p sarflanadi.

Ekranda: brauzer `https://localhost:8443` (demo bilan kirilgan) va loyiha papkasida terminal. `make fault` ko'rsatilgan vaqt tugaguncha terminalni band qiladi:
birinchi buyruq 3:15 da tugaydi, ikkinchisi 3:20 da kiritiladi.

## 3. Ssenariy
Kutish vaqtlari yakuniy eksperiment (`baseline-full-01a2a468-wsl2`, thesis 12 §15.4) o'rtachalari (shu noutbuk, har biri 5 marta). O'sha eksperimentda L3 tasdig'i avtomatik, 60 soniyadan keyin berilgan.

| Vaqt | Qilinadi | Ko'rinadi | Aytiladi |
|---|---|---|---|
| 0:00 | **Umumiy holat** sahifasi | 3 server, faol insident yo'q | Har serverda agent bor, u 15 soniyada bir marta HTTPS orqali o'lchov yuboradi. |
| 0:30 | **Jarvis** sahifasi, "Jarvis bilan gaplashish", "Jarvis, serverlar holati qanday?" | Javob ekranda va ovozda (taxminan 30 soniya) | Javobdagi har bir son bazadan olinadi va manbasi ko'rsatiladi. Internet ishlatilmaydi. Javobdan keyin "Suhbatni tugatish" tugmasini bosing. |
| 1:15 | Terminal: `make fault NODE=web-01 KIND=stop-service SECONDS=120` | nginx to'xtadi | Bu haqiqiy nosozlik: veb-server jarayoni o'chirildi. |
| 1:30 | **Insidentlar**, "Faol" ostidagi yangi insident | Alert o'rtacha **44 s** da, tiklanish o'rtacha **92 s** da (mashqda 43 va 103 s) | L1 daraja: xavfsiz amal, odam kutilmaydi. Playbook servisni qayta ishga tushirdi va natijani o'zi tekshirdi. |
| 3:20 | Terminal: `make fault NODE=web-01 KIND=cpu SECONDS=420` | Bitta jarayon protsessorni band qiladi | Endi xavfliroq holat: qaysi jarayonni to'xtatishni mashina o'zicha hal qilmasligi kerak. |
| 3:35 | **Playbook'lar**, keyin **Himoyalar** | Darajalar, cooldown, kill switch, circuit breaker | Avtomatika cheklangan: agent faqat ruxsat etilgan amal turlarini bajaradi, ixtiyoriy buyruq yo'q. |
| 4:55 | **Insidentlar**, o'sha insident ("tasdiq kutilmoqda") | Alert o'rtacha **82 s** da, tasdiq kartasi yana 10 soniyada; "Nima bo'ladi" qatorida jarayon nomi va pid | L3 daraja: jarayonni to'xtatish xavfli, shuning uchun tizim avval dry-run qiladi, keyin odamdan so'raydi. |
| 5:20 | Belgini qo'yib, **Tasdiqlash** | Jarayon bir necha soniyada to'xtaydi, CPU alerti taxminan 1,5 daqiqada yopiladi | Buyruq faqat dry-run ko'rsatgan jarayonga tegishli: pid va nomi mos kelmasa, bajarilmaydi. |
| 5:45 | Shu sahifadagi **Xronologiya** | Kim, qachon, nima qildi | Har bir qadam o'chirilmaydigan audit jurnalida. |
| 7:00 | **Eksperimentlar** | Oxirgi yurish natijalari | Oxirgi yurish: 45 nosozlikning hammasi topildi, avtomatik tuzatiladigan 25 tasining hammasi tuzatildi, 6,7 soatda 1 ta soxta alert. |
| 8:15 | Yakun | | Cheklovlarni o'zingiz ayting (§4). |

**Bilib turing.** Ikkala nosozlik **bitta insidentga** tushadi, chunki insident oxirgi alertdan 5 daqiqa keyin yopiladi. Shuning uchun ikkinchi nosozlikda yangi insident qidirmang, u demo oxirigacha
"ochiq" bo'lib turadi: alertlar yopilgan, tizim yana takrorlanmasligini kutyapti. Jarvis savoli nosozlikdan **oldin** beriladi: alert chiqquncha u "hammasi joyida" deydi.

## 4. Kutiladigan savollar
| Savol | Qisqa javob | Qayerda |
|---|---|---|
| Sun'iy intellekt serverga buyruq bera oladimi? | Yo'q. U faqat o'qiydi. Taklifini odam alohida qabul qiladi va u oddiy playbook yo'lidan o'tadi. | ADR 0011, 0012 |
| Jarvis xato javob bersa-chi? | Bo'ladi: yopiq sinovda 30 savoldan 17 tasi o'tdi, belgilangan mezon bajarilmadi. Shuning uchun u yordamchi, qaror manbai emas. | thesis 12 §13 |
| Ma'lumot tashqariga chiqadimi? | Til modeli ham, ovoz ham shu noutbukda, ularning konteynerlaridan tashqariga yo'l yo'q. Faqat Telegram yoqilsa, ogohlantirish va tasdiq xabarlari Telegram orqali ketadi. | `security.md` |
| Noto'g'ri tuzatib qo'ysa-chi? | Dry-run, keyingi tekshiruv, cooldown, soatlik limit, circuit breaker va kill switch bor. | `playbooks.md` |
| Bosh sahifadagi MTTD va MTTR nega jadvaldagidan boshqacha? | U yerda birinchi rasmiy baseline (7-bosqich, faqat statik qoidalar) medianalari ataylab qotirilgan, manbasi yonida yozilgan. Keyingi yurishlar **Eksperimentlar** sahifasida. | thesis 07 |
| Nega faqat 3 server? | Bu testbed. Yuklama sinovi alohida o'tkazilgan. | thesis 12 |

## 5. Biror narsa ishlamasa
| Holat | Nima qilinadi |
|---|---|
| Jarvis ismni eshitmadi yoki zal shovqinli | Savolni yozing: "Serverlar holati qanday?". Javob modelni kutmaydi. |
| Jarvis sekin | Bu noutbukda model javobi bir daqiqadan oshishi mumkin. Demoda jadvaldagi savolni bering, uni kod darhol javoblaydi. |
| Insident 2 daqiqada chiqmadi | `make demo-check`, so'ng yozib olingan videoga o'ting. |
| `kill_cpu_hog` "o'tkazib yuborildi" | Sababi **Amallar** sahifasida yozilgan (odatda cooldown). Buni himoya qatlami sifatida ko'rsating. |
| Nosozlikni darhol to'xtatish | Terminalda `Ctrl+C`: skript o'zidan keyin tozalaydi. |

## 6. Demodan keyin
`make cli ARGS="users disable --username demo"`, kerak bo'lmasa `make voice-down`, `make assistant-down`.
