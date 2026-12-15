"""evaluator history: compact scores, claims by position, daily aggregates, maintenance log

Stores counts, versions, verdicts and spans into the saved assistant message. Never answer text,
claim sentences, questions, tool output or keys. Deleting a chat cascades to its evaluation
detail (eval_results -> eval_claims); the anonymised daily aggregates have their own retention.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-14 16:15:48.923416

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "eval_daily_aggregates",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("evaluator_version", sa.String(length=64), nullable=False),
        sa.Column("metric_definition_version", sa.String(length=64), nullable=False),
        sa.Column("score_formula_version", sa.String(length=16), nullable=False),
        sa.Column("canonical_data_version", sa.String(length=64), nullable=False),
        sa.Column("responses", sa.Integer(), nullable=False),
        sa.Column("eligible", sa.Integer(), nullable=False),
        sa.Column("not_evaluated", sa.Integer(), nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("d_s", sa.Integer(), nullable=False),
        sa.Column("d_c", sa.Integer(), nullable=False),
        sa.Column("m_s", sa.Integer(), nullable=False),
        sa.Column("m_c", sa.Integer(), nullable=False),
        sa.Column("u", sa.Integer(), nullable=False),
        sa.Column("a", sa.Integer(), nullable=False),
        sa.Column("g", sa.Integer(), nullable=False),
        sa.Column("g_assessed", sa.Integer(), nullable=False),
        sa.Column("true_ungrounded", sa.Integer(), nullable=False),
        sa.Column("false_grounded", sa.Integer(), nullable=False),
        sa.Column("unparsed", sa.Integer(), nullable=False),
        sa.Column("eligible_n", sa.Integer(), nullable=False),
        sa.Column("eligible_s", sa.Integer(), nullable=False),
        sa.Column("eligible_g", sa.Integer(), nullable=False),
        sa.Column("eligible_r", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint(
            "day",
            "mode",
            "provider",
            "model",
            "evaluator_version",
            "metric_definition_version",
            "score_formula_version",
            "canonical_data_version",
            name=op.f("pk_eval_daily_aggregates"),
        ),
    )
    op.create_table(
        "eval_maintenance_log",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("rows", sa.Integer(), nullable=False),
        sa.Column("bytes", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=120), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_maintenance_log")),
    )
    op.create_table(
        "eval_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("trace_id", sa.Uuid(), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("status_reason", sa.String(length=64), nullable=True),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("assistant_message_id", sa.Integer(), nullable=True),
        sa.Column("golden_case_id", sa.String(length=64), nullable=True),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("message_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=True),
        sa.Column("trace_complete", sa.Boolean(), nullable=True),
        sa.Column("truncated_parts", sa.JSON(), nullable=False),
        sa.Column("evaluator_version", sa.String(length=64), nullable=True),
        sa.Column("metric_definition_version", sa.String(length=64), nullable=True),
        sa.Column("score_formula_version", sa.String(length=16), nullable=True),
        sa.Column("canonical_data_version", sa.String(length=64), nullable=True),
        sa.Column("semantic_judge_enabled", sa.Boolean(), nullable=False),
        sa.Column("n", sa.Integer(), nullable=True),
        sa.Column("d_s", sa.Integer(), nullable=True),
        sa.Column("d_c", sa.Integer(), nullable=True),
        sa.Column("m_s", sa.Integer(), nullable=True),
        sa.Column("m_c", sa.Integer(), nullable=True),
        sa.Column("u", sa.Integer(), nullable=True),
        sa.Column("a", sa.Integer(), nullable=True),
        sa.Column("g", sa.Integer(), nullable=True),
        sa.Column("g_assessed", sa.Integer(), nullable=True),
        sa.Column("true_ungrounded", sa.Integer(), nullable=True),
        sa.Column("false_grounded", sa.Integer(), nullable=True),
        sa.Column("unparsed", sa.Integer(), nullable=True),
        sa.Column("cai", sa.Float(), nullable=True),
        sa.Column("na_reasons", sa.JSON(), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("stored_bytes", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "mode IN ('dynamic', 'offline')", name=op.f("ck_eval_results_mode_values")
        ),
        sa.CheckConstraint(
            "status IN ('scored', 'na', 'skipped', 'interrupted', 'failed')",
            name=op.f("ck_eval_results_status_values"),
        ),
        sa.ForeignKeyConstraint(
            ["assistant_message_id"],
            ["messages.id"],
            name=op.f("fk_eval_results_assistant_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_results")),
    )
    with op.batch_alter_table("eval_results", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_eval_results_assistant_message_id"),
            ["assistant_message_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_eval_results_created_at"), ["created_at"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_eval_results_trace_id"), ["trace_id"], unique=False)

    op.create_table(
        "eval_claims",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        sa.Column("claim_key", sa.String(length=32), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("spans", sa.JSON(), nullable=False),
        sa.Column("subject", sa.String(length=64), nullable=True),
        sa.Column("args", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=48), nullable=False),
        sa.Column("method", sa.String(length=24), nullable=False),
        sa.Column("grounding", sa.String(length=16), nullable=False),
        sa.Column("grounding_reason", sa.String(length=48), nullable=False),
        sa.Column("truth_assessable", sa.Boolean(), nullable=False),
        sa.Column("grounding_assessable", sa.Boolean(), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("evidence_refs", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["result_id"],
            ["eval_results.id"],
            name=op.f("fk_eval_claims_result_id_eval_results"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_claims")),
    )
    with op.batch_alter_table("eval_claims", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_eval_claims_result_id"), ["result_id"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("eval_claims", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_eval_claims_result_id"))

    op.drop_table("eval_claims")
    with op.batch_alter_table("eval_results", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_eval_results_trace_id"))
        batch_op.drop_index(batch_op.f("ix_eval_results_created_at"))
        batch_op.drop_index(batch_op.f("ix_eval_results_assistant_message_id"))

    op.drop_table("eval_results")
    op.drop_table("eval_maintenance_log")
    op.drop_table("eval_daily_aggregates")
