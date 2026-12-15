"""Evaluator endpoints: status, settings, history, the claim inspector and deletion.
The side panel reads these; nothing here runs an evaluation or calls a provider."""

import uuid
from datetime import datetime
from functools import cache
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.db import get_engine
from app.evaluator import runtime, store
from app.evaluator.store import EvaluatorSettings
from app.routes import LocalOnly, SessionDep

router = APIRouter()


@cache
def golden_answers() -> dict[str, str]:
    """Offline results point at golden fixtures in the repo, not chat messages."""
    from evals.golden.replay import load

    return {c.id: c.reference_answer for c in load().cases}


def build_service(settings: EvaluatorSettings) -> runtime.EvaluationService:
    return runtime.EvaluationService(get_engine(), settings, golden_answers=golden_answers)


class SettingsBody(BaseModel):
    mode: Literal["off", "deterministic"]
    detail_retention_days: int | None = Field(default=90, ge=1, le=3650)
    aggregate_retention_days: int | None = Field(default=None, ge=1, le=36500)
    quota_mib: int = Field(default=250, ge=1, le=10_240)
    on_quota: Literal["drop_oldest_details", "stop_recording_details"] = "drop_oldest_details"


# Every evaluator endpoint is local-only: the inspector returns text rebuilt from the user's
# chats, and history is private. In the desktop app the per-launch token applies as well.
Name = Annotated[str | None, Query(max_length=120, pattern=r"^[\w./:@-]+$")]


@router.get("/evaluator/status")
def evaluator_status(_: LocalOnly, session: SessionDep) -> dict:
    service = runtime.service()
    if service is None:
        return {"mode": "off", "running": False, "settings": store.load_settings(session).__dict__}
    return service.status()


@router.get("/evaluator/settings")
def get_evaluator_settings(_: LocalOnly, session: SessionDep) -> dict:
    return store.load_settings(session).__dict__


@router.put("/evaluator/settings")
def put_evaluator_settings(body: SettingsBody, _: LocalOnly, session: SessionDep) -> dict:
    current = store.load_settings(session)
    current.mode = body.mode
    current.detail_retention_days = body.detail_retention_days
    current.aggregate_retention_days = body.aggregate_retention_days
    current.quota_bytes = body.quota_mib * store.MiB
    current.on_quota = body.on_quota
    try:
        store.save_settings(session, current)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    session.commit()
    runtime.install(build_service(current) if current.mode != "off" else None)
    return current.__dict__


@router.get("/evaluations")
def evaluations(
    _: LocalOnly,
    session: SessionDep,
    mode: Literal["dynamic", "offline"] | None = None,
    provider: Name = None,
    model: Name = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 500,
) -> list[dict]:
    """One point per response, oldest first; null scores are gaps with a reason."""
    return store.points(session, mode, provider, model, since, until, limit)


@router.get("/evaluations/trend")
def evaluation_trend(
    _: LocalOnly,
    session: SessionDep,
    mode: Literal["dynamic", "offline"] | None = None,
    provider: Name = None,
    model: Name = None,
) -> list[dict]:
    """Daily cohort CAI from anonymised aggregates (kept after details are deleted). Only the
    dimensions the aggregates actually record (day, mode, provider, model, versions) can be
    filtered; per-question category filters need the per-response points instead."""
    return store.trend(session, mode, provider, model)


@router.get("/evaluations/{result_id}")
def evaluation_detail(result_id: uuid.UUID, _: LocalOnly, session: SessionDep) -> dict:
    detail = store.inspect(session, result_id, golden_answers())
    if detail is None:
        raise HTTPException(404, "No stored evaluation with that id (it may have been deleted).")
    return detail


def _history_cleared(session) -> None:
    """Tell the running evaluator, so queued work from the deleted history is dropped."""
    service = runtime.service()
    if service is not None:
        service.history_cleared(store.history_epoch(session))


@router.delete("/evaluations")
def delete_evaluation_details(_: LocalOnly, session: SessionDep) -> dict:
    rows = store.delete_details(session)
    session.commit()
    _history_cleared(session)
    return {"deleted_details": rows}


@router.delete("/evaluator/history")
def delete_all_evaluator_history(_: LocalOnly, session: SessionDep) -> dict:
    """Everything: details, daily totals and the deletion log. Settings stay."""
    deleted = store.delete_all(session)
    session.commit()
    _history_cleared(session)
    return {"deleted": deleted}


@router.delete("/evaluations/aggregates")
def delete_evaluation_aggregates(_: LocalOnly, session: SessionDep) -> dict:
    rows = store.delete_aggregates(session)
    session.commit()
    return {"deleted_aggregates": rows}
