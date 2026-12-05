# Stage 11a-1 spike — lokal LLM (Sardor yordamchisi)

> `spike.py` dagi `PROMPT_V0`/`TOOL_PROMPT_V0` "Posbon" nomini saqlaydi: bu o'lchangan promptning tarixiy yozuvi.
> Mahsulotda nom faqat `ASSISTANT_NAME` dan olinadi (standart "Sardor").

Mahsulot kodi emas: faqat o'lchov skriptlari. Natijalar va qaror — ADR 0011, `docs/thesis/11-assistant-spike.md`.

## Fayllar
| Fayl | Vazifasi |
|---|---|
| `models.lock` | Har bir model fayli: Hugging Face reviziyasi (commit), hajmi, sha256 (LFS) yoki git blob sha1 (kichik fayllar) |
| `fetch-models.sh` | Bir martalik yuklash → `deploy/models/` (gitignored). `.part` ga yuklaydi, hajm + hash tekshiradi, keyin nomini o'zgartiradi; mos kelmasa o'chiradi va xato bilan chiqadi |
| `miniset.json` | 20 bandlik o'zbekcha mini-to'plam (ops savol-javob 6, tool-call JSON 6, rad etish 4, prompt injection 4). Modellar ishga tushirilishidan **oldin** muzlatilgan |
| `spike.py` | `snapshot` (DB'dan bir marta, faqat o'qish) → `run --model M` (llama.cpp server konteynerda, o'lchov + mini-to'plam) → `table` |
| `retrieval.py` | O'xshash insident qidiruvi: strukturaviy vs nomic-embed-text-v2 vs gibrid — faqat **dev** split |
| `tokfid.py` | Majburiy pre-tokenizer bilan konvertatsiya qilingan GGUF'ning HF tokenizer bilan token-token mosligini tekshiradi; `OUT` berilsa — to'liq f16 konvertatsiya |
| `ruff.toml` | backend ruff qoidalari + uzun prompt/SQL qatorlari uchun E501 istisnosi |
| `build_eval.py` | `docs/assistant/eval/` dagi 175 bandlik oldindan ro'yxatga olingan baholash to'plamini yaratadi (deterministik) |
| `results/<snapshot>/` | `contexts.json`, `truth.json`, har model uchun `meta.json` (mini-to'plam paytidagi o'lchov), `rows.json` (har band javobi va bahosi), `speed.json` (toza qayta o'lchov — tezlik uchun shu ishlatiladi), `server.log`; `retrieval/summary.json`; `tool_rows.json` + `<model>/warm-<byudjetlar>.json` (iliq kesh o'lchovi) |

## Qayta ishlab chiqarish
> **HF manbalari lock orqali qayta yuklanadi.** Diskni tejash uchun `deploy/models/` dan `neuronai-4b-hf/`,
> `neuronai-uzbek-hf/` va oraliq `NeuronAI-4B-f16.gguf` o'chirilgan (2026-12-05); `models.lock` o'zgarmagan, shuning uchun
> `fetch-models.sh neuronai-4b-hf` ularni aynan o'sha reviziya va hash bilan qayta yuklaydi, keyin quyidagi konvertatsiya
> o'sha sha256 li Q4_K_M ni beradi. Filtrsiz `fetch-models.sh` hamma narsani (~20 GB) yuklaydi — kerakli modelni prefiks
> bilan bering.

```bash
experiments/assistant-spike/fetch-models.sh                # bir marta, internet kerak (~20 GB); keyin hammasi oflayn
experiments/assistant-spike/fetch-models.sh qwen35-4b      # yoki faqat bitta model (dest prefiksi bo'yicha)
# NeuronAI-4B: rasmiy safetensors -> tokenizer mosligi -> GGUF f16 -> Q4_K_M (oflayn, llama.cpp:full; thesis 11 §3.1)
M="-v $PWD/deploy/models:/models -v $PWD/experiments/assistant-spike:/spike:ro -v $PWD/docs/assistant/eval:/eval:ro"
docker run --rm --network none -u $(id -u):$(id -g) -e HOME=/tmp $M --entrypoint python3 ghcr.io/ggml-org/llama.cpp@sha256:0a7674b97f68a8a9d18b37e5c2c576b2ce09481b7560a0ddf877d5a6e1ad1c61 \
  /spike/tokfid.py neuronai-4b-hf llama-bpe                                   # 212/212 bo'lishi shart
docker run --rm --network none -u $(id -u):$(id -g) -e HOME=/tmp $M --entrypoint python3 ghcr.io/ggml-org/llama.cpp@sha256:0a7674b97f68a8a9d18b37e5c2c576b2ce09481b7560a0ddf877d5a6e1ad1c61 \
  /spike/tokfid.py neuronai-4b-hf llama-bpe /models/neuronai-4b/NeuronAI-4B-f16.gguf
docker run --rm --network none -u $(id -u):$(id -g) -v $PWD/deploy/models:/models --entrypoint /app/llama-quantize \
  ghcr.io/ggml-org/llama.cpp@sha256:0a7674b97f68a8a9d18b37e5c2c576b2ce09481b7560a0ddf877d5a6e1ad1c61 /models/neuronai-4b/NeuronAI-4B-f16.gguf /models/neuronai-4b/NeuronAI-4B-Q4_K_M.gguf Q4_K_M 4
sha256sum deploy/models/neuronai-4b/NeuronAI-4B-Q4_K_M.gguf   # kutilgan: d4bd181778a44a0065b2b95cef202885e3dca3ccc4303271402dd13433d2c96f
cd backend
uv run python ../experiments/assistant-spike/spike.py snapshot
uv run python ../experiments/assistant-spike/spike.py run --model qwen35-4b
uv run python ../experiments/assistant-spike/spike.py run --model llama31-8b-uz
uv run python ../experiments/assistant-spike/spike.py run --model neuronai-4b
uv run python ../experiments/assistant-spike/spike.py run --model <M> --speed-only   # toza tezlik o'lchovi (hamma narsa bo'sh, AC quvvat)
uv run python ../experiments/assistant-spike/spike.py table
uv run python ../experiments/assistant-spike/spike.py snapshot                      # iliq kesh o'lchovi uchun yangi snapshot
# so'ng snapshot papkasiga WARM_ONLY fayli qo'yiladi: `run`/`table` standart holda uni tanlamaydi (ballar 20261205T100949Z da)
uv run python ../experiments/assistant-spike/spike.py warm --model qwen35-4b --budgets 300,1500,600   # iliq kesh + 2 qadamli sikl
uv run python ../experiments/assistant-spike/retrieval.py
```

## O'lchov shartlari
* `llama-server` (rasm digest bilan qadalgan), `--network aegis-llm-spike` (**`--internal`**: tashqariga yo'l yo'q; konteyner
  ichidan `wget example.com` muvaffaqiyatsiz — tekshirilgan), `--read-only`, `--cap-drop ALL`, `no-new-privileges`, model
  `:ro`, `--memory` = `--memory-swap` (swap yo'q), `--cpus 4`, `-t 4`, `-c 4096`, `--parallel 1`, `--load-mode none`
  (mmap yo'q: RSS = haqiqiy model xotirasi).
* RAM: jarayonning `VmRSS` (yuklangandan keyin) va `VmHWM` (cho'qqi), cgroup `memory.peak`.
* TTFT: mijoz tomonida, streaming'da birinchi kontent bo'lagigacha; bir xil prompt (tizim prompti + 4 ta data bloki),
  `cache_prompt=false`, 3 marta, mediana. tok/s — server `timings` (prompt va generatsiya alohida).
* Mini-to'plam: `temperature=0`, javob — `json_schema` bilan cheklangan JSON; tool bandlari qo'shimcha ravishda cheklovsiz
  ham so'raladi (erkin JSON qanchalik yaroqli ekanini ko'rish uchun).
* Stack + testbed ishlab turadi (real joylashuv sharti), eksperiment ishlamaydi. Batareyada o'lchangan raqamlar
  taqqoslanmaydi (`meta.ac_online`).
