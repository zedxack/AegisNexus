# AegisNexus dizayn v3 — "Nazorat markazi" (A yo'nalishi)

Holat: **tanlangan** (2026-12-08, foydalanuvchi). V2 "operator stoli" (qog'oz, stiker, shtamp, teri, latun) **bekor qilinadi**.
Bu papkadagi 4 ta HTML — maket (statik, namuna ma'lumot). Ular kod uchun manba emas, ko'rinish va xatti-harakat uchun
spetsifikatsiya. Raqamlar va nomlar namuna.

| Fayl | Sahifa |
|---|---|
| `01-umumiy-holat.html` | Umumiy holat (bosh sahifa) |
| `02-server.html` | Server tafsiloti (db-01) |
| `03-insident.html` | Insident tafsiloti + L3 tasdiq paneli |
| `04-sardor.html` | Jarvis suhbati (maket avvalgi vaqtinchalik "Sardor" nomi bilan chizilgan) |

## 1. Tamoyillar
1. **Ma'lumot birinchi.** Bezak yo'q: tekstura, soya-o'yinlar, qog'oz, qo'lyozma shrift, skeuomorf elementlar yo'q.
2. **Rang = ma'no.** Yashil/sariq/qizil faqat holat uchun; ko'k — faqat interaktiv (havola, asosiy tugma, tanlangan).
   Rang yolg'iz ma'no tashimaydi: har doim matn yorlig'i ham bor ("Kritik", "ochiq").
3. **Diqqat kerak bo'lgan narsa tepada.** Kutilayotgan L3 tasdiq — sahifa tepasida banner; hech qachon pastda yashirinmaydi.
4. **Xavfli amal — ikki qadam.** L3 tasdiqlash: tekshiruv belgisi → keyin "Tasdiqlash" faollashadi. Kill switch — tasdiq oynasi bilan.
5. **Jonli, lekin tinch.** SSE yangilanishlari sakramaydi (joy oldindan ajratilgan), animatsiya ≤ 200 ms, `prefers-reduced-motion` da yo'q.

## 2. Tokenlar (CSS o'zgaruvchilari)
```css
:root{
  --bg:#0B0E13; --sidebar:#0D1117; --panel:#12161D; --panel-2:#161B23; --line:#222A35;
  --ink:#E6EAF0; --mute:#8A94A6; --dim:#5B6576;           /* matn: asosiy / ikkinchi / uchinchi */
  --accent:#5B9DFF;                                        /* interaktiv */
  --ok:#3DD68C; --warn:#F5B54A; --crit:#FF5A5F;            /* holat */
  --cite-bg:#0F1A2B; --cite-line:#233451; --cite-ink:#9CC1FF;
  --radius-card:12px; --radius-ctl:8px; --radius-chip:6px;
  --space:4px; /* 4 ning karralari: 8, 12, 14, 16, 22, 28 */
}
```
* Holat foni: rang + `1F` alfa (masalan `--crit` 12 %) — chip va bannerlar uchun.
* Kontrast: `--ink`/`--mute` `--panel` ustida WCAG AA dan o'tadi; `--dim` faqat ikkinchi darajali izohlar uchun (≥ 12 px).

## 3. Tipografika
* **Inter** (400/500/600/700) — interfeys matni; raqamli KPI'lar `font-variant-numeric: tabular-nums`.
* **JetBrains Mono** (400/500/600) — host nomlari, ID'lar, vaqt, metrika nomlari, playbook kalitlari, jadval sonlari.
* O'lchamlar: sahifa sarlavhasi 20/600; karta sarlavhasi 14/600; asosiy 14/400; izoh 12.5; mayda 12; KPI qiymati 30/600.
* Offline: `@fontsource/inter`, `@fontsource/jetbrains-mono` (V2 shriftlari — Playfair, Caveat, Courier Prime, VT323 — olib tashlanadi).

## 4. Tuzilma
* Chap menyu 232 px (ikonka + yozuv; insidentlar soni qizil hisoblagich), pastda foydalanuvchi va versiya.
* Asosiy maydon: sarlavha qatori (breadcrumb, sarlavha, o'ng tomonda holat "pill"lari va amallar) → kartalar to'ri, oraliq 14–16 px.
* ≤ 1100 px: menyu faqat ikonkalar (64 px); ≤ 760 px: menyu pastki panelga, kartalar bir ustunda, banner sticky.

## 5. Komponentlar
* **Karta**: `--panel`, 1 px `--line`, radius 12, padding 16; sarlavha 14/600 + o'ngda havola (`--accent`).
* **Holat pill'i**: nuqta + yorliq ("Avtomatik javob · yoqiq", "Analyzer", "Telegram").
* **Chip**: holat rangi 12 % fon + rang matn; **st** (neytral holat): 1 px chegara, `--mute`.
* **Tugmalar**: oddiy (`--panel-2`), asosiy (`--accent`), xavfli (qizil chegara, to'q fon), shaffof (ghost).
* **Server kartasi**: holat nuqtasi, mono host nomi, rol, holat chipi, 1 soatlik CPU sparkline (maydon gradienti), CPU/RAM/Disk
  chiziqlari (≥ 80 % sariq, ≥ 90 % qizil), pastda izoh (prognoz, davomiylik) va uptime.
* **Grafik**: ingichka chiziq + 10 % maydon; adaptiv kutilgan oraliq — `--accent` 10 % to'ldirish + nuqtali chegara;
  statik chegaralar — sariq/qizil uzuq chiziq va yorliq; insident belgisi — vertikal uzuq chiziq + yorliq.
  Qo'lda SVG (hozirgi `frontend/` dagidek), kutubxona yo'q.
* **Vaqt chizig'i** (insident): mono vaqt, rangli nuqta, sarlavha + izoh.
* **L3 tasdiq paneli**: sariq chegarali karta; amal nomi (mono), nishon/tekshiruv/dry-run/post-check jadvali, muddat
  taymeri, tekshiruv belgisi → "Tasdiqlash" faollashadi; "Rad etish" har doim faol. Xuddi shu `decide()` yo'li.
* **Iqtibos (cite)**: mono, ko'k chegarali kichik yorliq; bosilsa — data blok matni (mono blok) ochiladi.
* **Jarvis javobi**: qadamlar ro'yxati (✓ + tool + argumentlar + vaqt; jarayonda — aylanuvchi indikator),
  provisional matn `--mute` rangda, `done` dan keyin `--ink`; tekshiruv qatori (yashil — "raqamlar tekshirildi";
  sariq/qizil — postcheck belgilari va ularning tushuntirishi); taklif kartasi (sariq, L-daraja, "Insidentga o'tish");
  feedback tugmalari "✓ Foydali" / "✕ Noto'g'ri" (tuzatish matni uchun maydon ochiladi). Doimiy "EKSPERIMENTAL" yorlig'i.
  Emoji ikonka sifatida ishlatilmaydi.

## 6. Holatlar (har sahifada)
Yuklanmoqda (skeleton, joyi oldindan), bo'sh holat (matn + keyingi qadam), xato (qisqa sabab + qayta urinish),
SSE uzilgan ("jonli yangilanish uzildi · qayta ulanmoqda" pill), Jarvis o'chiq / eksperiment vaqtida band (503) /
navbat (429) — aniq yorliq va sabab.
