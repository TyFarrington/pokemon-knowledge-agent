"""Evaluator history in user.db: write, retain, delete, query and inspect.

Position-only storage. A claim row holds spans into the assistant message as saved in
`messages.content` (Unicode code points, end exclusive) and the message's SHA-256 fingerprint;
the inspector rebuilds claim text from that message only when the fingerprint still matches.
Answer text, claim sentences, questions, tool output and keys are never stored here.

Quota: evaluator-owned *logical* bytes, accounted per row when written (`stored_bytes`). It is
not the size of user.db on disk: SQLite free pages and the WAL can make the file larger, and
this build of SQLite has no `dbstat` to measure pages. Reaching the quota applies the configured
policy explicitly, and every deletion is written to `eval_maintenance_log`.
"""

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.evaluator.engine import ClaimVerdict, EvaluationResult
from app.evaluator.scoring import Counts, compute_cai_v1, metric_values
from app.models import AppSetting, Message
from app.models.evaluation import (
    COUNT_FIELDS,
    EvalClaim,
    EvalDailyAggregate,
    EvalMaintenanceLog,
    EvalResult,
)

MiB = 1024 * 1024
SETTINGS_KEY = "evaluator"
# Bumped in the same transaction as every user deletion of history. A job captures it when the
# turn is handed over and writes nothing if it changed by commit time: a queued or running
# evaluation can't recreate history the user just cleared.
EPOCH_KEY = "evaluator_history_epoch"
AGGREGATE_ROW_BYTES = 400  # accounted size of one anonymised daily-aggregate row
LOG_ROW_BYTES = 200
ROW_OVERHEAD = 96  # per stored row: keys, timestamps, SQLite record header (accounted)

Status = Literal["scored", "na", "skipped", "interrupted", "failed"]


@dataclass
class EvaluatorSettings:
    """User-controlled, stored in app_settings. Budgets are targets the runtime accounts for."""

    mode: Literal["off", "deterministic"] = "off"
    detail_retention_days: int | None = 90  # per-response detail; None = keep until quota
    aggregate_retention_days: int | None = None  # anonymised daily trend; None = keep
    quota_bytes: int = 250 * MiB  # evaluator-owned logical bytes
    on_quota: Literal["drop_oldest_details", "stop_recording_details"] = "drop_oldest_details"
    workers: int = 2
    trace_buffer_bytes: int = 64 * MiB  # active + pending evidence buffers (accounted)
    core_bytes: int = 256 * MiB  # whole evaluator target, includes the trace buffers
    queue_max_jobs: int = 256
    job_timeout_s: float = 60.0

    def validate(self) -> "EvaluatorSettings":
        if self.mode not in ("off", "deterministic"):
            raise ValueError("mode must be off or deterministic")
        if self.on_quota not in ("drop_oldest_details", "stop_recording_details"):
            raise ValueError("unknown quota policy")
        for name in ("detail_retention_days", "aggregate_retention_days"):
            value = getattr(self, name)
            if value is not None and value < 1:
                raise ValueError(f"{name} must be at least 1 day, or empty to keep")
        if not 0 <= self.workers <= 8 or self.trace_buffer_bytes > self.core_bytes:
            raise ValueError("workers must be 0-8 and trace buffers fit inside the core budget")
        if self.quota_bytes < MiB:
            raise ValueError("quota must be at least 1 MiB")
        return self


def load_settings(session: Session) -> EvaluatorSettings:
    row = session.get(AppSetting, SETTINGS_KEY, populate_existing=True)
    known = EvaluatorSettings.__dataclass_fields__
    stored = {k: v for k, v in (row.value if row else {}).items() if k in known}
    return EvaluatorSettings(**stored).validate()


def save_settings(session: Session, settings: EvaluatorSettings) -> None:
    value = asdict(settings.validate())
    stmt = insert(AppSetting).values(key=SETTINGS_KEY, value=value)
    session.execute(
        stmt.on_conflict_do_update(index_elements=[AppSetting.key], set_={"value": value})
    )


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_IDENTIFIER = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
REDACTED = "[not stored]"


# The evaluator's own vocabulary (never answer text): stat names, learn methods, relations...
VOCABULARY = frozenset(
    {
        "hp",
        "attack",
        "defense",
        "special_attack",
        "special_defense",
        "speed",
        "total",
        "level-up",
        "machine",
        "egg",
        "tutor",
        "use-item",
        "trade",
        "friendship",
        "super",
        "resisted",
        "immune",
        "neutral",
        "weak",
        "resistant",
        "legendary",
        "mythical",
        "type",
        "damage_class",
        "power",
        "accuracy",
        "physical",
        "special",
        "status",
    }
)


def safe_value(value: Any, known: frozenset[str] | None = None) -> Any:
    """What a claim may carry into storage: numbers, booleans and identifiers. With `known`
    (the live path), a string must be a reference-data name or evaluator vocabulary; anything
    else, such as an unrecognised name or free-text wording copied from the answer, is
    replaced and never stored."""
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        allowed = _IDENTIFIER.match(value) and (
            known is None or value in known or value in VOCABULARY
        )
        return value if allowed else REDACTED
    if isinstance(value, list | tuple):
        return [safe_value(v, known) for v in value]
    if isinstance(value, dict):
        return {k: safe_value(v, known) for k, v in value.items() if _IDENTIFIER.match(str(k))}
    return REDACTED


def claim_key(message_fingerprint: str | None, v: ClaimVerdict) -> str:
    """Stable: the same claim in the same message text gets the same key on re-evaluation."""
    basis = json.dumps(
        [message_fingerprint, v.kind, v.spans, v.subject, v.args], sort_keys=True, default=str
    )
    return hashlib.sha256(basis.encode()).hexdigest()[:32]


def _bytes(*values: Any) -> int:
    return ROW_OVERHEAD + sum(
        len(json.dumps(v, default=str, separators=(",", ":"))) for v in values
    )


@dataclass
class JobMeta:
    """Where a response came from: never its text."""

    trace_id: Any
    mode: Literal["dynamic", "offline"]
    provider: str
    model: str
    assistant_message_id: int | None = None
    conversation_id: Any = None
    golden_case_id: str | None = None
    run_id: str | None = None
    message_fingerprint: str | None = None
    outcome: str | None = None
    history_epoch: int | None = None  # the history version this turn belongs to


@dataclass
class RecordOutcome:
    result_id: Any
    detail_stored: bool
    discarded: str | None = None  # "history_cleared" / "message_deleted": nothing was written
    freed_bytes: int = 0
    notes: list[str] = field(default_factory=list)


def record(
    session: Session,
    settings: EvaluatorSettings,
    meta: JobMeta,
    status: Status,
    status_reason: str | None = None,
    result: EvaluationResult | None = None,
    now: datetime | None = None,
    known: frozenset[str] | None = None,
) -> RecordOutcome:
    """Write one response's outcome (the caller commits: one transaction per response).
    Not-evaluated statuses carry no counts and no score. Writes nothing at all (and says why)
    if the user cleared history since the turn was handed over, or deleted its chat."""
    now = now or datetime.now(UTC)
    # Take SQLite's write lock before reading anything: a transaction that reads first and
    # writes later can be refused outright ("database is locked") when another writer is busy,
    # whereas waiting for the lock up front honours the busy timeout.
    session.execute(text("UPDATE eval_maintenance_log SET id = id WHERE 0"))
    if meta.history_epoch is not None and meta.history_epoch != history_epoch(session):
        return RecordOutcome(result_id=None, detail_stored=False, discarded="history_cleared")
    if (
        meta.assistant_message_id is not None
        and session.get(Message, meta.assistant_message_id) is None
    ):
        return RecordOutcome(result_id=None, detail_stored=False, discarded="message_deleted")
    row = EvalResult(
        created_at=now,
        trace_id=meta.trace_id,
        mode=meta.mode,
        status=status,
        status_reason=status_reason,
        conversation_id=meta.conversation_id,
        assistant_message_id=meta.assistant_message_id,
        golden_case_id=meta.golden_case_id,
        run_id=meta.run_id,
        message_fingerprint=meta.message_fingerprint,
        provider=meta.provider,
        model=meta.model,
        outcome=meta.outcome,
        truncated_parts=[],
        na_reasons=[],
    )
    claims: list[EvalClaim] = []
    if result is not None:
        row.trace_complete = result.trace_complete
        row.truncated_parts = result.truncated_parts
        row.evaluator_version = result.evaluator_version
        row.metric_definition_version = result.metric_definition_version
        row.score_formula_version = result.score_formula_version
        row.canonical_data_version = result.canonical_data_version
        row.semantic_judge_enabled = result.semantic_judge_enabled
        for name in COUNT_FIELDS:
            setattr(row, name, result.counts[name])
        row.cai = result.cai
        row.na_reasons = result.na_reasons
        row.duration_ms = result.duration_ms
        for i, v in enumerate(result.claims):
            claims.append(
                EvalClaim(
                    claim_key=claim_key(meta.message_fingerprint, v),
                    ordinal=i,
                    kind=v.kind,
                    spans=[list(s) for s in v.spans],
                    subject=safe_value(v.subject, known),
                    args=safe_value(v.args, known),
                    status=v.status,
                    reason=v.reason,
                    method=v.method,
                    grounding=v.grounding,
                    grounding_reason=v.grounding_reason,
                    truth_assessable=v.truth_assessable,
                    grounding_assessable=v.grounding_assessable,
                    source_refs=v.source_refs,
                    evidence_refs=v.evidence_refs,
                )
            )
    size = _bytes(
        *(getattr(row, c.name) for c in EvalResult.__table__.columns if c.name != "stored_bytes")
    )
    size += sum(
        _bytes(
            c.claim_key,
            c.kind,
            c.spans,
            c.subject,
            c.args,
            c.status,
            c.reason,
            c.method,
            c.grounding,
            c.grounding_reason,
            c.source_refs,
            c.evidence_refs,
        )
        for c in claims
    )
    row.stored_bytes = size
    outcome = RecordOutcome(result_id=row.id, detail_stored=True)

    used = evaluator_bytes(session)
    if used + size + AGGREGATE_ROW_BYTES > settings.quota_bytes:
        if settings.on_quota == "drop_oldest_details":
            need = used + size + AGGREGATE_ROW_BYTES - settings.quota_bytes
            outcome.freed_bytes = _drop_oldest(session, need, now)
            if evaluator_bytes(session) + size + AGGREGATE_ROW_BYTES > settings.quota_bytes:
                outcome.detail_stored = False  # aggregates alone fill the quota
        else:
            outcome.detail_stored = False
        if not outcome.detail_stored:
            _log(
                session,
                "detail_not_recorded",
                1,
                size,
                f"quota {settings.quota_bytes} B reached ({settings.on_quota})",
                now,
            )
            outcome.notes.append("detail_not_recorded")
    if outcome.detail_stored:
        row.claims = claims
        session.add(row)
    _aggregate(session, row, now.date())
    session.flush()
    return outcome


def _aggregate(session: Session, row: EvalResult, day: date) -> None:
    key = {
        "day": day,
        "mode": row.mode,
        "provider": row.provider,
        "model": row.model,
        "evaluator_version": row.evaluator_version or "",
        "metric_definition_version": row.metric_definition_version or "",
        "score_formula_version": row.score_formula_version or "",
        "canonical_data_version": row.canonical_data_version or "",
    }
    agg = session.get(EvalDailyAggregate, tuple(key.values())) or EvalDailyAggregate(
        **key,
        responses=0,
        eligible=0,
        not_evaluated=0,
        **dict.fromkeys(COUNT_FIELDS, 0),
        eligible_n=0,
        eligible_s=0,
        eligible_g=0,
        eligible_r=0,
    )
    if row.status in ("skipped", "interrupted", "failed"):
        agg.not_evaluated += 1
    else:
        agg.responses += 1
        for name in COUNT_FIELDS:
            setattr(agg, name, getattr(agg, name) + (getattr(row, name) or 0))
        if row.cai is not None:
            agg.eligible += 1
            agg.eligible_n += row.n or 0
            agg.eligible_s += (row.d_s or 0) + (row.m_s or 0)
            agg.eligible_g += row.g or 0
            agg.eligible_r += (row.d_s or 0) + (row.d_c or 0) + (row.m_s or 0) + (row.m_c or 0)
    session.add(agg)


def evaluator_bytes(session: Session) -> int:
    details = session.scalar(select(func.coalesce(func.sum(EvalResult.stored_bytes), 0))) or 0
    aggregates = session.scalar(select(func.count()).select_from(EvalDailyAggregate)) or 0
    logs = session.scalar(select(func.count()).select_from(EvalMaintenanceLog)) or 0
    return int(details) + aggregates * AGGREGATE_ROW_BYTES + logs * LOG_ROW_BYTES


def _log(
    session: Session, action: str, rows: int, size: int, reason: str, now: datetime | None = None
) -> None:
    """Record a deletion. The same action for the same reason on the same day adds to one row
    (rows and bytes summed), so the log can't grow without bound and crowd out the history it
    describes; nothing is lost from the record."""
    now = now or datetime.now(UTC)
    reason = reason[:120]
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    session.flush()
    existing = session.scalars(
        select(EvalMaintenanceLog).where(
            EvalMaintenanceLog.action == action,
            EvalMaintenanceLog.reason == reason,
            EvalMaintenanceLog.at >= day_start,
            EvalMaintenanceLog.at < day_start + timedelta(days=1),
        )
    ).first()
    if existing:
        existing.rows += rows
        existing.bytes += size
        existing.at = now
    else:
        session.add(EvalMaintenanceLog(at=now, action=action, rows=rows, bytes=size, reason=reason))


def _drop_oldest(session: Session, need: int, now: datetime) -> int:
    """Delete the oldest per-response details until `need` bytes are free. Their counts are
    already in the daily aggregates, so the trend survives."""
    freed, rows = 0, 0
    for rid, size in session.execute(
        select(EvalResult.id, EvalResult.stored_bytes).order_by(EvalResult.created_at)
    ):
        if freed >= need:
            break
        session.execute(delete(EvalResult).where(EvalResult.id == rid))
        freed, rows = freed + size, rows + 1
    if rows:
        _log(
            session,
            "quota_drop_oldest_details",
            rows,
            freed,
            "evaluation history quota reached",
            now,
        )
    return freed


def apply_retention(
    session: Session, settings: EvaluatorSettings, now: datetime | None = None
) -> dict[str, int]:
    """Delete what the retention settings say has expired, and log it."""
    now = now or datetime.now(UTC)
    out = {"details": 0, "aggregates": 0}
    if settings.detail_retention_days is not None:
        cutoff = now - timedelta(days=settings.detail_retention_days)
        old = session.execute(
            select(EvalResult.id, EvalResult.stored_bytes).where(EvalResult.created_at < cutoff)
        ).all()
        if old:
            session.execute(delete(EvalResult).where(EvalResult.created_at < cutoff))
            _log(
                session,
                "retention_details",
                len(old),
                sum(s for _, s in old),
                f"older than {settings.detail_retention_days} days",
                now,
            )
            out["details"] = len(old)
    if settings.aggregate_retention_days is not None:
        cutoff_day = (now - timedelta(days=settings.aggregate_retention_days)).date()
        n = (
            session.scalar(
                select(func.count())
                .select_from(EvalDailyAggregate)
                .where(EvalDailyAggregate.day < cutoff_day)
            )
            or 0
        )
        if n:
            session.execute(delete(EvalDailyAggregate).where(EvalDailyAggregate.day < cutoff_day))
            _log(
                session,
                "retention_aggregates",
                n,
                n * AGGREGATE_ROW_BYTES,
                f"older than {settings.aggregate_retention_days} days",
                now,
            )
            out["aggregates"] = n
    return out


def history_epoch(session: Session) -> int:
    row = session.get(AppSetting, EPOCH_KEY, populate_existing=True)
    return int(row.value) if row else 0


def _bump_epoch(session: Session) -> int:
    new = history_epoch(session) + 1
    stmt = insert(AppSetting).values(key=EPOCH_KEY, value=new)
    session.execute(
        stmt.on_conflict_do_update(index_elements=[AppSetting.key], set_={"value": new})
    )
    return new


def delete_details(session: Session) -> int:
    rows, size = session.execute(
        select(func.count(), func.coalesce(func.sum(EvalResult.stored_bytes), 0)).select_from(
            EvalResult
        )
    ).one()
    session.execute(delete(EvalResult))  # claims cascade
    _bump_epoch(session)  # anything queued or running belongs to the history just deleted
    _log(session, "user_deleted_details", rows, int(size), "deleted by the user")
    return rows


def delete_all(session: Session) -> dict[str, int]:
    """Erase all evaluator history: details, anonymised daily totals and the maintenance log
    itself, so nothing about past evaluations remains. Settings (the user's choices) stay."""
    details = session.scalar(select(func.count()).select_from(EvalResult)) or 0
    aggregates = session.scalar(select(func.count()).select_from(EvalDailyAggregate)) or 0
    logs = session.scalar(select(func.count()).select_from(EvalMaintenanceLog)) or 0
    session.execute(delete(EvalResult))  # claims cascade
    session.execute(delete(EvalDailyAggregate))
    session.execute(delete(EvalMaintenanceLog))
    _bump_epoch(session)  # anything queued or running belongs to the history just deleted
    return {"details": details, "aggregates": aggregates, "log_entries": logs}


def delete_aggregates(session: Session) -> int:
    rows = session.scalar(select(func.count()).select_from(EvalDailyAggregate)) or 0
    session.execute(delete(EvalDailyAggregate))
    _log(
        session, "user_deleted_aggregates", rows, rows * AGGREGATE_ROW_BYTES, "deleted by the user"
    )
    return rows


# --- Queries --------------------------------------------------------------------------------


def _counts(row: EvalResult) -> Counts | None:
    if row.n is None:
        return None
    return Counts(**{name: getattr(row, name) for name in COUNT_FIELDS})


def _point(row: EvalResult) -> dict[str, Any]:
    c = _counts(row)
    return {
        "id": str(row.id),
        "trace_id": str(row.trace_id),
        "created_at": row.created_at.isoformat(),
        "mode": row.mode,
        "provider": row.provider,
        "model": row.model,
        "status": row.status,
        "status_reason": row.status_reason,
        "assistant_message_id": row.assistant_message_id,
        "golden_case_id": row.golden_case_id,
        "cai": row.cai,
        "na_reasons": row.na_reasons,
        "counts": None if c is None else asdict(c),
        "metrics": None
        if c is None
        else {
            k: {"numerator": r.numerator, "denominator": r.denominator, "value": r.value}
            for k, r in metric_values(c).items()
        },
        "versions": {
            "evaluator": row.evaluator_version,
            "metric_definition": row.metric_definition_version,
            "score_formula": row.score_formula_version,
            "canonical_data": row.canonical_data_version,
            "semantic_judge_enabled": row.semantic_judge_enabled,
        },
    }


def points(
    session: Session,
    mode: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """One point per response, oldest first. Not-evaluated and N/A responses are points with a
    null score and a reason: gaps, never zeros."""
    q = select(EvalResult)
    if mode:
        q = q.where(EvalResult.mode == mode)
    if provider:
        q = q.where(EvalResult.provider == provider)
    if model:
        q = q.where(EvalResult.model == model)
    if since:
        q = q.where(EvalResult.created_at >= since)
    if until:
        q = q.where(EvalResult.created_at < until)
    rows = session.scalars(q.order_by(EvalResult.created_at.desc()).limit(limit)).all()
    return [_point(row) for row in reversed(rows)]


def trend(
    session: Session, mode: str | None = None, provider: str | None = None, model: str | None = None
) -> list[dict[str, Any]]:
    """Daily cohort CAI from the anonymised aggregates (survives detail deletion). Each day and
    version cohort is its own row: incompatible versions are never merged. Responses that were
    never evaluated (skipped, interrupted, failed) have no versions, so they form their own row
    per day (versions blank, CAI null): counted, never credited to an evaluator version."""
    q = select(EvalDailyAggregate)
    if mode:
        q = q.where(EvalDailyAggregate.mode == mode)
    if provider:
        q = q.where(EvalDailyAggregate.provider == provider)
    if model:
        q = q.where(EvalDailyAggregate.model == model)
    out = []
    for a in session.scalars(q.order_by(EvalDailyAggregate.day)):
        eligible = Counts(
            n=a.eligible_n,
            d_s=a.eligible_s,
            d_c=a.eligible_r - a.eligible_s,
            u=a.eligible_n - a.eligible_r,
            g=a.eligible_g,
            g_assessed=a.eligible_n,
        )
        cai = compute_cai_v1(eligible) if a.eligible else None
        out.append(
            {
                "day": a.day.isoformat(),
                "mode": a.mode,
                "provider": a.provider,
                "model": a.model,
                "versions": [
                    a.evaluator_version,
                    a.metric_definition_version,
                    a.score_formula_version,
                    a.canonical_data_version,
                ],
                "responses": a.responses,
                "eligible": a.eligible,
                "not_evaluated": a.not_evaluated,
                "cai": None if cai is None else cai.value,
                "counts": {name: getattr(a, name) for name in COUNT_FIELDS},
                # The sums the cohort CAI comes from, so days or models can be combined by
                # adding integers (never by averaging CAI values).
                "eligible_counts": {
                    "n": a.eligible_n,
                    "s": a.eligible_s,
                    "g": a.eligible_g,
                    "r": a.eligible_r,
                },
            }
        )
    return out


def inspect(
    session: Session, result_id: Any, golden_answers: dict[str, str] | None = None
) -> dict[str, Any] | None:
    """A response's verdicts, with claim text rebuilt from the original message only if its
    fingerprint still matches. Missing or changed message: no text, never a reconstruction."""
    row = session.get(EvalResult, result_id)
    if row is None:
        return None
    source_text: str | None = None
    message_state = "not_applicable"
    if row.assistant_message_id is not None:
        message = session.get(Message, row.assistant_message_id)
        source_text = message.content if message else None
        message_state = "missing" if message is None else "available"
    elif row.golden_case_id is not None:
        source_text = (golden_answers or {}).get(row.golden_case_id)
        message_state = "missing" if source_text is None else "available"
    if source_text is not None and row.message_fingerprint != fingerprint(source_text):
        message_state, source_text = "changed", None
    claims = []
    for c in row.claims:
        text = None
        if source_text is not None and all(0 <= s <= e <= len(source_text) for s, e in c.spans):
            text = [source_text[s:e] for s, e in c.spans]
        claims.append(
            {
                "claim_key": c.claim_key,
                "kind": c.kind,
                "spans": c.spans,
                "subject": c.subject,
                "args": c.args,
                "status": c.status,
                "reason": c.reason,
                "method": c.method,
                "grounding": c.grounding,
                "grounding_reason": c.grounding_reason,
                "truth_assessable": c.truth_assessable,
                "grounding_assessable": c.grounding_assessable,
                "source_refs": c.source_refs,
                "evidence_refs": c.evidence_refs,
                "text": text,
            }
        )
    return {"result": _point(row), "message": message_state, "claims": claims}
