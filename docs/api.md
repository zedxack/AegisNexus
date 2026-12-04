# Dashboard API (`/api/v1`, Stage 10a)

Qaror va asoslar: `docs/decisions/0010-auth-and-dashboard-api.md`. Vizual spetsifikatsiya: `docs/design/`.
API faqat `127.0.0.1:${BACKEND_PORT:-8000}` da (yangi port ochilmaydi). Tashqaridan — SSH tunnel yoki TLS-proksi
(proksi ortida `SESSION_COOKIE_SECURE=true`). Audit yozuvlaridagi IP — TCP peer; Docker port-publish'da bu
bridge shlyuzi (`172.18.0.1`), `X-Forwarded-For` ishonchsiz bo'lgani uchun o'qilmaydi.

## Foydalanuvchilar (CLI)
```
docker compose ... exec backend python -m app.cli users add --username ali --role admin   # parol so'raladi (2 marta, yashirin)
echo "$PAROL" | docker compose ... exec -T backend python -m app.cli users add --username ali --role viewer --password-stdin
python -m app.cli users list | set-role --username U --role R | disable --username U
```
Parol ≥ 12 belgi, argon2id. `disable` foydalanuvchining barcha sessiyalarini tugatadi; rol o'zgarishi keyingi so'rovdayoq kuchga kiradi.
Birinchi admin faqat CLI orqali yaratiladi (ro'yxatdan o'tish endpointi yo'q).

## Auth
| So'rov | Rol | Izoh |
|---|---|---|
| `POST /auth/login` `{username,password}` | — | `Set-Cookie: aegis_session` (HttpOnly, SameSite=Strict); javob `{username, role, csrf_token}`. 401 — noto'g'ri; **429 + `Retry-After`** — 5 ta xato/5 daq (foydalanuvchi) yoki 20 ta (IP) |
| `POST /auth/logout` | har kim | sessiyani o'chiradi (CSRF kerak) |
| `GET /auth/me` | viewer+ | `{username, role, csrf_token}` |

Holatni o'zgartiruvchi har so'rovda: cookie **va** `X-CSRF-Token: <csrf_token>` sarlavhasi; `Origin` bo'lsa `Host` bilan mos bo'lishi shart.

## O'qish (viewer+)
| So'rov | Nima qaytaradi |
|---|---|
| `GET /overview` | `fleet` (healthy/warning/critical/offline/…), `active_incidents`, `pending_approvals`, `autoremediation`, `last_data_age_s`, `kpis` (commit qilingan baseline natijalaridan, `source` = run nomi) |
| `GET /servers` | har server: `health`, `note` (eng og'ir firing alert), `metrics.{cpu,mem,disk,net}` = `{value, spark[≤30]}` (oxirgi 15 daq) |
| `GET /servers/{hostname}` | server, oxirgi qiymatlar, firing alertlar, ochiq insident, circuit breaker |
| `GET /servers/{hostname}/series?metric=&label=&range=15m\|1h\|6h\|24h` | `points[{ts,value,band{expected,sigma,lo,hi}}]` (oraliq = hozirgi baseline, `band.kind="current_baseline"`), `alerts`, `forecast` (faqat `disk.used_percent`: Theil–Sen `eta_seconds`/`eta_at`, `qualifies=false` — tekis/sekin/past/monoton emas) |
| `GET /incidents?status=&hostname=&limit=` · `GET /incidents/{id}` | ro'yxat; detalda `alerts`, `actions`, `timeline` (audit_logs: insident+alert+amal), `signal` (kuzatilgan / kutilgan / σ chetlanish), `protections` |
| `GET /actions?status=&hostname=&limit=` · `GET /actions/{id}` | amallar; detalda `plan` (dry-run natijasi, JSON), `post_check`, `output(_json)`, `approval_text` |
| `GET /playbooks` | registr + oxirgi 24 s ishga tushirishlar |
| `GET /protections` | kill switch (`env_enabled`, `db_enabled`, `effective`), har server: breaker, cooldown qoldig'i; `backend_command_types` |
| `GET /experiments` · `GET /experiments/{name}` | `experiments/results/*` xulosalari / `summary.md` matni |
| `GET /stream` | SSE: `alert` / `incident` / `action` hodisalari `{id,status,hostname,extra,phase}` (`phase` — faqat action: `dry_run→approval` o'tishi ham keladi); `Last-Event-ID`; 15 s da `: ping` |

## Yozish
| So'rov | Rol | Izoh |
|---|---|---|
| `POST /actions/{id}/approve` · `/reject` | operator+ | Telegram/CLI bilan **bir xil** `decide()`; 409 — allaqachon hal qilingan / muddati o'tgan / kill switch / maintenance |
| `POST /actions/{id}/watch` | operator+ | rad etish + shu serverning ochiq insidentiga `watch_until = +30 daq` (responder shu vaqt yangi avto-amal yaratmaydi: `skipped: watch_only`) |
| `PUT /autoremediation` `{enabled}` | **admin** | runtime kill switch (DB). Samarali = `env AND db`. O'chirish har doim mumkin; env `false` bo'lsa yoqish **409** (`autoremediation.set_refused` audit'ga yoziladi, hech narsa o'zgarmaydi) |

Har kirish, chiqish va har yozish `audit_logs` ga (`actor_type='user'`, IP bilan): `auth.login_ok|login_failed|login_blocked|logout`,
`action.approved|rejected` (umumiy), `api.action_decision`, `incident.watch_only`, `autoremediation.set|set_refused`, `user.created|role_changed|disabled` (CLI).

## Sozlamalar (env)
`SESSION_TTL_SECONDS` (43200), `SESSION_COOKIE_SECURE` (false), `LOGIN_MAX_FAILURES_PER_USER` (5), `LOGIN_MAX_FAILURES_PER_IP` (20),
`LOGIN_WINDOW_SECONDS` (300), `MIN_PASSWORD_LENGTH` (12), `ALLOWED_ORIGINS` (bo'sh), `SSE_POLL_SECONDS` (2), `WATCH_ONLY_SECONDS` (1800).
