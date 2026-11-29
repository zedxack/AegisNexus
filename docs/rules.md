# Qoida yozish bo'yicha qo'llanma

Statik qoidalar `deploy/rules/static.yml` faylida. Analyzer ishga tushganda fayl Pydantic bilan
tekshiriladi; **xato bo'lsa analyzer ishga tushmaydi** (chiqish kodi 2, sababi logda). O'zgartirgandan
so'ng: `docker compose --env-file .env -f deploy/docker-compose.yml restart analyzer`.

## Maydonlar

| Maydon | Majburiy | Tavsif |
|---|---|---|
| `key` | ha | Noyob nom: `^[a-z][a-z0-9_]*$`. `server_offline` band (o'rnatilgan heartbeat qoidasi) |
| `metric` | ha | Katalogdagi metrika (`cpu.percent`, `mem.percent`, `disk.used_percent`, `service.up`, ...) |
| `label_glob` | yo'q | Qaysi label'larga qo'llanishi (`*` — hammasi, `/data*`, `nginx`). Sukut: `*` |
| `op` | ha | `>`, `>=`, `<`, `<=`, `==` |
| `threshold` | ha | Chegara qiymati |
| `for_seconds` | ha | Buzilish shuncha vaqt **uzluksiz** davom etsa alert ochiladi |
| `clear_for_seconds` | ha | Normallashuv shuncha vaqt davom etsa alert yopiladi (gisterezis) |
| `severity` | ha | `info`, `warning`, `critical` |
| `message_uz` | ha | O'zbekcha xabar shabloni |

`message_uz` da ishlatish mumkin: `{server}`, `{label}`, `{value}`, `{threshold}`, `{for_seconds}`
(format spetsifikatsiyasi bilan: `{value:.0f}`). Boshqa nom — xato.

## Qachon fire bo'ladi
Qoida **har bir (server, label)** juftligi uchun alohida baholanadi (har 15 s). Fire bo'lishi uchun
oxirgi `for_seconds` davomida **har bir** namuna chegarani buzishi va namunalar orasida teshik
(> 40 s) bo'lmasligi kerak. Shuning uchun:

- bitta spike alert bermaydi;
- agent jim bo'lib qolsa (teshik) alert ochilmaydi (u holda `server_offline` ishlaydi);
- 15 s oraliqda `for_seconds: 60` = ketma-ket 5 ta buzayotgan namuna.

Alert'ni yopish uchun xuddi shunday — `clear_for_seconds` davomida har bir namuna normal bo'lishi
kerak. Ma'lumot yo'qligi alert'ni yopmaydi.

## Misol

```yaml
rules:
  - key: disk_data_crit
    metric: disk.used_percent
    label_glob: "/data*"
    op: ">"
    threshold: 95
    for_seconds: 30
    clear_for_seconds: 60
    severity: critical
    message_uz: "Disk {label} to'lgan: {value:.0f}% (> {threshold:.0f}%)"
```

## Tekshirish
```bash
cd backend && uv run python -c "from pathlib import Path; from app.analyzer.rules import load_rules; \
print([r.key for r in load_rules(Path('../deploy/rules/static.yml'))])"
```

Alert va insident'larni ko'rish:
```bash
docker compose --env-file .env -f deploy/docker-compose.yml exec analyzer python -m app.cli alerts list --state firing
docker compose --env-file .env -f deploy/docker-compose.yml exec analyzer python -m app.cli incidents list --status open
docker compose --env-file .env -f deploy/docker-compose.yml exec analyzer python -m app.cli incidents show <id>
```
