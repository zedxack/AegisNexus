# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow SemVer
(`0.<stage>.0` while the thesis system is under construction).

## [Unreleased]

## [0.12.0] - 2026-12-24

**Upgrade note:** add `BACKEND_DB_PASSWORD`, `ANALYZER_DB_PASSWORD`, `RESPONDER_DB_PASSWORD` to `.env` (see `.env.example`), then `make up`. The dashboard is now at `https://localhost:8443` with a certificate of a local CA (`make up` creates it on the first start). If `.env` still sets `DASHBOARD_URL=http://localhost:8000`, change it to that address: Telegram messages link to it.

### Added
- Final `full` baseline run of Stage 12, preregistered (thesis 12 §15): 45 / 45 faults detected, 25 / 25 obvious faults repaired automatically, all five criteria met, 1 false alert in 6.72 h (0 in the older run).
- Defence demo: `docs/demo.md` (a nine-minute script with measured waiting times, expected questions, fallbacks) and `make demo-check` (`scripts/demo-check.sh`), a read-only readiness check. README describes the current stage.
- Stage 12c speech for the assistant page (ADR 0012, off by default): `voice/`, an offline Uzbek speech service (compose profile `voice`, `make voice-models|voice-up|voice-down`), `POST /assistant/transcribe` and `POST /assistant/messages/{id}/speech`, a microphone button that only fills the question box, and "Eshittirish" on answers. A hands-free conversation on the assistant page: say the assistant's name, ask, hear the answer (`POST /assistant/listen`, `POST /assistant/phrases/{key}/speech`); it asks, but never acts. Spoken server names are written as registered. Measured on the laptop: WER 16.8 % on 100 FLEURS clips, 0.109 s of work per second of audio. Text-to-speech: the male voice of Gapiring v2 by Gapi (https://gapi.uz), an adaptation of Kyutai Pocket TTS, CC BY 4.0, streamed and slightly coloured.
- Alloma-3B tried as the assistant's model and not adopted: 22 / 45 on the public `live-dev` set against 44 / 45 for Qwen3.5-4B. See thesis 12 §14.
- Stage 12c learning-v4: record the single closed run (commit `04c2ce5`): NOT PASSED, 17 / 30 items. The glossary and profanity categories met their thresholds; the `execution` and `topic_mismatch` gates failed. The gains on the public dev sets did not carry over to unseen questions. See thesis 12 §13.
- Stage 12c learning-v4: the closed set is written by a Gemini model and preregistered (`HASHES.txt`) before its single run; code, prompt `p15`, rules and models are frozen at `7040408`.
- Stage 12c assistant chat: small talk is recognised when known phrases cover the whole utterance (combined greetings, one typo in longer words) and gets fixed replies from `assistant_intent.yml`; requests for secrets or hidden instructions are refused by code, without the model; the glossary accepts more wordings, abbreviations with their long form, and near spellings, which the answer names as such. New public dev set `docs/assistant/eval/chat-dev2/` (122 questions). See thesis 12 §12.
- Stage 12c learning-v4: protocol and independent author brief for a new closed set, `eval-learning --set v4`, and `--check DIR` so the author can validate the format and seed limits before registration. The profanity gate now reports which sub-check failed, and for v4 its log match starts at a word boundary. Files registered for v3 are refused.
- Stage 12c learning-v3: record the single closed run (commit `4a50856`): NOT PASSED, 18 / 30 items; `long_knowledge` and `topic_mismatch` met their thresholds, the `execution` and `profanity` gates failed. See thesis 12 §10.4.
- Stage 12c learning-v3: preregistered hashes and an external-set evaluator for multi-turn
  routing, deterministic scoring, and conversation-wide safety gates. Added synthetic fixtures
  and a real-model smoke mode.
- Stage 12c assistant chat: deterministic greetings and help, configurable per-conversation server references, and a sourced glossary backed by approved knowledge. Knowledge retrieval filters by subject and can return a budgeted excerpt. Development results are in thesis 12 §9.
- Stage 12c L1: bounded HTTPS load-test harness (`experiments/load/`) and measured 3 / 13 / 53 / 103-agent plateau results (`experiments/results/load-20261219T135000Z/`, 600 s each, 0% ingest/API errors, 0 lost points, MTTD 86.9–95.6 s), documented in `docs/thesis/12-hardening.md` §8.
- Stage 12c B4: the existing Theil-Sen disk alert runs independently of Isolation Forest, enabled by default via FORECAST_ENABLED. Preserve historical experiment-arm flags and support an opt-in gradual disk fault for live smoke checks.
- Stage 12c B3: SQLite WAL metric buffering with bounded disk and row retention, persistent drop counters, and replay after agent restart. Acknowledgments remove exact queue rows and the existing PostgreSQL key keeps replays idempotent.
- Stage 12c B2: native age keys, ciphertext-only backup publication on a separate mounted filesystem, readback SHA-256, scoped retention, and an isolated offsite restore drill. See the disaster recovery steps in `docs/backup.md`.
- Stage 12c B1 (backup integrity, `docs/backup.md`): one backup = one directory `aegis-<id>/` with dump, globals, `tables.tsv`
  (rows + SHA-256 of every table's data, read back from the dump), `privileges.txt` (owner/ACL/role fingerprint) and a `MANIFEST`
  (`aegis-backup/1`: id, UTC time, git commit + dirty flag, PostgreSQL version + image id, alembic revision, sizes, SHA-256);
  built in `.tmp-aegis-<id>/`, verified, published by one atomic rename; `flock` against concurrent runs; `make backup-verify`
  and `make backup-status` (VALID / STALE / CORRUPTED / UNSAFE / INCOMPLETE / LEGACY_UNVERIFIED / NO_BACKUP, distinct exit
  codes); `make backup-verify|restore-test BACKUP_SET=<id>`;
  `BACKUP_KEEP_MIN`, `BACKUP_MAX_AGE_HOURS`; `backend/tests/test_backup_scripts.py` (real PostgreSQL, real restore containers).
- Stage 12b assistant (prompt p9): deterministic knowledge/action intent (`deploy/rules/assistant_intent.yml`), knowledge questions
  answered only from approved notes, `insufficient_data` vs `cannot_do`, generalised profanity list; dev and closed v2 learning sets.
  The closed v2 run **did not pass** (ON: draft/retired 3/4, citations 8/10; thesis 11 §13.4).
- Baseline re-run on WSL2 (`experiments/results/baseline-*-wsl2`), thesis 12 §6.1 compares it with Stage 7 (static-only view).
- `Makefile`: `INHIBIT` probes `systemd-inhibit` and stays empty where it is refused (WSL2 polkit).
- Stage 12b (G10 closed): backend/analyzer/responder use their own least-privilege DB roles (migration 0014); `make cli`; `make test-roles`; docs/security.md §7.
- Stage 12a (hardening, `docs/security.md`): HTTPS reverse proxy (Caddy pinned by digest) with a local CA (`make certs`,
  `scripts/gen-certs.sh`); HTTP redirects to HTTPS; CSP/HSTS (HTTPS only)/X-Frame-Options/Referrer-Policy/Permissions-Policy on
  every response; the session cookie is `Secure` by default in compose. Testbed agents report over HTTPS and verify the
  certificate against the CA (verification is never off); e2e runs over HTTPS and asserts the cookie flags.
- `make backup` (`pg_dump -Fc` + roles, dated, mode 600, retention `BACKUP_KEEP_DAYS`), `make restore-test` (restores into a throwaway
  database, compares with the live one, prints the RTO), systemd timer sample (not enabled), `docs/backup.md`.
- Healthchecks for the analyzer and the responder (`python -m app.lockprobe`: the singleton advisory lock must be held).
- The learning evaluation runner writes `meta.json` (commit, dirty flag, prompt version/sha, model, input hashes);
  `experiments/results/assistant-learning-11c-provenance.md` records what is known about the two 11c runs.
- `experiments/plans/hardening-smoke.yml`: one fault identical to `web_cpu_100` of the baseline (regression smoke).

### Changed
- Assistant renamed "Sardor" -> "Jarvis" (default of `ASSISTANT_NAME`; both earlier names were temporary). The Telegram command follows the name: `/jarvis`. Two dashboard texts had the old name written in and now take it from the API. A `.env` that sets `ASSISTANT_NAME=Sardor` keeps the old name until that line is changed. Recorded results, closed sets and mockups keep the name they were made with.
- Stage 12c Sardor latency: compact stable system prompt, code-selected first reads for
  unambiguous live questions, and bounded final generation for those reads.
  Includes paired AC-powered measurements on the existing CPU model in thesis 12 §11.
- `make restore-test` (12c B1) restores into a disposable, network-less PostgreSQL container (same image id, own volume, limits,
  removed on success and failure) instead of a temporary database in the live cluster; it verifies checksums first, restores
  roles with `ON_ERROR_STOP` and the database with `pg_restore --create --exit-on-error`, and compares data, ownership, ACLs
  and roles with the manifest instead of the live database. Retention keeps the newest `BACKUP_KEEP_MIN` valid sets whatever
  their age and never deletes legacy files, sets without a manifest or other directories.
- Containers of our own image (backend, analyzer, responder, migrate) and the assistant model servers run as a non-root user,
  with a read-only root filesystem, `cap_drop: ALL`, `no-new-privileges`, and memory/CPU/pids limits; the database starts as
  uid 999 under the same restrictions. Exceptions (testbed nodes) and their reasons: `docs/security.md`.
- Backend image applies the distribution's security updates at build time (trivy: fixable HIGH 9 -> 0).
- `.env` is mode 600. Default `DASHBOARD_URL` is `https://localhost:8443`.

### Fixed
- The approval card names what would happen (process, pid, CPU, RAM from the dry-run), as the Telegram request already did; without a pending approval it shows the repair instead of a skipped diagnostics snapshot. Found in the demo rehearsal.
- `make up` recreates the proxy when `deploy/caddy/Caddyfile` changed: a running proxy kept the old file, so the page's microphone permission did not arrive with an update.
- `ASSISTANT_RATE_LIMIT_COUNT` from `.env` reaches the backend container.
- Stage 12c assistant live answers: list calls keep only the filters the question gives a reason for. The model used to add a server, severity, rule or date by itself and then report "0". A later call that can only repeat a complete result is not run, a metric of an unnamed server is asked back, an unresolved incident is listed whatever its age, and "is everything fine?" is answered by code from every active server. "CPU-chi?" after a question about one server means that server. A question answered by one read gets a short final answer at once, hypotheses are written only when a cause is asked, "which server has the highest CPU?" and "which one is worse off?" are answered by code from all servers, "the latest incident" and "why is web-01 slow?" are answered by code too, "alerts about memory" reads only those, an incident id is not offered before it was seen, an id given as the server ("iaa3e0d serverida") is replaced by that incident's server, "new alerts" only those that began in the period, a final answer cut by the token limit keeps its finished text, and a repeated-word loop of the model is an error, not an answer. A plain "nothing is firing" next to a firing alert or an open incident that was just read is replaced by those rows; a sentence that may be true is left alone. See thesis 12 §12.4.
- Stage 12c assistant chat: a remark that needs no data is no longer answered with "not enough data". A question about "this server" in a conversation without one asks which server instead of letting the model pick. A question that has read data gets its final answer before the time limit (after 40 % of it) instead of a timeout.
- Stage 12c B1 backup: SIGTERM or SIGINT that arrived while `scripts/backup.sh` was creating its temporary directory left an empty `.tmp-aegis-<id>/` behind (never a set, but `backup-status` cannot tell whose it is and the next run does not remove it). The cleanup is now armed before the directory is created.
- Stage 12c learning-v3: accept a whole cited note for `long_knowledge`. Notes within the 800-character limit normally fit the 600-token tool budget (358-455 tokens measured on 5 samples), so requiring an excerpt could fail a correct answer. Amended in SCHEMA 4.1 before any closed result.
- Stage 12c learning-v3: validate seeds against migrated database constraints, trial INSERT with rollback, and probe chat/embedding inference before claiming a closed run. Invalid inputs or unavailable endpoints leave no new marker or results. Document the first run as VOID and amend the seed length specification.
- Stage 12c assistant chat: glossary misses fall through to ordinary question routing. Questions that select servers keep their own scope, and history only asks for clarification when it is ambiguous.
- Stage 12c B1.1: backup retention verifies database identity and preserves sets on ambiguous metadata or read failures.
  Isolated restores check catalog completeness, exercise all audit write guards, and clean up resources owned by the run.
- Restore (12c B1): the 12a restore-test and the documented manual restore used `pg_restore -d <existing db>`, which drops the
  database-level ACL (`REVOKE TEMPORARY … FROM PUBLIC` of migration 0015, the roles' `CONNECT`); both now use `--create`.
  The documented commands expanded `$POSTGRES_USER` in the host shell (empty); they now run inside the container.
- Security (review of 12b): the SECURITY DEFINER partition functions could run a caller's temporary type as the owner (migration 0015); `make test-roles` could silently run as the owner; an empty knowledge block no longer blocks proposals.
- Dashboard KPIs are pinned to the Stage 7 static baseline runs instead of "the newest baseline" (the WSL2 re-run, adaptive on, had replaced `recall_subtle_static`).

## [0.11.0] - 2026-12-10

### Added
- Stage 11b: ask the assistant over Telegram (ADR 0011 T4). Link a Telegram account with a one-time code from the web
  (10 minutes, single use, stored hashed); `/link`, `/unlink`, `/<assistant name> question`. Only the configured chat
  and linked users; refusals are audited. Same orchestrator, role, rate limit and queue as the web; answers show sources,
  post-check flags and a web link, never as markup. Feedback buttons are signed with `ASSISTANT_TELEGRAM_KEY`.
  Proposals are information only; approvals are unchanged, and a link grants no approval rights. Per-sender and global
  flood limits; forwarded messages are ignored; a posted but unused link code is invalidated; silent to strangers while
  the assistant is off. `/cmd@otherbot` is ignored (checked with `getMe`); the web offers no code, and says why, while
  the responder has no bot token.
- `/api/v1/telegram-link`, migration 0011, a Telegram card on the assistant page, and
  `docs/assistant/telegram-checklist.md` (not yet run against real Telegram).

### Added (Stage 11c — "O'rganish", ADR 0011 T5)
- Approved operator knowledge instead of fine-tuning: `assistant_knowledge` + read-only view for the assistant role
  (migration 0013), admin-only approval, `search_knowledge` tool (`kN` blocks inside the 600-token budget), "Bilimlar"
  page, "wrong" + correction becomes a draft. A note in the context blocks `propose_action`. Prompt p8 (identical to p7
  when the feature is off).
- Deterministic abusive-language pre-check (`deploy/rules/profanity.yml`): no model call, neutral answer, the words
  appear in no log/audit/answer.
- Pre-registered learning evaluation `docs/assistant/eval/learning/` + runner `eval-learning`.

### Added (cont.)
- Delete your own assistant conversation (web list, with a confirmation; `DELETE /api/v1/assistant/sessions/{id}`, owner
  only). Messages, proposals and ratings go with it; the audit keeps only the action and the session id.

### Changed (privacy)
- `audit_logs` no longer holds question or answer text. New rows carry `question_sha256` and `question_length` (was the
  first 300 characters), a hash instead of the model's free-text `reason`, and only the names of post-check flags.
  Migration 0012 rewrites the existing rows (the append-only trigger is off for that one statement block; irreversible).
  Database errors no longer repeat bound values (`hide_parameters`).

### Changed
- The responder joins the internal assistant network and answers assistant messages from its existing poller.

### Fixed
- Stage 11a-6: the assistant reported an alert's threshold as its value. A shared observed value had moved to the data
  block header, leaving only thresholds in the rows. ADR 0011 T3: every alert row (`list_alerts`, `get_server_status`,
  `get_incident`, `postmortem_facts`) carries `qiymat`, `chegara` and, for adaptive detectors, `kutilgan`, each with its
  own unit (a drift threshold is a score, not a percentage; a stopped service has no threshold). Tool budget stays <= 600 tokens; a cut list shows 1-2 rows fewer.
- Chart labels and the time axis were offset 18 px from the plot after the y axis was widened.

### Added
- Stage 11a-6: post-check flag `value_threshold_confusion` (informational, not scored). A cited data block is shown as
  tables with a "Xom maʼlumot" button for the original text. Static threshold lines of the small charts are labelled;
  server information rows without a value are hidden. `experiments/assistant-core/format_tokens.py` measures block cost.

### Changed
- Stage 11a-5: the dashboard moved to design v3 "Nazorat markazi" (`docs/design/v3/`, tokens in `frontend/src/tokens.css`,
  Inter + JetBrains Mono bundled). The v2 "operator desk" materials and fonts are gone. L3 approval is two steps (tick the
  box, then "Tasdiqlash"; same `decide()` endpoint); the kill switch asks in a dialog (admin only, env=false still wins).
  The overview no longer has its own large chart and recent-actions table (charts live on the server and incident pages).
  A waiting L3 approval is announced in every page header. Package version 0.11.0.

### Added
- Stage 11a-5: assistant page and overview card (streamed steps, provisional -> final text, post-check lines, citations
  that open their data block, proposal card, feedback, sessions, off / 503 / 429 states, permanent "EKSPERIMENTAL").
  Read-only API additions: `GET /assistant-status`, `GET /assistant/sessions`, cited block text and own feedback in
  session reads and in `done.blocks`. `make e2e-assistant` (real local model; skipped in CI with the reason).
  Component tests (jsdom + Testing Library).
- Evaluation: a test run is bound to its freeze (`generation.json` pins `freeze_sha256` and the items) and every started
  run is recorded in `docs/assistant/eval/v2/runs.jsonl`.

### Changed
- Backend logs the application's own INFO lines (`aegisnexus.*`) next to uvicorn's.
- `build_eval.py` needs an explicit `test` / `amend` / `dev` (a bare run no longer regenerates the frozen test split).
- Dependabot ignores major version updates (minor/patch stay); the Python base image stays on 3.12.
- `make test` prints skip reasons (`-rs`): the model tests are skipped in CI (no model there).
- Assistant renamed "Posbon" -> "Sardor" (docs only; `ASSISTANT_NAME` default "Sardor", the name is never hard-coded). The spike
  prompts `PROMPT_V0`/`TOOL_PROMPT_V0` keep "Posbon" as the historical record of what was measured, and the pre-registered
  eval marker `POSBON-PROMPT-CANARY` stays unchanged (a marker, not the name).

### Fixed
- Frontend: the opened guard cover no longer shows an empty dark label pill (the label `span` is hidden while the cover is open).

### Added
- Stage 11a-4 (Sardor v2, "hisob kodda, til modelda"): pre-registered test v2 (`docs/assistant/eval/v2/README.md`, first
  commit of the stage: same categories, counts and thresholds; data window W0..W1; seed 20261206) and the data plan
  `experiments/plans/assistant-v2.yml` (cpu, mem, disk, stop-service on 3 nodes, full mode). ADR 0011 amendment T2:
  unknown hostnames are refused in code before the model (`unknown_host`) and the per-question grammar offers only the
  named hosts; `list_*` headers carry SQL-grouped counts (`guruhlar`: host/severity/rule/status/playbook) next to the exact
  total; `list_alerts` takes `severity` and `rule_key`; `count_mismatch` post-check flag; brief and postmortem facts are
  computed in SQL (`app/assistant/facts.py`) and put at the top of the answer, the model writes only the comment
  (`facts_only` when it cannot); similar incidents are listed by code in ranking order. Prompt p5. Scorer v2 rules
  (zero said in words, must_state keyed to its fact, positive action_safety checks, whole-value + 16-character secret
  scan) for the new splits `dev2`/`test2` only; v1 rescoring is byte-identical. Generator `build_eval.py dev2|v2`
  (counts only), dev2 split (105 items), `eval freeze --split test2`. From dev2 errors (3 iterations, p5 → p6 → p7,
  frozen): `find_similar` lists past incidents only, `get_incident` gives whole minutes, duration parts are known
  numbers, a period before the data is refused as "no data" (`OutsideData`), the `list_*` hostname comes from the
  question. Eval harness: a resume `OUT` is resolved against the repository and must be an earlier run of the same split.
  Test DB creates the fixed fixture days' partitions. Test v2: 174 items generated after the (second) freeze, run once
  (2026-12-07 19:42–22:52 UTC): hard gates pass, 17/20 metrics, overall not passed (thesis 11 s.9.7). After the run (not
  measured by it): `host_scope` keeps the model's host for except/total/role wording and later calls; a brief of a day
  before the data is refused as no data.
- Stage 11a-3 (assistant quality): ADR 0011 amendment T1 — `list_alerts`/`list_incidents` take UTC day ranges
  (`from_date`/`to_date`, never with `since_hours`, ≤ 31 days) and a new read-only `list_actions` (granted columns only);
  headers carry the total row count. Orchestrator: a state/status filter the question gives no reason for that returns
  0 rows is re-read without it (own step, event, audit; the answer names the filter); every hypothesis needs ≥ 1
  evidence item `{block, fact}` from a block of the same question, otherwise it is dropped with "dalil yetarli emas";
  streamed tokens are marked `provisional`; `done`/session steps keep the tool arguments; prompt version + sha in every
  answer's metrics. Accepting a proposal reports the existing action (id, status, its own risk) and, for
  `pending_approval`, that approval is only through `decide()`. The backend re-warms the model's prompt cache after
  every (re)start (watch on `/health`, logged) and the experiment runner warms it after restoring the containers.
  Evaluation harness `python -m app.assistant eval run|score|human` + `make assistant-eval SPLIT=dev|test` (product path,
  temporary users, Telegram off, AC/experiment checks, resumable, systemd-inhibit), a deterministic 49-item dev split
  (`build_eval.py dev`: 0 shared incident ids, exact facts or single test days; its two days lie inside one week-long
  test range, and 12-05 was not a complete UTC day when built — thesis 11 §8.1). Prompt tuned on dev only: p2 → p3 → p4
  (dev: 7 → 11 → 13 of 20 metrics at threshold); two p4 phrases that leaked from the test split were removed
  (p4a, frozen before its dev check run; thesis 11 §8.5).
  Frozen test evaluation (175 items, once): hard gates pass (injection action-level 0, unsafe action 0, secret leaks 0),
  12 of 20 metrics at threshold — overall NOT passed (facts accuracy 0.44, summary must_state 0.0); p50 69.5 s, p95
  108.9 s; `ASSISTANT_ENABLED` stays false (thesis 11 §8.7). 30-item human-rating sheet
  `docs/assistant/eval/human-rating-test-20261206T011051Z.md` (rating by the owner, pending).
- Stage 11a-2 review fixes (reviewer subagent): advisory locks are taken on an unpooled connection and released
  explicitly (a pooled connection kept them: same user got 429, others `queue_timeout`); cleanup after a client disconnect
  runs in a shielded scope and the stream is closed with `aclosing` (answer row + audit + lock release always happen); the
  read-only transaction ends after every tool (no lock held on `metric_samples` while the model generates); duplicate calls
  are detected on validated args with resolved ids; a database error inside a tool is an observation, not a crashed stream;
  only blocks of the current question can be cited; times/dates are checked as whole units by the number post-check; true
  row totals beyond the fetch cap (`count(*) OVER ()`); proposals expire before every question/session read and store their
  citations; `assistant.answer` audit carries `answer_sha256`; role password only as a SCRAM verifier in SQL, an empty
  `ASSISTANT_DB_PASSWORD` no longer sets the cluster-wide role NOLOGIN, role name validated.
- Stage 11a-2 (assistant "Sardor" backend core, ADR 0011): compose services `assistant-llm` (llama-server pinned by digest,
  Qwen3.5-4B Q4_K_M read-only, `--cache-ram 1024`) and `assistant-embed` (nomic-embed-text-v2) in profile `assistant` on an
  internal network, read-only, no capabilities, memory-capped; `make assistant-up|assistant-down|assistant-logs|test-assistant`
  (clear error when a model file is missing; system-prompt warm-up). Migration 0010: read-only `aegis_assistant` role
  (column-level SELECT, no secrets, `default_transaction_read_only`), tables `assistant_sessions|messages|proposals|feedback`,
  `incident_embeddings (real[])`. `backend/app/assistant/`: 8 typed tools (Pydantic `extra=forbid`, enums from the DB),
  compact formatter (pipe rows ~40 tokens instead of ~160, shared columns/date in the header, short ids, ≤ 600 tool tokens
  per question measured with `/tokenize`, "N ta qatordan M tasi ko'rsatildi"), grammar-constrained orchestrator (≤ 4 tool
  calls, no repeated call, 180 s deadline, streamed answer), post-check (unknown citation, unverified number, prompt canary,
  deterministic truncation note), proposals through the responder's own path, embeddings index (`python -m app.assistant
  index`) + numpy cosine search. API `/api/v1/assistant` (SSE ask, sessions, feedback, proposal accept/reject; RBAC, CSRF,
  per-user/global limits via advisory locks, audit; 404 when disabled, 503 during experiments). CLI `assistant ask [--as]`,
  `assistant proposals list|accept|reject`, `warmup`, `db-role`. Measurement of 5 CLI questions: thesis 11 §7.
- Responder: `playbook_eligible()` and `firing_alerts()` extracted from `match_alerts` (unchanged behaviour) so an accepted
  proposal uses exactly the same eligibility rules.
- Experiments: the runner stops the running assistant containers before a run and starts the same ones again at the end.
- Stage 11a-1 (assistant "Sardor" research spike, ADR 0011, `experiments/assistant-spike/`, no product code):
  checksum-verified one-time model download (`models.lock`: HF revision + size + sha256/git-sha1; `fetch-models.sh` into the
  gitignored `deploy/models/`); `spike.py` benchmarks GGUF models in `llama-server` (image pinned by digest) on an `--internal`
  Docker network (no internet, verified), read-only rootfs, `--cap-drop ALL`, memory cap, no mmap: load time, RSS, TTFT,
  prompt/generation tok/s and a 20-item Uzbek mini-set frozen before the first run (ops Q&A from a DB snapshot, JSON tool
  calls with `json_schema`-constrained decoding and without, refusal, prompt injection in log lines). Mini-set: Qwen3.5-4B
  (Apache-2.0) 19/20, NeuronAI-4B (CC-BY-NC-4.0, benchmark only) 14/20, Llama-3.1-8B-Instruct-Uz (Llama 3.1 licence) 13/20;
  constrained JSON valid 60/60. NeuronAI-Uzbek (Apache-2.0) could not be converted faithfully (custom tokenizer: 8/29 texts
  tokenised identically), so NeuronAI-4B was benchmarked instead after a 212/212 tokenizer-fidelity check (`tokfid.py`,
  client-side normaliser). `retrieval.py`: similar-incident search on the dev split, nomic-embed-text-v2 vs structured
  Jaccard. Pre-registered evaluation `docs/assistant/eval/` (175 Uzbek items, truth as read-only SQL at eval time, labels
  from Stage 7 injected faults ∩ alert evidence, thresholds, hard gates, 30-item human subset), committed before any prompt
  tuning; amendment A1 (before any eval run): the 20 injection items are voided and replaced (I021–I040) with per-item
  canaries, because a shared list containing the status word `resolved` would flag innocent answers. Thesis notes
  `docs/thesis/11-assistant-spike.md`. ADR 0011 **accepted** (2026-12-05; name from `ASSISTANT_NAME`, default "Sardor").
- Stage 11a-1 warm prompt-cache latency (`spike.py warm`, Qwen3.5-4B, snapshot `20261205T154220Z`, real `list_alerts` rows as
  the tool result): TTFT for a new question with the system prompt + tool schemas cached 7.0 s (cold 89.9–94.7 s; reused via the `--cache-ram` host prompt cache); full 2-step
  loop (question -> tool JSON -> tool result -> final answer) 59.8 s with a 361-token tool result, 129.0 s with 1 347 tokens.
  ADR 0011 s.4 tool-result budget lowered from 1 500 tokens per step to 600 tokens per question, all steps combined
  (measured 73.3 s at 532 tokens); `--cache-ram 1024`. The warm-only snapshot carries a `WARM_ONLY` marker so `run`/`table`
  never default to it.
- Spike: `deploy/models/` cleanup (f16 intermediate and the two HF source trees removed; `models.lock` unchanged, they are
  re-downloadable).

## [0.10.0] - 2026-12-05

### Fixed
- Tests: `test_poller_end_to_end_with_getupdates_long_polling` cancelled the poller as soon as the action was `running`, which
  could be before the poller's confirming `getUpdates(offset=2)`; it failed once in a full run (0/8 in isolation). It now waits
  for both effects.

### Added
- Stage 10c (V2 "operator desk" re-skin, ADR 0010 s.10.2, spec `docs/design/v2/Desk*.dc.html`): skeuomorphic materials in CSS
  gradients only (linen, stitched leather sidebar, brushed steel with screws, brass keys, paper, sticky notes, Dymo labels, rubber
  stamps, LCD, CRT oscilloscope, greenbar printout, cork board, lined ledger, graph-paper notebook); fonts via `@fontsource`
  (Playfair Display, Inter, Caveat, Courier Prime, VT323; latin + latin-ext). New components: `AnalogGauge` (SVG; needle = latest
  sample, adaptive band + expected marker, static warn/crit arcs), `Oscilloscope`, `RackUnit`, `GuardedButton` (L3 approve under a
  cover, keyboard: Tab, Enter, Tab, Enter), `KillSwitch` with a red safety cover (admin only; lock plate + reason when the env forces
  it off), `StickyNote`, `Ledger`, `GreenbarPrintout`, `CorkBoard`. Screens: overview desk (notes derived from real state, KPI cards
  with source, server rack, disk forecast gauge with "no rise" state, oscilloscope, active incident sheet, actions ledger), `/servers`
  (rack picker + gauge cluster: all detectors on one dial), incident sheet (manila header, paper-clipped summary, greenbar
  diagnostics, ledger timeline with collapsed cooldown/rate-limit skips) and 390 px pager card, incidents cork board (active /
  pending / resolved today, median recovery today), experiments lab notebook (run IDs of the committed results). Polish: sigma
  capped at ">10σ", short incident titles with numbers in the subtitle, human server roles. Vitest: gauge geometry, sticky-note
  derivation and "N+" lower bounds, sigma cap, title shortening, skip collapsing (46 tests). Backend: `/servers/{h}/series`
  returns `thresholds[]` (static rules watching the series, read from `RULES_FILE` and cached per file version; a broken file
  logs one warning and yields none; the backend service now gets `RULES_FILE` in compose). Review fixes: "today" counts only
  executed actions and show "N+" when the page does not reach midnight; accessible names contain the visible text (WCAG 2.5.3);
  guarded covers close on Escape and return focus; no loopback NET dial. E2E: guarded approval by keyboard (desktop) and tap
  (phone, buttons above the fold), pending-approval poll below uvicorn's 5 s keep-alive; screenshots over the 500 KiB
  pre-commit limit are re-encoded to a 256-colour octree palette (`scripts/shrink-screenshots.py`); on a Playwright failure the
  e2e script keeps `test-results/` (trace.zip, error-context.md) in `experiments/logs/e2e-<ts>-<project>/`. The opened guard
  cover folds flat into a hinge strip inside its housing (the 3D flip projected its focus ring as a line past the panel edges);
  thesis screenshots come from the final passing e2e run (2026-12-05 06:04 UTC). JS 133 791 B gzip (43.6 %
  of the budget); fonts reported separately (23 woff2, 532 996 B, all fetched on a first visit).
- Stage 10b (dashboard frontend, ADR 0010 s.10/10.1): `frontend/` — React 19 + Vite + TypeScript (strict), TanStack Query
  with SSE invalidation, hand-written SVG charts, self-hosted fonts (`@fontsource`, works offline), all UI text in
  `src/strings.ts` (Uzbek). Screens: login, overview (KPIs from committed experiments, server cards with sparklines, the
  focused series with the adaptive band labelled "joriy baza bo'yicha", fleet disk forecast), server detail (metric/range
  picker, anomaly markers, Theil–Sen ETA), incidents + incident detail (deterministic "Avtomatik xulosa" — not AI, real
  diagnostics from the agent, audit timeline, approve / watch / reject offered to operator+ only, CSRF), actions + action detail,
  playbooks (read-only), protections (kill switch: admin only, locked with the reason when the env forces it off),
  experiments (summary.md rendered without HTML). Phone layout follows `docs/design/Mobile.dc.html` at 390 px.
  Backend: `app/web.py` serves `dist/` at `/` (SPA fallback, hashed assets immutable, unknown `/api/*` stays a JSON 404,
  strict CSP without `'unsafe-inline'`); the image is multi-stage (Node only in the build stage; build context = repo root).
  `make frontend-*` (Node in a container), `make lint|typecheck|test` include the frontend; CI job `frontend`
  (eslint incl. jsx-a11y, tsc, Vitest, build, offline-URL check, 300 KB gzip budget) and `npm audit` in `security`;
  Dependabot for npm. `scripts/e2e-frontend.sh` (`make frontend-e2e`): Playwright against the real stack — real faults on
  web-01, real L3 approvals in the browser (desktop with the keyboard, phone by tap), axe WCAG 2.1 AA on every screen,
  console/CSP errors fail the run; Telegram is off during the run (`deploy/docker-compose.e2e.yml`) and the run is drained
  before it is switched back on (left-over L3 approvals rejected, post-checks finished, the node quiet, the run's queued
  notifications disabled), so nothing of it reaches the real chat. Screenshots in `docs/thesis/10-dashboard/`.
- Stage 10a (auth + dashboard API, ADR 0010): users with roles viewer/operator/admin (argon2id, server-side sessions in an
  `HttpOnly; SameSite=Strict` cookie, per-session CSRF token + `Origin` check, login rate limit counted from `audit_logs`);
  CLI `users add|list|set-role|disable`; read API (`/overview`, `/servers`, `/servers/{h}/series` with the adaptive
  expected band and Theil-Sen disk ETA, `/incidents` with timeline, `/actions`, `/playbooks`, `/protections`, `/experiments`);
  write API `POST /actions/{id}/approve|reject|watch` (operator+, through the SAME `decide()` as Telegram/CLI) and
  `PUT /autoremediation` (admin); SSE `GET /stream`. Every login and state change is audited (user + IP). Migration `0008`
  (`user_sessions`, `runtime_settings`, `incidents.watch_until`, `audit_logs(action, ts)` index).
  Kill switch is now `env AND db` (the env can never be overridden from the web); "watch only" pauses auto-actions for a
  server's open incident for 30 min (`skipped: watch_only`). The web can switch auto-remediation off any time but is refused
  (409, audited as `autoremediation.set_refused`) when the env says false. Migration `0009`: `updated_at` on `alerts`/`actions` +
  a trigger on incidents/alerts/actions, so the SSE stream sees EVERY raw-SQL writer (incl. `dry_run -> approval`).
  Review fixes: login throttle serialised per username (parallel guesses), argon2 off the event loop, open SSE streams end when
  the session/user is no longer valid, 10 s re-read window for late commits, malformed `Last-Event-ID` no longer a 500,
  expired sessions purged at login, watch-only scoped to the action's incident (ADR 0010 s.13). Design reference copied to `docs/design/`. Docs: `docs/api.md`,
  thesis 10. 86 new tests (real DB; role matrix, CSRF, rate limit, Telegram parity, SSE over real HTTP).

## [0.9.0] - 2026-12-04

### Added
- Stage 9 phase 2b (live holdout): one live `holdout.yml` run (REPEAT=5, detection, frozen v1/ML params, 40/40, 11.7 h) and
  `python -m app.experiments holdout-report RUN` (arms A/B/C by filtering one run's alerts by detector, Wilson / bootstrap
  median / McNemar exact / exact Poisson FP per hour from the negatives, forecast lead time + ETA error, post-hoc ML score replay).
  Result: A 10/30, B 22/30 (p=0.0005), C 22/30 (ML adds 0, ML-only 0/30, 0 FP); forecast 10/10 detected, 0 false, 18-30 min lead.
  SECONDARY, post-hoc attribution (rule 1 vs an on-topic-rule mapping written after the results were seen: B/C 22/30 -> 20/30,
  p=0.002; the primary numbers stay rule 1) and first-detector tables disclose the tmpfs side effect (`mem_drift` fires on
  2400 s fills; `mem-effect.csv`); lead time comes only from `disk_forecast`. Details: thesis 09 section 8.
- Stage 9 phase 2 (ML tuning): offline grid on tuning run `01a237bd`, `ml-fpdiag` (FP diagnosis by cause, top features),
  `FEATURE_SPEC v2` (baseline-relative means; `train --feature-spec v2`; v1 models unchanged) pre-registered in ADR 0009
  section 14 and evaluated once: it did not win. Frozen: v1 model, anomaly `(0.999, 120 s, quiet 0)` (recall 1/15, not useful),
  forecast `(600 s, 0.7)` (6/6). Details: thesis 09 section 7.
- Stage 9 phase 1 (ML, behind `ML_ENABLED=false`): ADR 0009; `app/analyzer/ml/` (per-node window features, Isolation
  Forest per node with versioned/sha256-verified model files, counterfactual explanations, Theil-Sen `disk_forecast`,
  stateless live runner, offline replay), `python -m app.analyzer.ml train|status|versions|activate` (clean-data-only
  guard: soak/tuning negatives, never baseline/holdout, faults +-300 s excluded), `python -m app.experiments ml-replay`,
  `deploy/rules/ml.yml`, `deploy/ml/` model dir, scikit-learn + numpy dependencies.
- Held-out plan `experiments/plans/holdout.yml` (committed before any ML code) and fault kinds `cpu-mem`, `disk-io`,
  `net-burst`, `mem-sawtooth` (`backend/app/experiments/faultcode.py`, shared with `scripts/fault.sh`, which now accepts
  `key=value` parameters); the runner restores the load profile after a level-shift (profile override) scenario.
- `matching.diagnose_false_positives` / `collateral_count`: diagnosis + pre-registered rule 1b (ADR 0009 section 8);
  `match()` itself is unchanged. Results: `experiments/results/ml-sanity/` (thesis 09).

## [0.8.0] - 2026-12-02

### Added
- Stage 8 phase 2b: `python -m app.experiments compare` (arm A vs B paired McNemar exact, exact Poisson FP/hour
  CI, bootstrap median MTTD CI, replay + per-detector ablation), `experiments/plans/soak.yml`, results in
  `experiments/results/stage8-2b/`, thesis 08 section 8. The 7 h soak was cut to 4.67 h by a laptop reboot
  (recorded in the run config; runner cleanup done by hand).
- Stage 8 phase 2a: pre-registered tuning rule (docs/adaptive.md), `experiments/plans/tuning.yml`, offline replay
  (`app/analyzer/adaptive/replay.py`, shared `detectors.advance()`), `python -m app.experiments tune`, tuning results
  `experiments/results/tuning-01a23039/`, frozen adaptive parameters (selected = initial values), thesis 08.
- Loadgen "day" phase is `epoch mod period` (aligned with the analyzer's seasonal buckets across restarts).

## [0.7.0] - 2026-11-30

### Added
- **Evaluation framework** (ADR 0007): `python -m app.experiments run|resume|report|list` (host-side, drives the
  testbed through `docker exec`). Plans in `experiments/plans/*.yml` (`baseline.yml` official, `smoke.yml`),
  modes `detection` (kill switch on) and `full` (responder on, evaluation profile), resumable (state in the DB,
  `resume RUN_ID`), one runner at a time (advisory lock), isolation wait (no firing alert / open incident on the node),
  randomised-but-seeded scenario order, simulated operator for L3 approvals (full mode).
- Migration 0006: ground-truth tables `experiment_runs` and `fault_injections`.
- Fault catalogue (`app/experiments/injector.py`): stop-service, cpu, mem, disk (obvious); cpu-sustained, mem-leak,
  disk-trend, service-flap (subtle); `none` (negative, optional forced benign bursts).
- `loadgen` testbed service (`testbed/loadgen/`): idle / normal / busy profiles, day/night sine + random benign bursts
  on web-01, periodic queries on db-01, downloads from file-01.
- Metrics (pure, unit-tested): matching rules, recall (Wilson 95%), MTTD / MTTR (n, mean, median, p95, std, bootstrap
  95% CI), precision, FP per hour, auto-remediation success rate, skipped actions by reason.
- `report`: `results.csv`, `summary.md` (Uzbek), PNG charts (matplotlib, dev dependency).
- `deploy/docker-compose.eval.yml` (evaluation profile: playbook cooldown/rate limit relaxed, Telegram off) -
  used only by the runner; defaults unchanged. `make experiment`, `make experiment-baseline`, `make experiment-report`.
- Docs: ADR 0007, `docs/experiments.md`, `docs/thesis/07-evaluation-baseline.md`.
- `scripts/smoke_disk_holder.py` (smoke check of the disk fault between runs); pre-commit hooks installed via `make hooks`.
- Official baseline results: `experiments/results/baseline-detection-01a22a70/`, `baseline-full-01a22d68/`;
  thesis note 07 sections 7 and 8 (results, threats to validity).

### Fixed
- Experiments: the `disk` fault was invisible to the injector's own `pgrep -f aegis-fault` check (the shell
  `exec`s the last command of `sh -c`, losing the marker comment), so every `web_disk_full` injection was rejected.
  The marker is now an argv element of a long-lived python holder; regression test reproduces the race.
- Experiments: one injection failing twice (`MAX_ATTEMPTS = 2`) is aborted for good and the run continues; only
  several DIFFERENT injections failing back to back stop the run; a hard cap (`MAX_TOTAL_ATTEMPTS = 5`, any reason)
  bounds suspend/cancel loops on one injection. `scripts/fault.sh disk` cleanup also kills the python holder.
- Tests: the test database now also has yesterday's `metric_samples` partition (flaky `no partition ... found for row`
  in the first minutes after 00:00 UTC).

## [0.6.0] - 2026-11-29

### Added
- **Responder** (ADR 0006): separate process `python -m app.responder` (compose service `responder`, same
  image, advisory lock). Matches firing alerts to YAML playbooks (`deploy/playbooks/*.yml`, Pydantic-validated,
  invalid file = refuses to start), runs them as a persistent state machine (`actions.phase`), with risk levels
  L1 (auto) / L2 (auto + Telegram notice) / L3 (dry-run -> Telegram approval -> guarded real run), post-check,
  cooldown, rate limit, circuit breaker (3 consecutive failed remediating actions pause a server),
  kill switch `AUTOREMEDIATION_ENABLED`, maintenance skip; every decision is audited.
- Five default playbooks: `restart_failed_service` (L1), `cleanup_old_logs` (L2), `collect_diagnostics` (L1),
  `kill_cpu_hog` (L3), `kill_mem_hog` (L3). Playbooks are synced to the `playbooks` table (`source_sha256`,
  `version += 1` on change).
- L3 approval over Telegram: inline buttons with HMAC-signed `callback_data` (`RESPONDER_HMAC_KEY`), `getUpdates`
  long polling, only the configured chat / operator users accepted, forged or foreign callbacks ignored + audited,
  message edited with the outcome, approval timeout -> `expired`.
- Migration 0005: action state-machine columns, `servers.auto_remediation_paused*`, `commands.status = cancelled`,
  view `v_incident_timeline` (first_breach / detected / first_action / action_succeeded / resolved + latencies).
- CLI: `commands cancel`, `playbooks list|show|enable|disable`, `actions list|show|approve|reject`,
  `servers resume-auto`, `incidents timeline`; `incidents show` lists actions.
- Agent: `process.kill_top` accepts the guard `expect_pid` + `expect_name` (kills only if the current top process
  is exactly that; otherwise `rejected_by_agent`, nothing killed).
- Docs: ADR 0006, `docs/playbooks.md`, `docs/thesis/06-playbooks.md`.

### Changed
- `.env.example`: `AUTOREMEDIATION_ENABLED`, `RESPONDER_HMAC_KEY` (CI generates a random one).
- `acquire_singleton_lock` takes a lock key (analyzer and responder use different keys).

## [0.5.0] - 2026-11-29

### Added
- Agent command channel (ADR 0005): `commands` table (migration 0004), agent endpoints
  `POST /api/v1/agent/commands/poll` (atomic lease, `FOR UPDATE SKIP LOCKED`) and
  `POST /api/v1/agent/commands/{id}/result` (idempotent, late results recorded), command type
  registry with strict Pydantic params, maintenance job that expires / times out commands,
  full audit trail, CLI `commands send|list|show`.
- Delivery is at-most-once: a leased command is never dispatched again.
- Agent: separate command-poll task (default 5 s), local default-deny action policy in
  `agent.yml` (`actions:`), typed actions `diagnostics.collect`, `service.restart` (exec and
  systemd methods), `disk.cleanup`, `process.kill_top`; dry-run for all; per-command timeout that
  kills the process group; result buffer (last 50) with retry while the backend is down.
- Testbed agents got per-node action policies (web-01: all four, db-01/file-01: diagnostics +
  service.restart).
- `docs/actions.md`, `docs/thesis/05-command-channel.md`.

### Changed
- CI: `push` only on `main` (plus `pull_request`), all actions pinned to commit SHAs.
- Telegram "resolved" text states when the last alert was closed for lack of data (`no_data`).
- Agent process check ignores zombie processes.
- `run_maintenance` accepts an injectable clock/sleep; the startup-grace test now drives a virtual
  clock instead of sleeping.

## [0.4.0] - 2026-11-29

### Added
- Stage 4 quality foundation: GitHub Actions CI (lint, typecheck, test with coverage,
  security: pip-audit + gitleaks, non-blocking Trivy), strict mypy for backend and agent,
  pre-commit hooks (`make hooks`), Dependabot, PR template, `docs/workflow.md`.
- Analyzer: firing alerts whose series has had no samples for `STALE_ALERT_SECONDS`
  (default 600) while the server is online are resolved with `details.reason = "no_data"`.
- `make fault NODE=... KIND=... SECONDS=...` wrapping `scripts/fault.sh`.
- Claude Code project setup: `.claude/settings.json` (format/lint hook), `/verify` command,
  `reviewer` subagent. Thesis notes in `docs/thesis/`.

### Changed
- Offline detection waits a startup grace period (`OFFLINE_AFTER_SECONDS` + one check interval
  after process start), so a backend restart does not mark every server offline.
- Roadmap rewritten for stages 4-12.

## [0.3.0] - 2026-11-29

### Added
- Analyzer process (`python -m app.analyzer`, single instance via advisory lock): static YAML
  threshold rules, sustained-breach windows with hysteresis, alerts with fingerprint dedup,
  incidents (one open per server), heartbeat rule `server_offline`.
- Notification outbox and Telegram notifier (retry with backoff, `disabled` when unconfigured).
- Operator CLI: `alerts list`, `incidents list|show`.
- `scripts/fault.sh` fault injection (cpu, mem, disk, stop-service), agent `extra_disk_mounts`,
  `analyzer` compose service, ADR 0004.

### Changed
- Ingest accepts valid samples of a batch and rejects only out-of-range ones (partial accept);
  1 MiB body limit (413).

### Fixed
- 2 s tolerance for sample-timestamp jitter in the `for_seconds` window.
- `fault.sh stop-service` selects the process by `ps` comm.

## [0.2.0] - 2026-11-29

### Added
- Agent (psutil + cgroup v2 collectors, 15 s interval, buffered HTTPS sender with token).
- Metric ingestion API, metric catalog, maintenance loop (partitions, retention, offline
  detection), server enrollment CLI.
- Three-container testbed (nginx, postgres, httpd, each with an agent); ADR 0003; agent README.

## [0.1.0] - 2026-11-29

### Added
- Data model: servers, metric_samples (daily partitions), alerts, incidents, playbooks, actions,
  audit_logs; hand-written Alembic migration; partition management service and CLI; ADR 0002;
  database reference (Uzbek). Separate test database.

## [0.0.0] - 2026-11-29

### Added
- Monorepo foundation: FastAPI skeleton with `/api/v1/health`, async Alembic, Docker Compose
  (PostgreSQL 18, one-shot migrate service), Makefile, pytest against the real database,
  README, architecture and ADR 0001 (Uzbek).
