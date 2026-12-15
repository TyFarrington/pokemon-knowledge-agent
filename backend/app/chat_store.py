"""Persisted chat history (single local user). The server, not the browser, owns history."""

import json
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.agent.loop import ChatMessage
from app.models import Conversation, Message, ToolCall
from app.models.column_types import utcnow

HISTORY_LIMIT = 40  # messages replayed to the model per turn
MAX_RESULT_CHARS = 64_000  # cap per stored tool result; a full Pokédex entry is ~15k
REPLAY_RESULT_TURNS = 2  # answers whose tool results are replayed in full (capped)
REPLAY_RESULT_CHARS = 16_000  # per replayed result; the largest Pokédex entry (Mew) fits


class ConversationSummary(BaseModel):
    id: uuid.UUID
    title: str
    updated_at: datetime
    message_count: int


class StoredTool(BaseModel):
    name: str
    ok: bool


class StoredMessage(BaseModel):
    role: str
    content: str
    error: str | None
    model: str | None
    created_at: datetime
    tools: list[StoredTool]
    entities: list[str]


class ConversationDetail(BaseModel):
    id: uuid.UUID
    title: str
    model: str | None
    messages: list[StoredMessage]


def create_conversation(session: Session, first_message: str, model: str) -> Conversation:
    title = " ".join(first_message.split())[:80] or "New conversation"
    conversation = Conversation(title=title, model=model)
    session.add(conversation)
    session.flush()
    return conversation


def get_conversation(session: Session, conversation_id: uuid.UUID) -> Conversation | None:
    return session.get(Conversation, conversation_id)


def history(session: Session, conversation: Conversation) -> list[ChatMessage]:
    """Recent turns to replay to the model, including the tool calls behind each answer.

    Without the calls, the model sees earlier answers with no lookups behind them and wrongly
    "retracts" grounded facts or denies having checked. Results are replayed for the last
    `REPLAY_RESULT_TURNS` answers (capped); older ones say they were omitted. Failed answers
    with no text are skipped.
    """
    rows = session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.seq.desc())
        .limit(HISTORY_LIMIT)
        .options(selectinload(Message.tool_calls))
    ).all()
    answered = [m for m in rows if m.role == "assistant" and m.content]
    with_results = {m.id for m in answered[:REPLAY_RESULT_TURNS]}  # rows are newest first
    replay: list[ChatMessage] = []
    for m in reversed(rows):
        if not m.content:
            continue
        if m.role == "assistant" and m.tool_calls:
            replay += replay_tool_calls(m.tool_calls, include_results=m.id in with_results)
        replay.append(ChatMessage(role=m.role, content=m.content))  # type: ignore[arg-type]
    return replay


class ReplayableCall(Protocol):
    """A stored ToolCall row, or the same fields from an eval run."""

    id: int
    name: str
    arguments: Any
    ok: bool
    result: Any


def replay_tool_calls(calls: Sequence[ReplayableCall], include_results: bool) -> list[ChatMessage]:
    """The messages that tell the model which tools an earlier answer used (and what they
    returned): one assistant tool-call message, then one tool message per call."""
    ids = [f"history_{c.id}" for c in calls]
    replay = [
        ChatMessage(
            role="assistant",
            content=None,
            tool_calls=[
                {
                    "id": call_id,
                    "type": "function",
                    "function": {
                        "name": c.name,
                        "arguments": c.arguments
                        if isinstance(c.arguments, str)
                        else json.dumps(c.arguments),
                    },
                }
                for call_id, c in zip(ids, calls, strict=True)
            ],
        )
    ]
    for call_id, c in zip(ids, calls, strict=True):
        if include_results:
            body = json.dumps(
                c.result if c.ok else {"error": c.result}, default=str, separators=(",", ":")
            )
            if len(body) > REPLAY_RESULT_CHARS:
                body = body[:REPLAY_RESULT_CHARS] + " …(truncated in history)"
        else:
            body = json.dumps(
                {
                    "omitted": "Result left out of replayed history to save space. This call "
                    f"really ran ({'ok' if c.ok else 'failed'}); run it again if you need it."
                }
            )
        replay.append(ChatMessage(role="tool", content=body, tool_call_id=call_id))
    return replay


def add_message(
    session: Session,
    conversation: Conversation,
    role: str,
    content: str,
    model: str | None = None,
    error: str | None = None,
) -> Message:
    next_seq = session.scalar(
        select(func.coalesce(func.max(Message.seq), 0) + 1).where(
            Message.conversation_id == conversation.id
        )
    )
    message = Message(
        conversation_id=conversation.id,
        seq=next_seq,
        role=role,
        content=content,
        model=model,
        error=error,
    )
    session.add(message)
    conversation.updated_at = utcnow()
    session.flush()
    return message


def _clip(result: Any) -> Any:
    text = json.dumps(result, default=str)
    if len(text) <= MAX_RESULT_CHARS:
        return result
    return {"truncated": True, "preview": text[:MAX_RESULT_CHARS]}


def _parse_arguments(arguments: str | None) -> Any:
    try:
        return json.loads(arguments) if arguments else {}
    except json.JSONDecodeError:
        return {"raw": arguments}


def add_tool_call(
    session: Session,
    message: Message,
    *,
    name: str,
    arguments: str | None,
    ok: bool,
    result: Any,
    entities: list[str],
    duration_ms: int,
) -> None:
    session.add(
        ToolCall(
            message_id=message.id,
            name=name,
            arguments=_parse_arguments(arguments),
            ok=ok,
            result=_clip(result),
            entities=entities,
            duration_ms=duration_ms,
        )
    )


def list_conversations(session: Session, limit: int = 50) -> list[ConversationSummary]:
    counts = (
        select(Message.conversation_id, func.count().label("n"))
        .group_by(Message.conversation_id)
        .subquery()
    )
    rows = session.execute(
        select(Conversation, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.conversation_id == Conversation.id)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    ).all()
    return [
        ConversationSummary(id=c.id, title=c.title, updated_at=c.updated_at, message_count=n)
        for c, n in rows
    ]


def conversation_detail(session: Session, conversation_id: uuid.UUID) -> ConversationDetail | None:
    conversation = session.scalar(
        select(Conversation)
        .where(Conversation.id == conversation_id)
        .options(selectinload(Conversation.messages).selectinload(Message.tool_calls))
    )
    if conversation is None:
        return None
    return ConversationDetail(
        id=conversation.id,
        title=conversation.title,
        model=conversation.model,
        messages=[
            StoredMessage(
                role=m.role,
                content=m.content,
                error=m.error,
                model=m.model,
                created_at=m.created_at,
                tools=[StoredTool(name=t.name, ok=t.ok) for t in m.tool_calls],
                entities=list(dict.fromkeys(e for t in m.tool_calls for e in t.entities)),
            )
            for m in conversation.messages
        ],
    )


def delete_conversation(session: Session, conversation_id: uuid.UUID) -> bool:
    conversation = session.get(Conversation, conversation_id)
    if conversation is None:
        return False
    session.delete(conversation)
    session.flush()
    return True
