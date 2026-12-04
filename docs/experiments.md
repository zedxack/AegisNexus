# Eksperimentlar: qanday ishga tushiriladi va takrorlanadi

Baholash freymvorki (Stage 7, [ADR 0007](decisions/0007-evaluation-framework.md)). Runner
**host**da ishlaydi (testbed konteynerlariga `docker exec` qiladi), natijalar DB'ga va
`experiments/results/` ga yoziladi.

## Talablar
`make up` (backend, analyzer, responder, db) va `make testbed-enroll && make testbed-up`
(3 node + `loadgen`). Host: `cd backend && uv sync` (matplotlib dev guruhida).

## Ishga tushirish
```bash
# bitta rejim, fon rejimida (nohup), log: experiments/logs/<reja>-<rejim>-<vaqt>.log
make experiment PLAN=baseline REPEAT=5 MODE=detection
make experiment PLAN=baseline REPEAT=5 MODE=full
# ikkalasi ketma-ket (rasmiy baseline):
make experiment-baseline

# qo'lda (oldingi planda):
cd backend && uv run python -m app.experiments run --plan baseline --repeat 5 --mode detection
uv run python -m app.experiments list              # run'lar va progress
uv run python -m app.experiments resume <RUN_ID>   # uzilgan run'ni davom ettirish
uv run python -m app.experiments report <RUN_ID>   # experiments/results/<reja>-<rejim>-<id8>/
```
Bir vaqtda faqat bitta runner (advisory lock; ikkinchisi `exit 3`). `SIGINT/SIGTERM` da run
`interrupted` bo'ladi, `resume` bilan davom ettiriladi (tugallanmagan injeksiya `aborted`
deb belgilanadi va qaytadan navbatga qo'yiladi; node tozalanadi).

## Avariyadan keyin tiklash
Runner qattiq o'ldirilsa (SIGKILL, elektr uzilishi) analyzer/responder eval-profilda qolishi mumkin
(Telegram o'chiq, cooldown 0, kill switch o'zgargan). Standart holatga qaytarish:
```bash
docker compose --env-file .env -f deploy/docker-compose.yml up -d --no-deps --force-recreate analyzer responder
```
Keyin `resume <RUN_ID>` (u eval-profilni qayta qo'llaydi). Noutbuk uxlab qolmasligi uchun
`make experiment*` `systemd-inhibit` ostida ishlaydi (o'rnatilmagan bo'lsa — qo'lda uyquni o'chiring).

## Rejimlar
* `detection` — responder konteyneri `AUTOREMEDIATION_ENABLED=false` bilan qayta yaratiladi.
* `full` — responder yoqilgan va **eval-profil** playbook'lari (`experiments/.generated/playbooks/`,
  faqat `cooldown_seconds=0`, `max_runs_per_hour=100`; `deploy/docker-compose.eval.yml`).
  Simulyatsiya qilingan operator L3 amallarni `operator_approval_seconds` dan keyin tasdiqlaydi.
Run tugaganda (yoki xatoda) responder standart konfiguratsiyaga qaytariladi.
Asl `deploy/playbooks/*.yml` va standartlar **o'zgarmaydi**.

## Reja (plan) formati
`experiments/plans/*.yml` — `baseline.yml` rasmiy, `smoke.yml` tezkor tekshiruv. Maydonlar:
`profile` (idle|normal|busy), `settle_seconds`, `tolerance_seconds`, `isolation`,
`operator_approval_seconds`, `scenarios[]` (`key`, `node`, `kind`, `duration_seconds`, `subtle`,
`expected_rules`, `params`, `profile`). Reja fayli sha256 bilan run'ga yoziladi.

### Nosozlik katalogi
| `kind` | Nima qiladi | Tur |
|---|---|---|
| `stop-service` | node'ning servisini o'ldiradi (nginx/postgres/httpd), oxirida ishga tushiradi | aniq |
| `cpu` | 1 yadroli busy loop (limit 0.5 CPU ⇒ ~100%) | aniq |
| `mem` | cgroup limitining ~93% ini band qiladi | aniq |
| `disk` | 32 MB `/data` tmpfs ni 100% to'ldiradi | aniq |
| `cpu-sustained` | duty-cycle burner; `target_percent` (+ fon ≈ 65–70%) | nozik |
| `mem-leak` | `target_percent` (80%) gacha chiziqli o'sish, davomiylik bo'yicha | nozik |
| `disk-trend` | `/data` ni `target_percent` (80%) gacha sekin to'ldiradi | nozik |
| `service-flap` | servis `down_seconds`/`up_seconds` (20/20) bilan o'chib-yonadi | nozik |
| `cpu-mem` | **Stage 9 (holdout)**: CPU `+cpu_percent` va RAM `mem_percent` gacha bir vaqtda (ikkalasi ham statik chegaradan past) | nozik |
| `disk-io` | **Stage 9**: `/var/tmp` da `file_mb` fayl, `target_mbps` MB/s yozish + o'qish (cgroup `io.stat`), disk to'lmaydi | nozik |
| `net-burst` | **Stage 9**: node'dan `target_mbps` MB/s UDP chiqish trafigi (`loadgen` ga; boshqa node'ga tegmaydi) | nozik |
| `mem-sawtooth` | **Stage 9**: `high_percent` gacha o'sish (davrning 80%) + birdan bo'shatish, `period_seconds` davr bilan takrorlanadi | nozik |
| `none` | nosozlik yo'q (negativ); `burst_count/burst_seconds/burst_gap_seconds` — majburiy benign burst'lar | negativ |

Stage 9 turlarining kodi bitta joyda — `backend/app/experiments/faultcode.py`; `scripts/fault.sh`
ham shuni ishlatadi (`scripts/fault.sh web-01 cpu-mem 120 cpu_percent=25`). Ularning rejasi —
`experiments/plans/holdout.yml` (held-out: hech qachon sozlash/tuning qilinmaydi). `profile:` bilan
ko'rsatilgan stsenariy (benign level shift) oynasi tugagach runner profilni darhol `normal` ga qaytaradi.

Hammasi konteyner ichida, o'zi-cheklanadigan va idempotent tozalanadi (`pkill -f aegis-fault`,
fill faylni o'chirish, servisni ishga tushirish). Nosozlik **doim** to'liq `duration_seconds`
ushlab turiladi (responder jarayonni o'ldirgan bo'lsa ham).

## Fon yuklamasi (`loadgen`)
`testbed/loadgen/` (Python, asyncio, bitta jarayon), compose servisi `loadgen`
(`cpus: 0.25`, `mem_limit: 64m`). Profil `/run/loadgen/profile` faylidan har soniyada o'qiladi
(runner yozadi); standart `LOADGEN_PROFILE=normal`. Parametrlar (`loadgen.py: PROFILES`):

| Profil | `GET /` rps | `GET /report` rps (nginx gzip, ~100 KB) | sinus amplituda / davr | burst | db qps (qator) | yuklab olish/min |
|---|---|---|---|---|---|---|
| idle | 0.5 | 0.05 | 0 / 600 s | yo'q | 0.05 (1k–5k) | 0.2 |
| normal | 22 | 3.3 | 0.5 / 900 s | 0.5/min, 8–25 s, ×2.5 | 0.4 (50k–300k) | 20 |
| busy | 47 | 7 | 0.3 / 900 s | 0.5/min, 8–25 s, ×1.8 | 1.0 (150k–600k) | 40 |

O'lchangan CPU narxi va node yuklamalari: `docs/thesis/07-evaluation-baseline.md` ("Fon yuklamasi").
Benign burst'lar 25 s dan oshmaydi: qoidalar `for_seconds ≥ 30–60 s` uzluksiz buzilishni talab qiladi.

## Natijalar (`report`)
`experiments/results/<reja>-<rejim>-<id8>/`:
* `results.csv` — har bir injeksiya uchun bitta qator (`row_type=injection`) va har bir
  false-positive alert uchun bitta qator (`row_type=false_positive`);
* `summary.md` — jadvallar (o'zbekcha): recall (Wilson), MTTD (n/mean/median/p95/std/bootstrap CI),
  precision, FP/soat, negativ stsenariylar, full rejimda MTTR va avto-tuzatish muvaffaqiyati;
* `detection_rate.png`, `mttd_distribution.png`, `timeline_example.png`.
`report --detector static|adaptive|ml|forecast` — faqat shu aniqlovchi alertlari bo'yicha
(Stage 8–9 uchun). Hisobotni run davom etayotganda ham yaratish mumkin (oraliq, belgilanadi).

## Baseline'ni qayta ishlab chiqarish
```bash
make up && make testbed-enroll && make testbed-up
make experiment-baseline          # ~ bir necha soat; tail -f experiments/logs/baseline-both-*.log
cd backend && uv run python -m app.experiments list
uv run python -m app.experiments report <RUN_ID_detection>
uv run python -m app.experiments report <RUN_ID_full>
```
Tavsiya: o'lchov paytida laptopda boshqa og'ir ish qilmang (vaqt o'lchovlariga shovqin).

## Testlar
`backend/tests/test_experiments_*.py`: statistika (qo'lda hisoblangan), moslashtirish
(chekka holatlar), runner (isolation, crash → resume, ikkinchi runner rad etiladi), hisobot
**sintetik** run'da (ma'lumotlar sun'iy, hisobotda "SINTETIK" belgisi). Haqiqiy nosozlik
kiritish testlarda yo'q — u smoke run va baseline'da tekshiriladi.

## Holdout hisoboti (Stage 9, 2b-faza)
```bash
cd backend && uv run python -m app.experiments holdout-report <RUN_ID>   # tugagan holdout/detection run
```
A/B/C qo'llar bitta run alertlarini `detector` bo'yicha filtrlash bilan olinadi; prognoz alohida; chiqish:
`experiments/results/holdout-detection-<id8>/` (`summary.md`, `results.json`, `*.csv`). Faqat o'qiydi.
