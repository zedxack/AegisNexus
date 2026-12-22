# Ish jarayoni (workflow)

Loyiha yagona dasturchi tomonidan olib boriladi, lekin har bir bosqich professional jamoa
jarayonidagi kabi **branch → PR → CI → review → merge → tag** yo'li bilan o'tadi. Maqsad:
`main` har doim yashil (CI o'tgan) va qaytariladigan holatda bo'lishi.

## 1. Branch
- Har bir bosqich `stage-N/<nom>` branch'ida bajariladi (masalan `stage-4/quality`),
  `main` dan ochiladi.
- Mayda, mazmunli commit'lar (Conventional Commits): `feat:`, `fix:`, `chore:`, `docs:`, `test:`.
- Sir/parol/token hech qachon commit qilinmaydi (`.env` git'da yo'q; pre-commit `gitleaks`
  va CI `gitleaks` buni tekshiradi).

## 2. Mahalliy tekshiruv
Bir marta: `make hooks` (git pre-commit hook'ini o'rnatadi; `pre-commit` kerak:
`uv tool install pre-commit`).
Push'dan oldin: `make lint`, `make typecheck`, `make test` (oldin `make up`).
Claude Code'da bularning hammasi `/verify` buyrug'i bilan ishga tushadi.

## 3. Pull Request
`gh pr create --base main` — PR tavsifi `.github/pull_request_template.md` shabloni bo'yicha:
Summary / Definition of done natijalari (haqiqiy chiqishlar) / Risks / Thesis notes yangilandimi.
Bosqich yakunida PR ochiladi; bosqichni **o'zi merge qilmaydi** — review'dan keyin 6-bo'lim bo'yicha merge qilinadi.

## 4. CI (GitHub Actions, `.github/workflows/ci.yml`)
Push va PR da ishlaydi. Majburiy ishlar: `lint` (ruff), `typecheck` (mypy strict), `test`
(Docker Compose stack, backend + agent testlari, coverage XML artifact), `security`
(pip-audit + gitleaks, to'liq tarix). `trivy` — faqat hisobot, bloklamaydi.
Hammasi yashil bo'lmaguncha merge qilinmaydi (`gh pr checks <PR>`).

## 5. Review
Merge'dan oldin `reviewer` subagent (`.claude/agents/reviewer.md`) `git diff main...HEAD`
ni mustaqil ko'rib chiqadi (xatolar, xavfsizlik, yetishmayotgan testlar, scope creep).
Topilmalar va tuzatishlar PR tavsifida/hisobotda keltiriladi.

## 6. Merge
Faqat CI yashil va review tugagach, muallif yoki u vakolat bergan koordinator (AGENTS.md) `main` ga merge qiladi
(`gh pr merge --squash` yoki `--merge`; tarix talabi bo'yicha). Branch o'chiriladi.

## 7. Release (tag) qilish
Versiya: `0.<bosqich>.0` (SemVer; diplom tizimi qurilayotganda minor = bosqich raqami).

1. `CHANGELOG.md` da `[Unreleased]` bo'limini yangi versiya bo'limiga ko'chirish (sana bilan).
2. Zarur bo'lsa `app_version` (backend config) va `pyproject.toml` versiyalarini yangilash.
3. PR merge bo'lgach: `git checkout main && git pull`
4. `git tag -a v0.4.0 -m "Stage 4: quality foundation"` va `git push origin v0.4.0`
5. (ixtiyoriy) `gh release create v0.4.0 --notes-file <CHANGELOG'dan tegishli bo'lim>`

## 8. Bog'liqliklar
Dependabot haftalik PR ochadi (uv: backend/agent, github-actions, docker). Har bir PR ham
xuddi shu CI'dan o'tadi; yashil bo'lsa ko'rib merge qilinadi.
