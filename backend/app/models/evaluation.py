"""Evaluator history in user.db: compact scores, claim verdicts by position, anonymised
daily aggregates and a log of every retention/quota action.

Nothing here holds answer text, claim sentences, questions, tool output or keys. A claim is
stored as spans into the assistant message as it is saved in `messages.content`: Unicode code
point offsets, end exclusive (Python `str[start:end]`), checked against the message's SHA-256
fingerprint before any text is shown.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Integer,
    String,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import UserBase as Base
from app.models.column_types import UtcDateTime, utcnow

COUNT_FIELDS = (
    "n",
    "d_s",
    "d_c",
    "m_s",
    "m_c",
    "u",
    "a",
    "g",
    "g_assessed",
    "true_ungrounded",
    "false_grounded",
    "unparsed",
)


class EvalResult(Base):
    """One evaluated (or skipped) response. Counts are NULL unless it was actually evaluated."""

    __tablename__ = "eval_results"
    __table_args__ = (
        CheckConstraint(
            "status IN ('scored', 'na', 'skipped', 'interrupted', 'failed')", name="status_values"
        ),
        CheckConstraint("mode IN ('dynamic', 'offline')", name="mode_values"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, index=True)
    trace_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    mode: Mapped[str] = mapped_column(String(16))
    # scored: CAI computed. na: evaluated, CAI not applicable (reasons in na_reasons).
    # skipped / interrupted / failed: not evaluated; status_reason says why. Never a score.
    status: Mapped[str] = mapped_column(String(16))
    status_reason: Mapped[str | None] = mapped_column(String(64))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # Deleting the chat deletes this detail (and its claims); aggregates are separate.
    assistant_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    golden_case_id: Mapped[str | None] = mapped_column(String(64))
    run_id: Mapped[str | None] = mapped_column(String(64))
    message_fingerprint: Mapped[str | None] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(120))
    outcome: Mapped[str | None] = mapped_column(String(16))
    trace_complete: Mapped[bool | None] = mapped_column(Boolean)
    truncated_parts: Mapped[Any] = mapped_column(JSON, default=list)
    evaluator_version: Mapped[str | None] = mapped_column(String(64))
    metric_definition_version: Mapped[str | None] = mapped_column(String(64))
    score_formula_version: Mapped[str | None] = mapped_column(String(16))
    canonical_data_version: Mapped[str | None] = mapped_column(String(64))
    semantic_judge_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    n: Mapped[int | None] = mapped_column(Integer)
    d_s: Mapped[int | None] = mapped_column(Integer)
    d_c: Mapped[int | None] = mapped_column(Integer)
    m_s: Mapped[int | None] = mapped_column(Integer)
    m_c: Mapped[int | None] = mapped_column(Integer)
    u: Mapped[int | None] = mapped_column(Integer)
    a: Mapped[int | None] = mapped_column(Integer)
    g: Mapped[int | None] = mapped_column(Integer)
    g_assessed: Mapped[int | None] = mapped_column(Integer)
    true_ungrounded: Mapped[int | None] = mapped_column(Integer)
    false_grounded: Mapped[int | None] = mapped_column(Integer)
    unparsed: Mapped[int | None] = mapped_column(Integer)
    cai: Mapped[float | None] = mapped_column(Float)
    na_reasons: Mapped[Any] = mapped_column(JSON, default=list)
    duration_ms: Mapped[float | None] = mapped_column(Float)
    stored_bytes: Mapped[int] = mapped_column(Integer, default=0)  # this row + its claims

    claims: Mapped[list["EvalClaim"]] = relationship(
        back_populates="result", order_by="EvalClaim.ordinal", cascade="all, delete-orphan"
    )


class EvalClaim(Base):
    """One atomic claim, by position: no sentence text."""

    __tablename__ = "eval_claims"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    result_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("eval_results.id", ondelete="CASCADE"), index=True
    )
    claim_key: Mapped[str] = mapped_column(String(32))  # stable: same message + claim, same key
    ordinal: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32))
    spans: Mapped[Any] = mapped_column(JSON)  # [[start, end], ...]: own sentence first
    subject: Mapped[str | None] = mapped_column(String(64))
    args: Mapped[Any] = mapped_column(JSON)  # typed values (slugs, numbers), never sentences
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(48))
    method: Mapped[str] = mapped_column(String(24))
    grounding: Mapped[str] = mapped_column(String(16))
    grounding_reason: Mapped[str] = mapped_column(String(48))
    truth_assessable: Mapped[bool] = mapped_column(Boolean)
    grounding_assessable: Mapped[bool] = mapped_column(Boolean)
    source_refs: Mapped[Any] = mapped_column(JSON, default=list)  # reference.db tables
    evidence_refs: Mapped[Any] = mapped_column(JSON, default=list)  # tool call ids, never output

    result: Mapped[EvalResult] = relationship(back_populates="claims")


class EvalDailyAggregate(Base):
    """Anonymised trend: summed integer counts per day and compatible cohort. No message or
    conversation links, so deleting chats doesn't erase it; it has its own retention."""

    __tablename__ = "eval_daily_aggregates"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    mode: Mapped[str] = mapped_column(String(16), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    model: Mapped[str] = mapped_column(String(120), primary_key=True)
    evaluator_version: Mapped[str] = mapped_column(String(64), primary_key=True)
    metric_definition_version: Mapped[str] = mapped_column(String(64), primary_key=True)
    score_formula_version: Mapped[str] = mapped_column(String(16), primary_key=True)
    canonical_data_version: Mapped[str] = mapped_column(String(64), primary_key=True)
    responses: Mapped[int] = mapped_column(Integer, default=0)  # evaluated (scored + na)
    eligible: Mapped[int] = mapped_column(Integer, default=0)  # had a CAI
    not_evaluated: Mapped[int] = mapped_column(Integer, default=0)  # skipped/interrupted/failed
    n: Mapped[int] = mapped_column(Integer, default=0)
    d_s: Mapped[int] = mapped_column(Integer, default=0)
    d_c: Mapped[int] = mapped_column(Integer, default=0)
    m_s: Mapped[int] = mapped_column(Integer, default=0)
    m_c: Mapped[int] = mapped_column(Integer, default=0)
    u: Mapped[int] = mapped_column(Integer, default=0)
    a: Mapped[int] = mapped_column(Integer, default=0)
    g: Mapped[int] = mapped_column(Integer, default=0)
    g_assessed: Mapped[int] = mapped_column(Integer, default=0)
    true_ungrounded: Mapped[int] = mapped_column(Integer, default=0)
    false_grounded: Mapped[int] = mapped_column(Integer, default=0)
    unparsed: Mapped[int] = mapped_column(Integer, default=0)
    # The same sums restricted to eligible responses: the cohort CAI is computed from these.
    eligible_n: Mapped[int] = mapped_column(Integer, default=0)
    eligible_s: Mapped[int] = mapped_column(Integer, default=0)
    eligible_g: Mapped[int] = mapped_column(Integer, default=0)
    eligible_r: Mapped[int] = mapped_column(Integer, default=0)


class EvalMaintenanceLog(Base):
    """Every deletion the evaluator makes or is asked to make, so nothing goes silently."""

    __tablename__ = "eval_maintenance_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    action: Mapped[str] = mapped_column(String(32))
    rows: Mapped[int] = mapped_column(Integer, default=0)
    bytes: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(String(120))
