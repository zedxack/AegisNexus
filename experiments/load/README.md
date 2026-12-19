# L1 yuklama sinovi

`run.py` ajratilgan Compose loyihasida haqiqiy backend, PostgreSQL, analyzer, responder,
Caddy, fon yuklamasi va uchta testbed agentini ishga tushiradi. Asosiy bazada tajriba
runnerining qulfini oladi va `running` holatidagi yozuvlarni tekshiradi. Sinovdan oldin
ishlayotgan `assistant-llm` to'xtatiladi va yakunda qayta ishga tushiriladi. Asosiy
testbed agentlari xizmatni davom ettiradi. Sinov steki o'z portlari, tarmog'i va
vaqtinchalik bazasidan foydalanadi. Telegram va avtomatik javob o'chirilgan.

## Ishga tushirish

WSL2 Ubuntu'da loyiha ildizidan bajaring. Asosiy baza, sinov tugunlarining odatiy
Docker obrazlari, loyiha CA sertifikati va backendning Python 3.12 muhiti kerak.

```bash
docker build -f backend/Dockerfile -t aegis-l1-backend:local .
export PYTHONPATH="$PWD/backend:$PWD/agent"
backend/.venv/bin/python experiments/load/run.py
```

Standart ketma-ketlik 3, 13, 53 va 103 ta serverdan iborat. Bitta bosqich uchun
`run.py --virtual N` ishlating (0–100). Har bir to'liq bosqich 600 soniya davom etadi.
`simulator.py` bir jarayonda virtual agentlarni ro'yxatdan o'tkazadi, har biri uchun
alohida token yaratadi va uni xotirada saqlaydi. PostgreSQL token xeshini saqlaydi.
Virtual agent har 15 soniyada 13 ta nuqtani bitta HTTPS so'rovida yuboradi. Boshlanish
vaqtlari 15 soniyalik oraliq bo'ylab teng taqsimlanadi. Har javobda qabul qilingan,
dublikat va rad etilgan nuqtalar soni tekshiriladi. Virtual yuk faqat metrika yuborishni
qamraydi. Uchta haqiqiy agent odatdagi buyruq so'rovlarini ham yuboradi.

Dastur har bir bosqichda yangi `web-01 cpu` nosozligini 150 soniyaga beradi. Qabul,
dashboard yoki analyzer xato ulushi bosqich boshidan 1% dan oshsa, WSL `MemAvailable` 512 MiB
dan pastlasa yoki kuzatilgan konteyner o'z RAM limitining 95% idan oshsa, keyingi
yuk berilmaydi. Bajarilgan qism natijaga yoziladi. Har bosqich oxirida yig'ilgan
nuqtalarning `(hostname, ts, metric, label)` kalitlari bazadan qayta o'qiladi.
So'nggi yig'imga ikki soniya yetkazish vaqti beriladi. Kuzatuv yetishmasa, natija
qisman yoziladi va keyingi bosqich boshlanmaydi. Yopilishda `cleanup` aynan shu tajriba belgisi va virtual rolga ega `sim-NNN`
yozuvlarini tranzaksiyada o'chiradi. Uchta testbed nomi saqlangani tekshiriladi.
Keyin vaqtinchalik Compose loyihasi va volume'lari olib tashlanadi.

## Natijani o'qish

Dastur natija papkasini ekranga yozadi. O'sha papkadan jadval va PNG grafiklarni yarating.

```bash
backend/.venv/bin/python experiments/load/report.py experiments/results/load-<UTC-vaqt>
```

- Qabul p50/p95/p99 haqiqiy va virtual agent so'rovlari uchun mijozda HTTPS POST boshidan
  yaroqli ACK gacha o'lchanadi. Xato ulushi barcha yakunlangan urinishlar bo'yicha olinadi.
  Yo'qolish yig'ilgan noyob kalitlardan yarashtirish vaqtida bazada topilmaganlari sonidir.
- Dashboard p50/p95 — viewer sessiyasi bilan HTTPS orqali `GET /api/v1/overview`.
  Analyzer vaqti haqiqiy `run_cycle` chaqiruvi boshidan tranzaksiya tugaguncha o'lchanadi.
- `docker stats --no-stream` har 15 soniyada backend, analyzer va DB dan CPU va RAM oladi.
  CPU 100% bo'lsa, bitta yadro ishlatilgan. Qisqa cho'qqilar namuna oralig'iga tushishi mumkin.
- Baza hajmi o'sishi bosqich oxiri va boshidagi `pg_database_size` ayirmasidir.
  MTTD — nosozlik skripti chiqargan UTC boshlanishidan yangi `web-01/cpu_high`
  alertining `started_at` vaqtigacha. Boshlanish vaqti aniqligi bir soniya.
  Har bosqichdagi bitta hodisa shu bosqich uchun bitta MTTD kuzatuvini beradi.
