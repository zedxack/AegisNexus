"""audit_logs keeps no question or answer text, only hashes (Stage 11b, privacy)

The assistant's audit rows held the first 300 characters of every question (`assistant.ask`), the
model's free-text `reason` of proposals and refusals (`assistant.step` args) and the values quoted
by post-check flags (`assistant.answer`). The conversation itself lives in `assistant_messages`,
where its owner can delete it; the audit must not keep a second copy.

This rewrites the existing rows. audit_logs is append-only (a trigger rejects UPDATE), so the
trigger is switched off for exactly this statement block and back on in the same transaction.
For `assistant.ask` the hash is taken over the FULL question from `assistant_messages` when that
row still exists (the same value new rows carry), else over the stored first 300 characters.
Irreversible: downgrade cannot bring the text back (and must not).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Each statement is idempotent: it only touches rows that still hold text.
REWRITE: tuple[str, ...] = (
    """
    UPDATE audit_logs a SET details = (a.details - 'question') || jsonb_build_object(
        'question_sha256', encode(sha256(convert_to(s.q, 'UTF8')), 'hex'),
        'question_length', char_length(s.q))
    FROM (
        SELECT x.id, COALESCE(m.content, x.details->>'question') AS q
        FROM audit_logs x LEFT JOIN assistant_messages m ON m.id::text = x.entity_id
        WHERE x.action = 'assistant.ask' AND x.details ? 'question'
    ) s
    WHERE a.id = s.id
    """,
    """
    UPDATE audit_logs SET details = jsonb_set(
        details, '{args}',
        ((details->'args') - 'reason') || jsonb_build_object(
            'reason_sha256', encode(sha256(convert_to(details->'args'->>'reason', 'UTF8')), 'hex')))
    WHERE action = 'assistant.step' AND jsonb_typeof(details->'args') = 'object'
      AND details->'args' ? 'reason'
    """,
    """
    UPDATE audit_logs SET details = jsonb_set(
        details, '{flags}',
        COALESCE((SELECT jsonb_agg(f->'flag') FROM jsonb_array_elements(details->'flags') f
                  WHERE jsonb_typeof(f) = 'object'), '[]'::jsonb))
    WHERE action = 'assistant.answer' AND jsonb_typeof(details->'flags') = 'array'
      AND EXISTS (SELECT 1 FROM jsonb_array_elements(details->'flags') f
                  WHERE jsonb_typeof(f) = 'object')
    """,
)


def upgrade() -> None:
    op.execute("ALTER TABLE audit_logs DISABLE TRIGGER trg_audit_logs_append_only")
    for statement in REWRITE:  # asyncpg: one statement per execute
        op.execute(statement)
    op.execute("ALTER TABLE audit_logs ENABLE TRIGGER trg_audit_logs_append_only")


def downgrade() -> None:
    """Nothing to do: the removed text is gone on purpose."""
