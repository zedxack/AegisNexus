# Diplom ishi yozuvlari (thesis notes)

Har bir bosqichdan keyin shu yerda ilmiy uslubdagi qisqa yozuv qoldiriladi: muammo, tanlangan
usul va ko'rib chiqilgan muqobillar, amalga oshirish, **o'lchangan** natijalar, cheklovlar.
Qoida: faqat haqiqiy o'lchovlar (hisobot/DoD chiqishlaridan); raqam yoki adabiyot havolasi
to'qilmaydi. Hali o'lchanmagan narsa "o'lchanmagan" deb yoziladi.

| Fayl | Mavzu | Diplomning qaysi bobiga kiradi |
|---|---|---|
| `00-foundation.md` | Poydevor, texnologiyalar steki | 3-bob (amalga oshirish) |
| `01-data-model.md` | Ma'lumotlar modeli, vaqt-qatorlarini saqlash | 2-bob (usullar), 3-bob |
| `02-agent-and-testbed.md` | Agent, qabul qilish, testbed, izolyatsiya | 3-bob, 4-bob (tajriba muhiti) |
| `03-static-detection.md` | Statik aniqlash, alert/insident, MTTD | 2-bob (usullar), 3-bob, 4-bob |
| `04-quality-foundation.md` | Sifat poydevori: CI, tiplar, qayta ishlab chiqarish | 3-bob (muhandislik amaliyoti) |
| `05-command-channel.md` | Agent buyruq kanali: pull, at-most-once, ikki qavatli allowlist | 2-bob (usullar), 3-bob, 4-bob |
| `06-playbooks.md` | Playbook engine, risk darajalari, tasdiqlash | 2-bob (usullar), 3-bob |
| `07-evaluation-baseline.md` | Baholash freymvorki, metrikalar, baseline | 4-bob (eksperimentlar) |
| `08-adaptive-tuning.md` | Adaptiv aniqlash: tuning, replay, parametrlarni muzlatish | 2-bob (usullar), 4-bob |
| `09-ml-detection.md` | ML: Isolation Forest, disk prognozi, held-out reja, 1-faza sanity | 2-bob (usullar), 4-bob |
| `10-auth-and-dashboard-api.md` | Autentifikatsiya, dashboard API, Telegram bilan bir xil tasdiqlash yo'li, SSE | 2-bob (usullar), 3-bob, 4-bob |
| `11-assistant-spike.md` | Lokal LLM yordamchi spike'i: modellar, litsenziyalar, RAM/TTFT/tok/s, o'zbekcha mini-to'plam, tokenizer mosligi, retrieval | 2-bob (usullar), 4-bob |
| `12-hardening.md` | Mustahkamlash: HTTPS, zaxira, yuklama sinovi, yordamchining yopiq sinovlari, oflayn ovoz | 3-bob, 4-bob |

Rejalashtirilgan bob tuzilmasi:

1. **Mavjud tizimlarni tahlil qilish** — monitoring/avtomatik javob tizimlari sharhi. Hozircha
   yozuvlar yo'q: manbalar keyinroq to'planadi (havolalar to'qilmaydi).
2. **Usullar** — chegara asosidagi aniqlash, adaptiv usullar (EWMA/3σ), Isolation Forest,
   disk prognozi, risk darajali avtomatik javob (L1/L2/L3). Manba: 01, 03 (statik qism); 8–9-bosqich
   yozuvlari keyin qo'shiladi.
3. **Amalga oshirish** — arxitektura, agent, backend, analyzer, testbed, muhandislik amaliyoti.
   Manba: 00–04.
4. **Eksperimentlar** — testbed, nosozlik kiritish, MTTD/MTTR, precision/recall. Hozir faqat
   dastlabki bir martalik kuzatuvlar bor (03); to'liq baholash freymvorki 7-bosqichda.
