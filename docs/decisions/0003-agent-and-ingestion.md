# ADR 0003: Agent va metrikalarni qabul qilish

- Holat: qabul qilingan
- Sana: 2026-11-29

## Qarorlar

### 1. Push modeli
Agent backendga o'zi yuboradi (`POST /api/v1/ingest/metrics`); backend agentga ulanmaydi.
Sabab: serverlar NAT/firewall ortida bo'lishi mumkin, kirish portlari ochilmaydi, agentga
hujum yuzasi yo'q. Kamchilik: backend ishlamasa agent buferlashi kerak (pastga qarang).

### 2. Token: tasodifiy 32 bayt, bazada faqat SHA-256 hash
Token `secrets.token_urlsafe(32)`, CLI orqali bir marta ko'rsatiladi. Bazada faqat
`sha256(token)` saqlanadi (`servers.agent_token_hash`, UNIQUE indeks). Token yuqori entropiyali
(256 bit), shuning uchun parol kabi sekin hash (bcrypt/argon2) shart emas — tezkor SHA-256
yetarli va har bir so'rovda qo'shimcha yuk bermaydi. Qidiruv hash bo'yicha indeksdan,
so'ng `hmac.compare_digest` bilan doimiy-vaqtli taqqoslash. Token almashtirish (`rotate-token`)
eskisini darhol bekor qiladi. Token loglarga, auditga, repr'ga tushmaydi.
Nofaol server yoki `hostname` mos kelmasa — 403; noto'g'ri/yo'q token — 401.

### 3. Metrika katalogi
Backendda kodda belgilangan katalog (`app/core/metric_catalog.py`: nom, birlik, tavsif).
Noma'lum metrika — 422. Agent o'z nomlar ro'yxatiga ega; backend testi ikkalasi aynan
bir xilligini tekshiradi. Qiymat chekli bo'lishi shart (NaN/Inf — 422), bir paketda ≤ 1000 namuna.

### 4. Vaqtni normallashtirish
- `ts > now + 120 s` yoki `24 soatdan eski` namuna rad etiladi. **Stage 3 da o'zgardi (ADR 0004 §7):**
  endi butun paket emas, faqat shu namunalar tashlanadi, to'g'rilari saqlanadi, javobda
  `rejected` / `rejected_reasons`. (Dastlab butun paket 422 edi.)
- `skew = now − sent_at` javobda qaytariladi; `|skew| > 30 s` bo'lsa `skew_warning: true`.
  Vaqt tamg'alari **jimgina siljitilmaydi** (agent soati noto'g'ri bo'lsa, buni ko'rish kerak,
  yashirish emas). `sent_at` har bir yuborish urinishida yangidan qo'yiladi.
- Vaqt zonasiz (naive) `ts` rad etiladi.

### 5. Idempotentlik va bufer
Namunalar `ON CONFLICT DO NOTHING` bilan yoziladi (PK = server, metric, label, ts), javobda
`accepted` va `duplicates`. Agent backend yetib bo'lmaganda paketlarni xotirada (≤ 1 soat)
saqlaydi va eksponensial backoff + jitter bilan qayta yuboradi; dublikatlar zararsiz.
Har paket uchun audit yozilmaydi (shovqin); faqat holat o'tishlari (online↔offline) yoziladi.

### 6. Konteyner ichida cgroup v2 metrikalari
Konteynerda psutil host CPU/RAM'ini qaytaradi — izolyatsiyani buzadi (3 ta testbed
konteynerida bir xil qiymat). Shuning uchun konteyner aniqlansa: CPU — `cpu.stat`
`usage_usec` farqi / (vaqt × `cpu.max` kvotasi), RAM — (`memory.current` − `inactive_file`) /
`memory.max`. Host'da psutil. Manba ishga tushganda logga yoziladi. `cpu.load1` konteynerda
yuborilmaydi (host bo'yicha bo'lgani uchun chalg'itadi).

### 7. Maintenance loop
Bitta asyncio vazifa (FastAPI lifespan): soatiga `ensure_partitions` (bugun−1 … +3 kun),
kuniga `drop_old_partitions`, har 15 s da offline tekshiruvi (`last_seen_at` > 60 s →
`offline`, audit yozuvi bilan; ingest `offline → online` ni ham auditga yozadi).
Xatolar loglanadi, ilovani o'ldirmaydi. Celery/APScheduler ishlatilmaydi (bitta jarayon,
bitta backend nusxasi uchun ortiqcha). Kamchilik: backend bir nechta nusxada ishlasa, ishlar
takrorlanadi (idempotent, lekin ikki marta audit yozilishi mumkin) — ko'p nusxa kerak bo'lsa,
advisory lock qo'shiladi.

## Oqibatlar
- (+) Oddiy, tekshiriladigan oqim; agentda kirish porti yo'q; qayta yuborish xavfsiz.
- (−) Agent buferi xotirada: agent qayta ishga tushsa, yuborilmagan ma'lumot yo'qoladi.
- (−) `servers.status='maintenance'` ingest tomonidan `online` ga o'zgartirilmaydi (ataylab).
