# Ma'lumotlar bazasi (Stage 1)

PostgreSQL 18. Sxema Alembic migratsiyasi bilan boshqariladi (`backend/alembic/versions/0001_database_core.py`,
qo'lda yozilgan). Umumiy qoidalar:

- Barcha vaqtlar `timestamptz` (UTC).
- Primary key: `uuid` va `DEFAULT uuidv7()` (PostgreSQL 18 ichki funksiyasi), faqat `metric_samples`
  (kompozit PK) va `audit_logs` (`bigint identity`) bundan mustasno.
- PostgreSQL ENUM yo'q: `text` + `CHECK` (migratsiya qilish oson).
- Xavfsizlik: `servers.agent_token_hash` — faqat hash saqlanadi, token hech qachon.

## Jadvallar

| Jadval | Vazifasi |
|---|---|
| `users` | Operatorlar: `role` = admin / operator / viewer, ixtiyoriy `telegram_chat_id` (unique) |
| `servers` | Kuzatilayotgan serverlar; `status` = unknown / online / offline / maintenance |
| `metric_samples` | Tor vaqt-qatori jadvali, **kunlik RANGE partitsiyalar** (ADR 0002) |
| `alerts` | Detektor signallari; `fingerprint` bo'yicha qisman UNIQUE indeks (faqat `state='firing'`) — deduplikatsiya |
| `notifications` | Chiquvchi xabarlar outbox'i (pending/sent/failed/disabled), qayta urinishlar bilan |
| `incidents` | Hodisalar hayot sikli: open → acknowledged → mitigating → resolved → closed |
| `playbooks` | YAML playbook'lar reestri (keyin sinxronlanadi): `risk_level` L1/L2/L3, `definition` jsonb, `source_sha256` |
| `actions` | Playbook bajarilishi: status, `dry_run`, tasdiqlovchi (`approved_by`), post-check natijasi |
| `audit_logs` | **Faqat qo'shiladigan (append-only)** jurnal: UPDATE/DELETE/TRUNCATE trigger orqali rad etiladi |

### Qiymatlar to'plami (CHECK)

| Ustun | Ruxsat etilgan qiymatlar |
|---|---|
| `users.role` | admin, operator, viewer |
| `servers.status` | unknown, online, offline, maintenance |
| `alerts.severity`, `incidents.severity` | info, warning, critical |
| `alerts.detector` | static, adaptive, ml, forecast |
| `alerts.state` | firing, resolved |
| `incidents.status` | open, acknowledged, mitigating, resolved, closed |
| `playbooks.risk_level` | L1, L2, L3 |
| `actions.status` | pending_approval, approved, rejected, running, succeeded, failed, rolled_back, skipped |
| `audit_logs.actor_type` | system, user, agent, telegram |

### Tashqi kalitlar va o'chirish qoidalari

- `metric_samples.server_id` → `servers` **ON DELETE CASCADE** (server o'chirilsa, metrikalari ham o'chadi).
- `alerts.incident_id` → `incidents` **ON DELETE SET NULL**.
- Qolgan barcha FK'lar (`alerts/incidents/actions.server_id`, `actions.playbook_id`, `actions.incident_id`,
  `actions.approved_by`) — oddiy (RESTRICT): tarix va audit uchun server/hodisa bog'liq yozuvlari
  bor holda o'chirilmaydi. Server uchun `is_active = false` ishlatiladi.
- `actions.incident_id` nullable (qo'lda ishga tushirilgan playbook hodisasiz ham bo'lishi mumkin).

## Partitsiyalar

`metric_samples_pYYYYMMDD` — UTC bo'yicha bir kun. Migratsiya bugundan +3 kungacha yaratadi.
Keyingisini boshqarish:

```bash
cd backend
uv run python -m app.services.partitions ensure            # bugun + 3 kun (idempotent)
uv run python -m app.services.partitions ensure --days-ahead 7
uv run python -m app.services.partitions prune             # 30 kundan eskilarini DROP
uv run python -m app.services.partitions prune --retention-days 14
```

`prune` partitsiyani faqat uning **butun** oralig'i retention'dan eski bo'lsa o'chiradi.
Scheduler hozircha yo'q (keyingi bosqich).

## ER diagramma

```mermaid
erDiagram
    users ||--o{ actions : "approved_by"
    servers ||--o{ metric_samples : "CASCADE"
    servers ||--o{ alerts : ""
    servers ||--o{ incidents : ""
    servers ||--o{ actions : ""
    incidents ||--o{ alerts : "SET NULL"
    incidents ||--o{ actions : ""
    playbooks ||--o{ actions : ""

    users {
        uuid id PK
        text username UK
        text password_hash
        text role
        bigint telegram_chat_id UK
        boolean is_active
        timestamptz created_at
    }
    servers {
        uuid id PK
        text hostname UK
        text display_name
        inet ip_address
        text role
        text os_info
        text agent_version
        text agent_token_hash
        text status
        timestamptz last_seen_at
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }
    metric_samples {
        uuid server_id PK,FK
        text metric PK
        text label PK
        timestamptz ts PK
        double value
    }
    alerts {
        uuid id PK
        uuid server_id FK
        uuid incident_id FK
        text rule_key
        text metric
        text label
        text severity
        text detector
        text state
        text message
        double observed_value
        double threshold_value
        text fingerprint
        timestamptz started_at
        timestamptz resolved_at
    }
    incidents {
        uuid id PK
        uuid server_id FK
        text title
        text severity
        text status
        timestamptz detected_at
        timestamptz acknowledged_at
        timestamptz resolved_at
        timestamptz closed_at
        text root_cause
        timestamptz created_at
        timestamptz updated_at
    }
    playbooks {
        uuid id PK
        text key UK
        text name
        text description
        text risk_level
        int version
        jsonb definition
        text source_sha256
        boolean enabled
        timestamptz created_at
        timestamptz updated_at
    }
    actions {
        uuid id PK
        uuid incident_id FK
        uuid playbook_id FK
        uuid server_id FK
        uuid approved_by FK
        text status
        boolean dry_run
        timestamptz requested_at
        timestamptz approved_at
        timestamptz started_at
        timestamptz finished_at
        boolean post_check_passed
        text output
        text error
    }
    audit_logs {
        bigint id PK
        timestamptz ts
        text actor_type
        text actor_id
        text action
        text entity_type
        text entity_id
        jsonb details
        inet source_ip
    }
```

> `audit_logs` boshqa jadvallarga FK bilan bog'lanmaydi (`entity_type`/`entity_id` — erkin matn):
> obyekt o'chirilgandan keyin ham jurnal yozuvi saqlanib qoladi.
