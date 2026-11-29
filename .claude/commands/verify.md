---
description: Run lint, mypy and the full test suite, then summarize
---
Run, in this order, and do not stop at the first failure:

1. `make lint`
2. `make typecheck`
3. `make test` (needs `make up` first; check `docker compose ps` and say so if the stack is down)

Then summarize in a short table: step, pass/fail, counts (tests passed/failed, mypy errors,
coverage %). For every failure quote the exact error lines with file:line. Do not fix anything
unless asked; do not claim a step passed unless you saw its output.
