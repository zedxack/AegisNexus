---
name: "source-command-verify"
description: "Run lint, mypy and the full test suite, then summarize"
---

# source-command-verify

Use this skill when the user asks to run the migrated source command `verify`. Follow AGENTS.md.

## Command Template

Run, in this order, and do not stop at the first failure:

1. `make lint`
2. `make typecheck`
3. `make test` when the test stack is available. Check it with
   `docker compose --env-file .env -f deploy/docker-compose.yml ps`. If it is down, report
   that the test step needs `make up`. Respect any restrictions on the database or containers.

Then summarize in a short table: step, pass/fail, counts (tests passed/failed, mypy errors,
coverage %). For each failure, report the relevant error and its file and line where available. Redact
secret values before reporting any output. Do not fix anything unless asked; do not claim a step passed unless you saw its output.
