# ADR 0007 — Baholash freymvorki (Stage 7)

Holat: qabul qilingan (Stage 7). Bog'liq: ADR 0004 (aniqlash), ADR 0006 (responder).

## 1. Muammo

Diplomning asosiy da'vosi — adaptiv va ML aniqlash (Stage 8–9) statik chegaralardan **o'lchanadigan
darajada** yaxshi. Buning uchun (a) haqiqat (ground truth) qayd etilgan, (b) bir xil stsenariylar
har bir aniqlovchi uchun takrorlanadigan, (c) metrikalar aniq formulalar bilan belgilangan va
(d) statistika (n, ishonch intervali) bilan berilgan eksperiment tizimi kerak. Bu bosqichda
**baseline** (statik qoidalar + Stage 6 playbook'lari) o'lchanadi; Stage 8–9 aynan shu rejalar bilan
solishtiriladi.

## 2. Qaror (qisqacha)

* Runner — **host tomonda** ishlaydigan Python moduli `python -m app.experiments` (backend paketida).
  Sababi: nosozlikni testbed konteynerlariga `docker exec` orqali kiritadi va responder konteynerini
  rejimga qarab qayta ishga tushiradi; backend konteyneridan Docker'ga kirish xavfsizlik jihatidan
  nomaqbul (docker.sock ulashish kerak bo'lardi).
* Ground truth — DB jadvallari `experiment_runs`, `fault_injections` (migratsiya 0006). Har bir
  injeksiya **oldindan** (pending) yoziladi, bajarilganda `injected_at`/`cleared_at` to'ldiriladi.
* Fon yuklamasi — alohida compose servisi `loadgen` (profillar: idle, normal, busy).
* Natijalar — `experiments/results/<run>/` (CSV, summary.md, PNG).

## 3. Ground truth

Injeksiya satri: `(run_id, seq, scenario_key, repetition, node, kind, params, subtle, injected_at,
cleared_at, expected_rules, status)`.

* `injected_at` — runner nosozlikni kiritish buyrug'ini berishdan **oldin** olgan UTC vaqt (host
  soati; barcha konteynerlar bir yadro soatini ishlatadi, shuning uchun analyzer/agent vaqtlari
  bilan taqqoslanadi). Uzoq davom etuvchi (ramp) nosozliklar uchun — ramp boshlangan vaqt.
* `cleared_at` — nosozlik tozalanib bo'lgan vaqt. Runner nosozlikni **doim rejalashtirilgan
  `duration_seconds` oxirigacha ushlab turadi** (responder jarayonni o'ldirgan bo'lsa ham), shuning
  uchun `scheduled_end = injected_at + duration_seconds` aniq va `cleared_at ≈ scheduled_end`.
* `expected_rules` — shu nosozlikda **statik** qoidalardan qaysilar ishga tushishi kutiladi
  (subtle stsenariylarda bo'sh: aynan shu "statik qoidalar o'tkazib yuboradi" farazi tekshiriladi).
  Moslashtirish `expected_rules` ga **bog'liq emas** (qoida kaliti hisobga olinmaydi), chunki
  Stage 8–9 aniqlovchilari boshqa kalitlar bilan alert chiqaradi; `expected_rules` faqat
  qo'shimcha ustun (`expected_rule_hit`) sifatida hisobotda.
* **Negativ** stsenariy — `kind = none` (nosozlik yo'q, faqat yuklama). Bunday injeksiya "haqiqat
  yo'q" deb hisoblanadi: uning oynasidagi har qanday alert — false positive.
* `status`: `pending → running → done | failed | aborted`. `aborted` (runner qulagan/to'xtatilgan yoki
  bekor qilingan injeksiya) hisobotda **chiqarib tashlanadi**: uning **node'idagi** `[injected_at,
  cleared_at + tol]` oynasidagi alertlar na TP, na FP (tugallanmagan `running` qatorlar ham shunday).
  `resume` oralig'idagi uzilish (runner o'chiq turgan vaqt) `config.gaps` ga yoziladi va **barcha**
  node'lar uchun chiqarib tashlanadi (alertlar ham, FP/soat maxraji ham). Run'ning `started_at` i
  preflight'dan **keyin** (analyzer/responder qayta yaratilgach) belgilanadi.

### Nosozlik stsenariylarining ta'rifi (muhim qarorlar)
* `disk` — `/data` (32 MB tmpfs) `aegis-fault.log` fayli bilan 100% to'ldiriladi va fayl `mtime` i 2 soat
  orqaga suriladi (to'planib qolgan eski log). Sabab: `cleanup_old_logs` faqat 60 daqiqadan eski `*.log`
  ni o'chiradi; yangi to'lib borayotgan faylni o'chirmaslik — **ataylab** xavfsizlik qarori, shuning
  uchun "faol log to'lishi" bu playbook bilan tuzatilmaydi (alohida kuzatuv, tezis 07).
* cpu/mem/disk playbook'lari faqat `web` roli uchun (`applies_to_roles`), shuning uchun tuzatish
  o'lchanadigan stsenariylar `web-01` da; `service.restart` har node uchun mavjud.
* Obvious L3 stsenariylari (cpu, mem) 360 s: aniqlash (~85 s) + operator (60 s) + amal + alert yopilishi
  (60 s) ≈ 220 s o'lchandi; qisqa davomiylik tuzatilgan holatni "tiklanmadi" deb noto'g'ri belgilardi.

## 4. Moslashtirish qoidalari

`tol` = `tolerance_seconds` (plan; baseline: 60 s).

1. Alert `a` injeksiya `i` ga mos kelsa: `a.server == i.node`, `i` negativ emas va
   `i.injected_at ≤ a.started_at ≤ i.cleared_at + tol`.
2. Injeksiya **aniqlangan** (detected) ⇔ unga mos kelgan kamida bitta alert bor.
   `injected_at` dan **oldin** boshlangan alert (hali yonib turgan bo'lsa ham) aniqlash emas.
3. Bir alert bir nechta injeksiyaga mos kelishi mumkin (oynalar kesishsa): recall uchun u har
   birini "aniqlagan" hisoblanadi, precision uchun esa **bir marta** TP sanaladi.
   Runner bir node'da injeksiyalarni ketma-ket bajaradi, shuning uchun amalda kesishish
   faqat qo'lda kiritilgan/sinov ma'lumotlarida bo'ladi (testlarda tekshiriladi).
4. Run oralig'i `[run.started_at, run.finished_at]` ichida boshlangan, hech bir injeksiyaga mos
   kelmagan har bir alert — **false positive (FP)**. Kechikkan alert (`cleared_at + tol` dan keyin)
   ham FP: bu aniqlashning sekinligini yashirmaslik uchun ataylab.
5. Bir nosozlik bir nechta alert tug'dirishi mumkin (masalan, `service_down` nginx va `http`
   port). Hammasi TP.

## 5. Metrikalar (aniq formulalar)

Belgilar: `D` — aniqlangan injeksiyalar, `N_f` — nosozlik (negativ emas) injeksiyalari soni.

| Metrika | Formula |
|---|---|
| Recall (stsenariy yoki umumiy) | `|D ∩ scenario| / N_f(scenario)`; ishonch intervali — Wilson 95% |
| MTTD (injeksiya) | `min(a.started_at : a mos) − injected_at`, faqat `D` uchun |
| MTTD statistikasi | n, mean, median, p95, std, bootstrap 95% CI (o'rtacha uchun) |
| Precision | `TP_alerts / all_alerts`, bunda `all_alerts` — run oralig'idagi (aborted oynalardan tashqari) barcha alertlar, `TP_alerts` — kamida bitta injeksiyaga mos kelganlari. Negativ stsenariylar maxrajga kiradi |
| FP / soat | `FP_alerts / T_run`, `T_run` = run oralig'i (soat) − aborted oynalar. Alohida: faqat negativ oynalar bo'yicha `FP_neg / T_neg` |
| MTTR (full rejim) | `max(a.resolved_at : a mos) − injected_at`, faqat `auto_resolved` injeksiyalar uchun |
| `auto_resolved` | barcha mos alertlar `resolved_at ≤ scheduled_end` bilan yopilgan, ya'ni nosozlik hali **faol** vaqtda tizim holatni tikladi (injector tozalagani uchun emas) |
| Avto-tuzatish muvaffaqiyati | `|auto_resolved| / |D|` (full rejim); alohida: amallar bo'yicha `succeeded / (bajarilgan, ya'ni skipped emas)` |
| Bajarilgan amal | faqat **tuzatuvchi** playbook'lar (kamida bitta qadam `diagnostics.collect` dan boshqa); `collect_diagnostics` hech narsani tuzata olmagani uchun hisobga olinmaydi |
| Xavfsizlik chegarasi bilan o'tkazilgan amallar | mos alertlarga bog'langan `actions` ning `status = skipped` sababi bo'yicha soni (`kill_switch`, `cooldown`, `rate_limit`, `circuit_breaker`, …) |

MTTR alert `resolved_at` ga tayanadi, bu qoidaning `clear_for_seconds` (30–60 s) kechikishini ham
o'z ichiga oladi — bu **tizimli** komponent va ADR/tezisda alohida eslatiladi. Qo'shimcha
ustun: `first_action_finished_at − injected_at` (amal darajasidagi vaqt).

**Nega asosiy metrikalar alert/nosozlik darajasida.** Stage 6 topilmasi: bir serverda bir vaqtda
faqat bitta ochiq insident bo'ladi (`uq_incidents_one_open_per_server`); nosozliklar ketma-ket
yoki kesishib kelsa, ular **bitta insidentga** birlashadi va insident-darajali MTTR ("insident
ochilganidan yopilguncha") alohida nosozliklarning vaqtini buzadi (uzun nosozlik qisqasini
"yutadi"). Shu sababli MTTD/MTTR nosozlik (injeksiya) va uning alertlari bo'yicha hisoblanadi,
insident faqat izolyatsiya sharti (4-bo'lim) va qo'shimcha ma'lumot sifatida ishlatiladi.

## 6. Stsenariylar orasida izolyatsiya

Har bir injeksiyadan oldin runner:

1. node'da `state = firing` alert **yo'q** va ochiq insident (`open/acknowledged/mitigating`)
   **yo'q** bo'lguncha kutadi (taym-aut `isolation.timeout_seconds`; oshsa run `failed`, davom
   ettirish mumkin). Eslatma: insident alertlar yopilgandan keyin `incident_resolve_after_seconds`
   (300 s) o'tgach yopiladi — bu har bir aniqlangan nosozlikdan keyin ~5 daqiqa qo'shadi; sozlamani
   baseline uchun o'zgartirmaymiz (faqat playbook cooldown/rate-limit eval-profilida o'zgaradi).
2. `settle_seconds` (baseline: 60 s) qo'shimcha kutadi (metrikalar normaga qaytishi uchun).
3. Circuit breaker (`auto_remediation_paused`) ishga tushgan bo'lsa, qayd etib, tiklaydi
   (aks holda keyingi stsenariylar "responder o'chiq" holatda o'lchanardi).

Stsenariylar tartibi har takrorlashda **tasodifiy** (seed = reja sha256 + repetition, config'da
saqlanadi): doimiy tartib tizimli xatoga (oldingi stsenariyning qoldiq ta'siri) olib kelmasligi uchun.
Cheklov: ketma-ket ikki injeksiya imkon qadar **bir xil node'da bo'lmaydi** (takrorlashlar chegarasida ham),
shunda bir node'ning insidenti (~5 daqiqada yopiladi) boshqa node'dagi stsenariy davomida yopiladi va
izolyatsiya kutishi run'ni cho'zmaydi. Izolyatsiya baribir **node bo'yicha** (faqat o'sha node'dagi
alert/insident hisobga olinadi); nosozliklar bir vaqtda emas, ketma-ket bajariladi. Tartib ham
DB'da (`seq`) — qayta tiklashda aynan shu tartib.

## 7. Shovqin modeli (fon yuklamasi)

`loadgen` servisi: web-01 ga HTTP so'rovlar (sinus "kecha/kunduz" naqshi, siqilgan davr + tasodifiy
qisqa burst'lar), db-01 ga davriy so'rovlar, file-01 dan yuklab olishlar. Profillar:

* `idle` — deyarli yuklamasiz; * `normal` — o'rtacha + qisqa (≤ 30 s) benign burst'lar. Burst'lar
  alert bermasligi **shart** (qoidalar `for_seconds` davomida uzluksiz buzilishni talab qiladi);
  * `busy` — yuqori, lekin chegaradan past barqaror yuklama.

Raqamli parametrlar (rps, davr, burst) `docs/experiments.md` da; haqiqiy CPU narxi o'lchangan.
Tasodifiy yuklama `seed` bilan (run config'ida) — takrorlanadigan emas, lekin statistik jihatdan
bir xil taqsimot; bu ataylab (haqiqiy shovqin).

## 8. Statistika

Har bir (stsenariy, metrika) uchun: `n`, mean, median, p95 (chiziqli interpolyatsiya, `numpy`
"linear" usuli bilan bir xil: `h = (n−1)·0.95`), std (tanlanma, `n−1`; `n<2` da yo'q), o'rtacha
uchun **bootstrap 95% CI** (percentile usuli, B = 10 000, seed qayd etilgan). Ulush (recall)
uchun **Wilson 95%** intervali (n kichik bo'lganda normal yaqinlashishdan ishonchli). `n = 5`
takrorlashda intervallar keng bo'ladi — bu hisobotda ochiq aytiladi.

## 9. Konfiguratsiya snapshot'i

`experiment_runs.config` (jsonb): plan matni va `plan_sha256`, rejim, profil, seed, `deploy/rules/
static.yml` sha256, `deploy/playbooks/*.yml` sha256 (asl va eval-profil), detektor versiyalari
(`static`: qoidalar sha; `adaptive/ml/forecast`: hali yo'q), git commit (+ dirty belgisi),
`app_version`, loadgen profili, sinxron soat manbai.

**Eval-profil (faqat eksperiment uchun).** Ikkala rejimda runner `deploy/playbooks/*.yml` dan
`experiments/.generated/playbooks/` ni hosil qiladi: faqat `cooldown_seconds → 0` va
`max_runs_per_hour → 100` almashtiriladi (boshqa hech narsa, xavf darajasi ham emas), responder
`deploy/docker-compose.eval.yml` bilan shu katalogni o'qiydi; shu faylda analyzer va responder uchun
**Telegram o'chiriladi** (yuzlab eksperiment alertlari haqiqiy chatni to'ldirmasligi uchun; L3 tasdig'i
quyidagi simulyatsiya qilingan operator orqali). Asl fayllar va standart qiymatlar
**o'zgarmaydi**; run tugagach responder standart konfiguratsiyaga qaytariladi. Sabab: bir xil
node'da ketma-ket takrorlashlar 120–600 s cooldown/soatiga 2–3 limitga urilib, o'lchovni
"xavfsizlik chegarasi" shovqiniga aylantirardi. (Chegaralarning o'zi alohida o'lchanadi: Stage 6
testlarida.)

L3 playbook'lar (`kill_cpu_hog`, `kill_mem_hog`) odam tasdig'ini talab qiladi. Full rejimda
**simulyatsiya qilingan operator** (`operator_approval_seconds`, baseline: 60 s) kutilgan
vaqtdan keyin `actions approve` ning o'zi bilan (`actor = system:experiment-runner`, audit'da
ko'rinadi) tasdiqlaydi. Natijada L3 stsenariylarning MTTR'i **60 s sun'iy odam kechikishini**
o'z ichiga oladi; bu hisobotda alohida belgilanadi. Tasdiq o'chirilsa
(`operator_approval_seconds: null`) L3 amallar tasdiqsiz muddati o'tadi (`expired`).

## 10. Rejimlar

* `detection` — responder'da kill switch yoqilgan (`AUTOREMEDIATION_ENABLED=false`): faqat
  aniqlash o'lchanadi, hech qanday tuzatish yo'q.
* `full` — responder yoqilgan, eval-profil: MTTR va tuzatish muvaffaqiyati.

Rejim run boshida compose orqali responder konteynerini qayta yaratish bilan o'rnatiladi va
config snapshot'ga yoziladi.

## 11. Qayta tiklanuvchanlik

Progress DB'da. `resume RUN_ID`: `running` yoki `failed` injeksiyalar `aborted` deb belgilanadi,
node tozalanadi (`pkill`, fill fayl, servis ishga tushirilganini tekshirish), xuddi shu
stsenariy+takrorlash uchun **yangi** pending satr (yangi `seq`) qo'shiladi, qolganlari davom etadi.
Bir vaqtda faqat bitta runner: PostgreSQL advisory lock (`EXPERIMENT_LOCK_KEY`).

**Yaroqsiz injeksiya.** Nosozlik haqiqatan boshlanganini runner 8 s dan keyin tekshiradi (jarayon/servis
holati); boshlanmagan bo'lsa injeksiya `failed` bo'ladi (aks holda u "aniqlanmagan" deb recall'ni
sun'iy pasaytirardi). Suspend (monotonic va devor soati farqi > 20 s) ham shunday. Bunday injeksiya
`aborted` deb belgilanadi va yangi pending qator bilan qayta navbatga qo'yiladi; ketma-ket 3 ta
nosozlik run'ni to'xtatadi (`resume` bilan davom ettiriladi). Cheklov: NTP soatini >20 s sakratsa,
injeksiya xuddi suspend kabi bekor qilinadi (qayta bajariladi — zararsiz).

## 12. Validlikka tahdidlar (threats to validity)

* **Kichik n.** 5 takrorlash — CI keng; "statistik jihatdan ahamiyatli" degan xulosa berilmaydi,
  faqat intervallar bilan solishtiriladi.
* **Sintetik nosozliklar.** Nosozliklar testbed'da sun'iy (busy loop, bytearray, fill fayl); haqiqiy
  ishlab chiqarish nosozliklarining taqsimotini aks ettirmaydi. Subtle stsenariylarni men
  o'zim loyihalaganman — ular statik qoidalarga qarshi "ko'rilgan" bo'lishi mumkin (muallif
  tomonidan tanlov xatosi). Stage 8–9 uchun ham xuddi shu stsenariylar ishlatiladi, shuning uchun
  solishtirish adolatli, ammo absolyut qiymatlar umumlashtirilmaydi.
* **Bitta laptop.** i5-6200U, konteynerlar CPU limiti 0.5; loadgen, runner, Docker va backend bir
  mashinada raqobatlashadi — vaqt o'lchovlariga shovqin qo'shadi (loadgen narxi o'lchanib
  hujjatlashtiriladi).
* **Vaqt granulyarligi.** Agent 15 s da bir marta metrika yuboradi, analyzer 15 s siklda ishlaydi:
  MTTD aniqligi ±15–30 s. Bu baseline'ning o'zi uchun ham, Stage 8–9 uchun ham bir xil.
* **Qoida kaliti hisobga olinmaydi.** "Boshqa sababli" alert nosozlikka tasodifan mos kelishi
  mumkin (precision'ni oshiradi); `expected_rule_hit` ustuni buni ko'rsatadi.
* **Simulyatsiya qilingan operator.** L3 MTTR'i sun'iy kechikishni o'z ichiga oladi (9-bo'lim).
* **Insident-darajali MTTR ishlatilmaydi** (5-bo'lim).
* **Eval-profil.** cooldown/rate-limit o'chirilgani uchun full rejim natijalari standart
  konfiguratsiyadagi "xavfsizlik chegarasi" ta'sirini **kamaytirib** ko'rsatadi.
* **Bir nechta tasodifiy komponent.** Yuklama va tartib tasodifiy; bir xil seed bilan ham
  vaqtlar aynan takrorlanmaydi (OS planlashtirish).
