"""responder: action state machine columns, circuit-breaker flag on servers, cancelled commands,
v_incident_timeline view

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COMMAND_STATUSES_OLD = (
    "'queued', 'dispatched', 'succeeded', 'failed', 'timed_out', 'rejected_by_agent', 'expired'"
)
ACTION_STATUSES_OLD = (
    "'pending_approval', 'approved', 'rejected', 'running', 'succeeded', 'failed', "
    "'rolled_back', 'skipped'"
)
TERMINAL = "'rejected', 'succeeded', 'failed', 'rolled_back', 'skipped', 'expired'"


def upgrade() -> None:
    # --- commands: operator can cancel a queued command (Stage 5 leftover)
    op.execute("ALTER TABLE commands DROP CONSTRAINT ck_commands_status")
    op.execute(
        "ALTER TABLE commands ADD CONSTRAINT ck_commands_status CHECK (status IN "
        f"({COMMAND_STATUSES_OLD}, 'cancelled'))"
    )

    # --- servers: circuit breaker (ADR 0006)
    op.execute(
        """
        ALTER TABLE servers
            ADD COLUMN auto_remediation_paused boolean NOT NULL DEFAULT false,
            ADD COLUMN auto_remediation_paused_at timestamptz,
            ADD COLUMN auto_remediation_paused_reason text,
            ADD COLUMN auto_remediation_resumed_at timestamptz
        """
    )

    # --- actions: persistent state machine of one playbook execution
    op.execute("ALTER TABLE actions DROP CONSTRAINT ck_actions_status")
    op.execute(
        f"ALTER TABLE actions ADD CONSTRAINT ck_actions_status CHECK (status IN "
        f"({ACTION_STATUSES_OLD}, 'expired'))"
    )
    op.execute(
        """
        ALTER TABLE actions
            ADD COLUMN alert_id uuid REFERENCES alerts (id),
            ADD COLUMN risk_level text NOT NULL DEFAULT 'L1',
            ADD COLUMN playbook_version integer NOT NULL DEFAULT 1,
            ADD COLUMN phase text DEFAULT 'dry_run',
            ADD COLUMN steps jsonb NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN post_check jsonb,
            ADD COLUMN steps_issued integer NOT NULL DEFAULT 0,
            ADD COLUMN plan jsonb,
            ADD COLUMN reason text,
            ADD COLUMN approval_expires_at timestamptz,
            ADD COLUMN approval_chat_id text,
            ADD COLUMN approval_message_id bigint,
            ADD COLUMN approval_text text,
            ADD COLUMN approval_message_closed boolean NOT NULL DEFAULT false,
            ADD COLUMN decided_by text,
            ADD COLUMN steps_finished_at timestamptz,
            ADD COLUMN post_check_deadline timestamptz
        """
    )
    op.execute(
        f"UPDATE actions SET phase = CASE WHEN status IN ({TERMINAL}) THEN 'done' ELSE 'steps' END"
    )
    op.execute("ALTER TABLE actions ALTER COLUMN phase SET NOT NULL")
    op.execute(
        "ALTER TABLE actions ADD CONSTRAINT ck_actions_risk_level "
        "CHECK (risk_level IN ('L1', 'L2', 'L3'))"
    )
    op.execute(
        "ALTER TABLE actions ADD CONSTRAINT ck_actions_phase "
        "CHECK (phase IN ('dry_run', 'approval', 'steps', 'post_check', 'done'))"
    )
    # Invariant: an action is in phase 'done' exactly when its status is terminal.
    op.execute(
        "ALTER TABLE actions ADD CONSTRAINT ck_actions_done_iff_terminal "
        f"CHECK ((phase = 'done') = (status IN ({TERMINAL})))"
    )
    op.execute(
        "ALTER TABLE actions ADD CONSTRAINT ck_actions_steps_issued CHECK (steps_issued >= 0)"
    )
    # One action per (alert, playbook): the responder is idempotent across restarts.
    op.execute(
        "CREATE UNIQUE INDEX uq_actions_alert_playbook ON actions (alert_id, playbook_id) "
        "WHERE alert_id IS NOT NULL"
    )
    op.execute("CREATE INDEX ix_actions_open ON actions (status) WHERE phase <> 'done'")
    op.execute(
        "CREATE INDEX ix_actions_playbook_server ON actions (playbook_id, server_id, requested_at)"
    )

    # --- thesis metrics: one row per incident (definitions: ADR 0006)
    op.execute(
        """
        CREATE VIEW v_incident_timeline AS
        SELECT i.id AS incident_id,
               s.hostname,
               i.severity,
               i.status,
               al.first_breach_at,
               i.detected_at,
               ac.first_action_at,
               ac.first_fix_attempt_at,
               ac.action_succeeded_at,
               i.resolved_at,
               EXTRACT(EPOCH FROM (i.detected_at - al.first_breach_at)) AS detection_latency_s,
               EXTRACT(EPOCH FROM (ac.first_action_at - i.detected_at)) AS response_latency_s,
               EXTRACT(EPOCH FROM (ac.action_succeeded_at - i.detected_at)) AS fix_latency_s,
               EXTRACT(EPOCH FROM (i.resolved_at - i.detected_at)) AS mttr_s
          FROM incidents i
          JOIN servers s ON s.id = i.server_id
          LEFT JOIN LATERAL (
                SELECT min(a.first_breach_at) AS first_breach_at
                  FROM alerts a WHERE a.incident_id = i.id) al ON true
          LEFT JOIN LATERAL (
                SELECT min(x.started_at)
                           FILTER (WHERE x.status NOT IN ('skipped', 'rejected', 'expired'))
                           AS first_action_at,
                       min(x.started_at)
                           FILTER (WHERE x.post_check IS NOT NULL
                                     AND x.status NOT IN ('skipped', 'rejected', 'expired'))
                           AS first_fix_attempt_at,
                       min(x.finished_at)
                           FILTER (WHERE x.status = 'succeeded' AND x.post_check_passed IS TRUE)
                           AS action_succeeded_at
                  FROM actions x WHERE x.incident_id = i.id) ac ON true
        """
    )


def downgrade() -> None:
    op.execute("DROP VIEW v_incident_timeline")
    op.execute("DROP INDEX ix_actions_playbook_server")
    op.execute("DROP INDEX ix_actions_open")
    op.execute("DROP INDEX uq_actions_alert_playbook")
    for c in (
        "ck_actions_steps_issued",
        "ck_actions_done_iff_terminal",
        "ck_actions_phase",
        "ck_actions_risk_level",
    ):
        op.execute(f"ALTER TABLE actions DROP CONSTRAINT {c}")
    op.execute(
        """
        ALTER TABLE actions
            DROP COLUMN alert_id, DROP COLUMN risk_level, DROP COLUMN playbook_version,
            DROP COLUMN phase, DROP COLUMN steps, DROP COLUMN post_check,
            DROP COLUMN steps_issued, DROP COLUMN plan, DROP COLUMN reason,
            DROP COLUMN approval_expires_at, DROP COLUMN approval_chat_id,
            DROP COLUMN approval_message_id, DROP COLUMN approval_message_closed,
            DROP COLUMN approval_text,
            DROP COLUMN decided_by, DROP COLUMN steps_finished_at,
            DROP COLUMN post_check_deadline
        """
    )
    op.execute("UPDATE actions SET status = 'rejected' WHERE status = 'expired'")
    op.execute("ALTER TABLE actions DROP CONSTRAINT ck_actions_status")
    op.execute(
        f"ALTER TABLE actions ADD CONSTRAINT ck_actions_status CHECK (status IN "
        f"({ACTION_STATUSES_OLD}))"
    )
    op.execute(
        "ALTER TABLE servers DROP COLUMN auto_remediation_paused, "
        "DROP COLUMN auto_remediation_paused_at, DROP COLUMN auto_remediation_paused_reason, "
        "DROP COLUMN auto_remediation_resumed_at"
    )
    op.execute("UPDATE commands SET status = 'expired' WHERE status = 'cancelled'")
    op.execute("ALTER TABLE commands DROP CONSTRAINT ck_commands_status")
    op.execute(
        f"ALTER TABLE commands ADD CONSTRAINT ck_commands_status CHECK (status IN "
        f"({COMMAND_STATUSES_OLD}))"
    )
