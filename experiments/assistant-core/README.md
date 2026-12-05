# Yordamchi yadrosi o'lchovi (Stage 11a-2)

`measure.sh` — 5 ta haqiqiy savolni CLI orqali (backend konteyneri ichida: backend → ichki tarmoq → `assistant-llm`)
ketma-ket beradi va har savol uchun yakuniy JSON'ni (`done` hodisasi + devor soati vaqtlari + savol oldidagi loadavg)
`results/<UTC vaqt>.jsonl` ga yozadi. Faqat AC quvvatda ishlaydi.

Talab: `make up`, `make assistant-up` (isitish bilan). `ASSISTANT_ENABLED` faqat shu CLI chaqiruvlari uchun yoqiladi
(`exec -e`), stack sozlamasi o'zgarmaydi.

Natijalar va talqin: `docs/thesis/11-assistant-spike.md` §7.3. `20261205T181407Z` va `20261205T182246Z` — oraliq kod
holatidagi yugurishlar (nima o'zgargani tezisda), `20261205T183400Z` — yakuniy kod.
