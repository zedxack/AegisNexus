# Stage 11c learning runs: provenance (recorded afterwards, 2026-12-10, Stage 12a)

The two 11c runs (`assistant-learning-off-20261210T130203Z`, `assistant-learning-on-20261210T140843Z`) have no
`meta.json`: the learning runner did not write one yet. The result directories are untouched. This file records what
can be established from other evidence; what cannot is marked unknown.

| Field | Value | Basis |
|---|---|---|
| git commit | `2965fb50d9147e7188155d990c63cae5c256b152` | inferred: committed 18:01:38 +05 (13:01:38Z), 11 s before the OFF run started (13:01:49Z log line); the only later commit before the runs finished is `9c6c7a4` (docs, 21:05 +05), which touches no code (`git diff 2965fb5 9c6c7a4 -- backend deploy frontend` is empty). The dev2 run that followed (`assistant-eval-dev2-20261210T142638Z/meta.json`) records the same commit, not dirty. |
| working tree dirty | **unknown** | not recorded; `git status` was clean when the wrapper was started (checked by hand), but nothing logged it |
| prompt version | `p8` | `summary.json` (`prompt_version`) of each arm |
| prompt sha256 | **unknown** | not recorded |
| model | **unknown** for these two runs | not recorded; the same stack's dev2 run records `/models/qwen35-4b/Qwen3.5-4B-Q4_K_M.gguf` |
| `items.jsonl` sha256 | `ce08d3a2d8694ae72be840f2dee76b0d31e02fbf0c8c749ce72a1a70e83f8ede` | `git show 2965fb5:…` (unchanged since) |
| `seeds.jsonl` sha256 | `4e0fdc545b5b8922fbdde179ac36f6f223e90213a62b7329b922de8bd1e6ea88` | same |
| learning `README.md` sha256 | `3be4cb967dd211b4d5809bd5436a3866949e1ed423ff3a6ae7a49ee9eba569e8` | same |
| `deploy/rules/profanity.yml` sha256 | `e5c1eabacf71b3bbf959579a0a8049eeaabaed619735a7a0c0a7052c060e1592` | same |

From Stage 12a on `python -m app.assistant eval-learning` writes `meta.json` itself (commit, dirty flag, prompt
version and sha256, model, the four input hashes above, knowledge flag, `min_cosine`).
