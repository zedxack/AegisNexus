import re
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, computed_field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

# Repo-root .env (used when running on the host); in Docker, real env vars win.
_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    app_name: str = "AegisNexus"
    app_version: str = "0.12.0"

    # Background maintenance loop (all intervals in seconds; tests use short ones).
    maintenance_enabled: bool = True
    partition_days_ahead: int = 3
    partition_check_interval_seconds: float = 3600
    prune_interval_seconds: float = 86400
    retention_days: int = 30
    offline_after_seconds: float = 60
    offline_check_interval_seconds: float = 15

    # Agent command channel (ADR 0005)
    command_check_interval_seconds: float = 5
    command_lease_grace_seconds: int = 30  # lease = command timeout + this
    command_default_expiry_seconds: int = 300  # queued commands older than this expire

    # Analyzer process (python -m app.analyzer)
    rules_file: Path = _ENV_FILE.parent / "deploy" / "rules" / "static.yml"
    analyzer_interval_seconds: float = 15
    # Adaptive detectors (ADR 0008). Missing file => adaptive detection is OFF (static only).
    adaptive_file: Path = _ENV_FILE.parent / "deploy" / "rules" / "adaptive.yml"
    adaptive_enabled: bool = True
    # History read to warm a series up when it has no stored state (analyzer start / new series).
    adaptive_backfill_seconds: float = 7200
    # Independently selectable statistical detectors (ADR 0009).
    ml_enabled: bool = False
    forecast_enabled: bool = True
    ml_file: Path = _ENV_FILE.parent / "deploy" / "rules" / "ml.yml"
    ml_model_dir: Path = _ENV_FILE.parent / "deploy" / "ml"
    ml_model_version: str | None = None  # pin a version; None = the CURRENT pointer
    # Max distance between consecutive samples inside one run, and max age of the newest sample.
    # Agents report every 15 s, so 40 s tolerates one lost/late sample but not two.
    sample_gap_seconds: float = 40
    # Slack on for_seconds/clear_for_seconds for sample-timestamp jitter (see window.py).
    window_tolerance_seconds: float = 2
    # A firing alert whose series has had no samples this long (server still online) is resolved
    # with reason "no_data".
    stale_alert_seconds: float = 600
    # An incident resolves when all its alerts have been resolved for this long.
    incident_resolve_after_seconds: float = 300

    # Telegram notifier (inside the analyzer). Unset token/chat id => rows become `disabled`.
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None
    telegram_api_base: str = "https://api.telegram.org"
    notify_max_attempts: int = 5
    notify_backoff_base_seconds: float = 5  # delay after attempt n = base * 2**(n-1)
    notify_poll_seconds: float = 5
    notify_http_timeout_seconds: float = 10

    @field_validator("telegram_bot_token", "telegram_chat_id", "ml_model_version", mode="before")
    @classmethod
    def _blank_is_unset(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @property
    def telegram_configured(self) -> bool:
        return self.telegram_bot_token is not None and self.telegram_chat_id is not None

    # Responder process (python -m app.responder, ADR 0006)
    playbooks_dir: Path = _ENV_FILE.parent / "deploy" / "playbooks"
    # Global kill switch: false => every matching playbook is recorded as `skipped` (kill_switch).
    autoremediation_enabled: bool = True
    # Secret from which the HMAC key for Telegram callback_data is derived (see approvals.py).
    responder_hmac_key: SecretStr | None = None
    responder_interval_seconds: float = 3
    responder_command_expiry_seconds: int = 120  # step command not picked up by then => expired
    responder_alert_max_age_seconds: float = 900  # older firing alerts are not auto-remediated
    circuit_breaker_threshold: int = 3
    telegram_poll_timeout_seconds: int = 25  # getUpdates long-poll

    @field_validator("responder_hmac_key", mode="before")
    @classmethod
    def _blank_key_is_unset(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    # Dashboard auth (ADR 0010)
    session_ttl_seconds: int = 12 * 3600  # absolute lifetime of a login
    session_cookie_name: str = "aegis_session"
    session_cookie_secure: bool = False  # true behind TLS
    login_max_failures_per_user: int = 5
    login_max_failures_per_ip: int = 20
    login_window_seconds: int = 300
    min_password_length: int = 12
    allowed_origins: str = ""  # extra Origins (comma separated) accepted for state changes
    sse_poll_seconds: float = 2
    sse_heartbeat_seconds: float = 15
    watch_only_seconds: int = 1800  # "watch only" pauses auto-actions for this long
    # Built dashboard (Stage 10b). Absent in plain dev/test runs: then only /api/v1 is served.
    static_dir: Path = Path("/app/static")
    experiments_results_dir: Path = _ENV_FILE.parent / "experiments" / "results"

    # Assistant (ADR 0011). OFF by default; the name is configuration, never hard-coded.
    assistant_enabled: bool = False
    assistant_name: str = "Jarvis"
    assistant_llm_url: str = "http://assistant-llm:8080"
    assistant_embed_url: str = "http://assistant-embed:8080"
    # Read-only Postgres role for the tools (migration 0010); password from the env only.
    assistant_db_user: str = "aegis_assistant"
    assistant_db_password: SecretStr | None = None
    assistant_max_steps: int = 4
    assistant_memory_turns: int = Field(4, ge=0, le=20)
    # ADR 0011 T5: approved operator knowledge (search_knowledge tool); false = the tool is absent
    assistant_knowledge_enabled: bool = True
    # calibrated on 6 relevant / 10 unrelated queries, none a learning item (thesis 11 s.12):
    # relevant 0.43-0.68, unrelated up to 0.51: cosine only drops the clearly unrelated, the model
    # (and the "answers directly" rule) decides the rest
    knowledge_min_cosine: float = 0.40
    profanity_file: Path = _ENV_FILE.parent / "deploy" / "rules" / "profanity.yml"
    # Stage 12b: knowledge/action intent keywords (app.assistant.intent)
    assistant_intent_file: Path = _ENV_FILE.parent / "deploy" / "rules" / "assistant_intent.yml"
    assistant_tool_token_budget: int = 600  # all tool results of ONE question together (ADR s.4)
    assistant_row_token_target: int = 45  # one compact alert/incident row
    assistant_timeout_seconds: float = 180  # whole question -> final answer loop
    assistant_queue_wait_seconds: float = 120  # global queue of 1: longest wait for the model
    assistant_rate_limit_count: int = 10  # questions per user per window
    assistant_rate_limit_window_seconds: int = 600
    assistant_proposal_ttl_seconds: int = 1800
    assistant_answer_max_tokens: int = 400
    assistant_step_max_tokens: int = 200
    # 11a-3 A3: the backend re-warms the prompt cache after every model (re)start
    assistant_warm_watch: bool = True

    # Speech (ADR 0012): the optional offline `assistant-voice` service. Off = the endpoints are 404
    # and the page shows no microphone. Limits are per user and count the audit entries.
    assistant_voice_enabled: bool = False
    assistant_voice_url: str = "http://assistant-voice:8080"
    assistant_voice_timeout_seconds: float = 60
    assistant_voice_rate_limit_count: int = 30  # per direction, per rate-limit window

    # Assistant over Telegram (ADR 0011 T4). The key signs the feedback buttons only (never the
    # approval buttons, which use RESPONDER_HMAC_KEY); unset => answers carry no buttons.
    assistant_telegram_key: SecretStr | None = None
    dashboard_url: str = "http://localhost:8000"  # links in Telegram messages; empty => none
    telegram_link_code_ttl_seconds: int = 600
    telegram_link_max_failures: int = 5  # wrong codes / refusals per sender per code lifetime
    telegram_question_max_age_seconds: int = 300  # an older queued message is not answered
    # Flood limits: bot replies count against the same chat as the L3 approval requests.
    telegram_messages_per_minute: int = 10  # handled per sender; more are dropped silently
    telegram_max_running_questions: int = 4  # all senders together
    telegram_rejections_per_window: int = 100  # all strangers together, per code lifetime

    @field_validator("assistant_telegram_key", mode="before")
    @classmethod
    def _blank_assistant_key_is_unset(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("assistant_db_password", mode="before")
    @classmethod
    def _blank_assistant_password_is_unset(cls, v: object) -> object:
        if isinstance(v, str) and v.strip() and not (v.isascii() and v.isprintable()):
            raise ValueError("ASSISTANT_DB_PASSWORD must be printable ASCII")
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("assistant_db_user")
    @classmethod
    def _role_name(cls, v: str) -> str:
        if not re.match(r"^[a-z_][a-z0-9_]{0,62}$", v):
            raise ValueError("ASSISTANT_DB_USER must be a plain lowercase identifier")
        return v

    # Stage 12b (G10): passwords of the per-service login roles (migration 0014). Read ONLY by the
    # owner-side tools (migrate, `python -m app.db.roles sync`); each long-running service gets
    # its own pair as POSTGRES_USER / POSTGRES_PASSWORD and never the owner's.
    backend_db_password: SecretStr | None = None
    analyzer_db_password: SecretStr | None = None
    responder_db_password: SecretStr | None = None

    @field_validator(
        "backend_db_password", "analyzer_db_password", "responder_db_password", mode="before"
    )
    @classmethod
    def _blank_role_password_is_unset(cls, v: object) -> object:
        if isinstance(v, str) and v.strip() and not (v.isascii() and v.isprintable()):
            raise ValueError("role passwords must be printable ASCII")
        return None if isinstance(v, str) and not v.strip() else v

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str
    postgres_password: str
    postgres_db: str

    @computed_field  # type: ignore[prop-decorator]
    @property
    def database_url(self) -> str:
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)


@lru_cache
def get_settings() -> Settings:
    return Settings()
