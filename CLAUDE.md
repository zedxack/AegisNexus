@AGENTS.md

## Claude Code only
- `/verify` = lint + mypy + tests (same as the Codex skill `source-command-verify`).
- Subagent `reviewer` reviews `git diff main...HEAD` read-only.
- `.claude/settings.json`, `commands/`, `agents/` are committed; `settings.local.json` stays ignored.
