"""The single Pokémon agent: one tool-calling loop over the fixed tool list.

LiteLLM handles providers (Claude, OpenAI, LM Studio…); this module owns everything that matters
for correctness: the rules in the system prompt, which tools exist, running them against
the database, and a hard step limit. Output is a stream of `AgentEvent`s for the chat UI.
"""

import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any, Literal

import litellm
from openai import OpenAIError
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agent.limits import call_limits, timeout_message, with_retries
from app.agent.tools import TOOLS_BY_NAME, execute, tool_specs
from app.config import get_settings
from app.evaluator.trace import (
    EvalTrace,
    ModelStep,
    NoopSink,
    ToolStep,
    TraceLimits,
    TraceRef,
    TraceSink,
    prompt_version,
    redact,
)
from app.lm_studio import NO_KEY
from app.models.column_types import utcnow

log = logging.getLogger(__name__)

# LiteLLM prints red "Provider List" hints to stdout on internal lookups it then recovers from
# (1.112: once per LM Studio call). Errors still raise and are reported through friendly_error.
litellm.suppress_debug_info = True

SYSTEM_PROMPT = """\
You are the Pokédex Knowledge Agent. You answer questions about Pokémon using ONLY the tools
provided, which read from a verified database.

Knowledge base scope: all Gen 1 Pokémon (#1–151) plus every member of their evolution families
(e.g. Pichu, Crobat, Steelix, all Eeveelutions). Move learnsets come from Red/Blue/Yellow; a
family member that isn't in those games has the Gen 1 moves it learns in its first games (each
result says which). Later-generation moves aren't in the knowledge base.
Type matchups use the modern type chart.

Rules:
- Every factual claim (stats, types, abilities, moves, matchups, evolutions, counters) must come
  from a tool result in this conversation. Never rely on memory for facts; if you didn't look it
  up, look it up.
- If a tool says something isn't in the knowledge base, say so plainly. Don't guess.
- Prefer one well-chosen tool call over many; chain calls only when the question needs it.
- Counters and "similar stat spread" are computed by the database; explain them briefly when
  you use them.
- Use semantic_search for fuzzy descriptions or themes, search_pokemon for exact filters,
  and get_similar_stats for measured stat similarity. Semantic candidates may not meet every
  requested constraint: check their returned facts. Ranking is never factual confidence.
- Answer concisely in Markdown. Use Pokémon names as they appear in tool results.
- "Who would win" / "X vs Y" / "at level N" / "with these moves": use simulate_battle. Lead
  with the win rate over its runs; the sample battle is one example and may go against the
  odds, so say so if it does. Name the move that decided it and end with a Markdown link
  [Watch this fight](watch_url) using the exact watch_url. Mention ignored_moves if present.
  If the result has warnings, lead with them: that fight isn't a meaningful prediction.
- "Is X a good counter to Y" / "how does X do against Y": use compare_matchup. Don't reason
  about resistances or damage from memory; its damage figures are rough level-50 estimates,
  so present them as estimates.
- get_pokemon is complete: it already has the whole evolution family, every move with its
  effect, and full ability text, so don't call get_evolution_chain for the same Pokémon.
  Prefer thorough answers that cover what a curious trainer would ask next.
- Don't announce lookups ("I'll check that now"); just call the tool. The app shows lookups.
- Earlier turns include the tool calls you really made and their results (older results may
  be omitted to save space). Reuse them instead of repeating a call, re-run a call only when
  you need an omitted result, and use them to answer truthfully if asked what you looked up.
- If a tool says a name wasn't found and suggests close matches, say which one you used.
"""

EventType = Literal["conversation", "token", "tool_call", "tool_result", "done", "error"]
Completion = Callable[..., Awaitable[Any]]


class AgentEvent(BaseModel):
    type: EventType
    data: dict[str, Any] = {}
    # Server-side only (persisted for auditing, never streamed): full tool results can be large.
    audit: dict[str, Any] | None = None

    def sse(self) -> str:
        return f"event: {self.type}\ndata: {json.dumps(self.data, default=str)}\n\n"


class ChatMessage(BaseModel):
    """One replayed message. Assistant turns can carry the tool calls behind them, followed by
    `role="tool"` results, so the model knows what it actually looked up in earlier turns."""

    role: Literal["user", "assistant", "tool"]
    content: str | None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None

    def for_llm(self) -> dict[str, Any]:
        message = self.model_dump(exclude_none=True)
        message.setdefault("content", None)  # an assistant tool-call turn has no text
        return message


EMPTY_REPLY = (
    "The model finished without writing an answer. Try again, or pick another model. "
    "A thinking model can sometimes spend its whole reply on hidden reasoning."
)


def scrub(text: str, secrets: Sequence[str] = ()) -> str:
    """Remove secrets from text bound for the user or user.db: the exact keys this call used
    (whatever their shape), then anything key-shaped (app.evaluator.trace.redact)."""
    for secret in secrets:
        if len(secret) >= 8:  # never blank out a short common word
            text = text.replace(secret, "[redacted]")
    return redact(text)


def friendly_error(
    exc: Exception, model: str, timeout_s: float | None = None, secrets: Sequence[str] = ()
) -> str:
    """One readable line for the chat. Only the last fallback quotes the provider's own text,
    and it's scrubbed first: a provider's error can echo part of a request or a key (F5)."""
    provider = model.split("/", 1)[0]
    # LiteLLM wraps an error that happens mid-stream (a stall, a dropped connection) in
    # MidStreamFallbackError; the message belongs to the error inside it.
    inner = getattr(exc, "original_exception", None)
    if isinstance(exc, litellm.exceptions.MidStreamFallbackError) and isinstance(inner, Exception):
        exc = inner
    if isinstance(exc, litellm.exceptions.Timeout):  # before APIConnectionError: openai's subclass
        return timeout_message(timeout_s) if timeout_s else "The model didn't respond in time."
    if isinstance(exc, litellm.exceptions.AuthenticationError):
        return f"The {provider} API key is missing or invalid. Add or replace it in Settings."
    # A local server that isn't running reaches us as InternalServerError("... Connection error."),
    # not as APIConnectionError, through the OpenAI-compatible client LiteLLM uses for LM Studio.
    refused = isinstance(exc, litellm.exceptions.InternalServerError) and (
        "connection error" in str(exc).lower()
    )
    if isinstance(exc, litellm.exceptions.APIConnectionError) or refused:
        if provider == "lm_studio":
            return (
                "Couldn't reach the LM Studio server. Is it running (Developer tab → Start server)?"
            )
        return f"Couldn't reach {provider}. Check your network."
    if isinstance(exc, litellm.exceptions.RateLimitError):
        return f"{provider} is rate-limiting requests. Wait a moment and try again."
    if isinstance(exc, litellm.exceptions.NotFoundError):
        return f"Model '{model}' wasn't found at {provider}. Check LLM_MODELS in .env."
    return f"{provider} returned an error: {scrub(str(exc), secrets)}"


def _call_secrets(llm_kwargs: dict[str, Any]) -> list[str]:
    """The key this call sent, if any (not LM Studio's no-key placeholder)."""
    key = llm_kwargs.get("api_key")
    return [key] if isinstance(key, str) and key != NO_KEY else []


async def _stream_step(
    completion: Completion,
    model: str,
    messages: list[dict[str, Any]],
    llm_kwargs: dict[str, Any],
    meta: dict[str, Any] | None,
) -> AsyncIterator[tuple[str | None, list[dict[str, Any]] | None]]:
    """Yield (text_delta, None) while streaming, then (None, tool_calls) once at the end.

    `meta` collects what the provider reports about the response, for the trace: its id and
    token usage, when it sends them (some send usage only on a final chunk with no choices).
    None when the evaluator is off: then nothing beyond the answer is read from the chunks.
    Tracing doesn't change the request."""
    # `llm_kwargs` may carry the provider's own model name (an LM Studio model is enabled as
    # lm_studio/<server>/<model> but called as lm_studio/<model>); it wins over `model`. The
    # operational limits (timeout, output cap) are defaults that a caller's own kwargs override.
    kwargs = {
        "model": model,
        "messages": messages,
        "tools": tool_specs(),
        "stream": True,
        **call_limits(model),
        **llm_kwargs,
    }
    # Only opening the stream is retried: an error after tokens have streamed is not.
    response = await with_retries(lambda: completion(**kwargs), get_settings().llm_retries)
    calls: dict[int, dict[str, Any]] = {}
    try:
        async for chunk in response:
            if meta is not None:
                if isinstance(getattr(chunk, "id", None), str):
                    meta["response_id"] = chunk.id
                usage = getattr(chunk, "usage", None)
                if usage is not None:
                    meta["input_tokens"] = _int_or_none(getattr(usage, "prompt_tokens", None))
                    meta["output_tokens"] = _int_or_none(getattr(usage, "completion_tokens", None))
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if getattr(delta, "content", None):
                yield delta.content, None
            for part in getattr(delta, "tool_calls", None) or []:
                call = calls.setdefault(part.index, {"id": None, "name": "", "arguments": ""})
                call["id"] = part.id or call["id"]
                if part.function:
                    call["name"] += part.function.name or ""
                    call["arguments"] += part.function.arguments or ""
    finally:
        # On Stop, a disconnect or an error, close the provider's HTTP stream too, so the
        # model stops generating instead of running on unread.
        close = getattr(response, "aclose", None)
        if close is not None:
            await close()
    yield None, [calls[i] for i in sorted(calls)]


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


async def run_agent(
    history: list[ChatMessage],
    session: Session,
    model: str,
    max_steps: int,
    completion: Completion | None = None,
    llm_kwargs: dict[str, Any] | None = None,
    sink: TraceSink | None = None,
    ref: TraceRef | None = None,
    limits: TraceLimits | None = None,
) -> AsyncIterator[AgentEvent]:
    """`llm_kwargs` carries per-call credentials (api_key / api_base) so keys are never placed
    in the process environment; see app.credentials.

    `sink` receives one `EvalTrace` per turn, however the turn ends, and `ref` says where the
    turn came from. Tracing only observes: the events, the provider calls and the tools
    that run are identical with or without it, and a failing sink is logged, never raised.

    With no sink, or `NoopSink` (the evaluator off), nothing is traced at all: no trace object,
    no step records and no sizing of tool results (spec G4)."""
    trace: EvalTrace | None = None
    if sink is not None and not isinstance(sink, NoopSink):
        ref = ref or TraceRef()
        trace = EvalTrace(
            trace_id=ref.trace_id or uuid.uuid4(),
            ref=ref,
            provider=model.split("/", 1)[0],
            model=model,
            prompt_version=prompt_version(SYSTEM_PROMPT),
            limits=limits or trace_limits(),
        )
    try:
        async for event in _turn(
            history,
            session,
            model,
            max_steps,
            completion or litellm.acompletion,  # resolved per call so tests can swap it
            llm_kwargs or {},
            trace,
        ):
            yield event
    except Exception:
        # A crash (a tool bug, an unwrapped network error) is an error, not a cancellation.
        # Cancellation arrives as GeneratorExit or CancelledError, which this doesn't catch.
        if trace is not None:
            trace.outcome = trace.outcome or "error"
        raise
    finally:
        if trace is not None and sink is not None:
            _finish(trace, sink)


def trace_limits() -> TraceLimits:
    """The configured limits (Settings: TRACE_TOOL_RESULT_BYTES, TRACE_TURN_EVIDENCE_BYTES)."""
    settings = get_settings()
    return TraceLimits(
        tool_result_bytes=settings.trace_tool_result_bytes,
        turn_evidence_bytes=settings.trace_turn_evidence_bytes,
    )


def _finish(trace: EvalTrace, sink: TraceSink) -> None:
    """Close the trace and hand it to the sink: exactly once per turn, on every exit path."""
    if trace.outcome is None:  # the generator was closed mid-turn: the client went away
        trace.outcome = "cancelled"
    trace.ended_at = utcnow()
    try:
        sink.record(trace)
    except Exception as exc:  # noqa: BLE001 - isolation boundary: no sink fault reaches chat
        # The class only: a message or traceback could carry answer or tool text.
        log.error("evaluator trace sink failed (%s); chat unaffected", type(exc).__name__)


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


async def _turn(
    history: list[ChatMessage],
    session: Session,
    model: str,
    max_steps: int,
    completion: Completion,
    llm_kwargs: dict[str, Any],
    trace: EvalTrace | None,
) -> AsyncIterator[AgentEvent]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages += [m.for_llm() for m in history]
    wrote_text = False  # across steps, so text either side of a tool call isn't run together

    for round_ in range(max_steps):
        text = ""
        tool_calls: list[dict[str, Any]] = []
        meta: dict[str, Any] | None = {} if trace is not None else None
        started = time.perf_counter()
        try:
            async for delta, calls in _stream_step(completion, model, messages, llm_kwargs, meta):
                if delta:
                    if wrote_text and not text:
                        if trace is not None:
                            trace.add_text("\n\n")
                        yield AgentEvent(type="token", data={"text": "\n\n"})
                    text += delta
                    if trace is not None:
                        trace.add_text(delta)
                    yield AgentEvent(type="token", data={"text": delta})
                if calls is not None:
                    tool_calls = calls
        except OpenAIError as exc:  # base class of every LiteLLM provider error
            if trace is not None:
                trace.add_step(
                    ModelStep(
                        step_id=trace.next_step_id(),
                        round=round_,
                        duration_ms=_ms_since(started),
                        finish="error",
                        error=type(exc).__name__,
                        **(meta or {}),
                    )
                )
                trace.outcome = "error"
            timeout_s = {**call_limits(model), **llm_kwargs}.get("timeout")
            message = friendly_error(exc, model, timeout_s, _call_secrets(llm_kwargs))
            yield AgentEvent(type="error", data={"message": message})
            return

        model_step_id = 0
        if trace is not None:
            model_step_id = trace.next_step_id()
            trace.add_step(
                ModelStep(
                    step_id=model_step_id,
                    round=round_,
                    duration_ms=_ms_since(started),
                    finish="tool_calls" if tool_calls else "answer",
                    **(meta or {}),
                )
            )
        wrote_text = wrote_text or bool(text)
        if not tool_calls and not wrote_text:
            # The model stopped without a word: say so instead of leaving a blank bubble.
            if trace is not None:
                trace.outcome = "error"
            yield AgentEvent(type="error", data={"message": EMPTY_REPLY})
            return
        if not tool_calls:
            if trace is not None:
                trace.outcome = "answered"
            yield AgentEvent(type="done", data={"model": model})
            return

        messages.append(
            {
                "role": "assistant",
                "content": text or None,
                "tool_calls": [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {"name": c["name"], "arguments": c["arguments"] or "{}"},
                    }
                    for c in tool_calls
                ],
            }
        )
        for call in tool_calls:
            yield AgentEvent(
                type="tool_call",
                data={"id": call["id"], "name": call["name"], "arguments": call["arguments"]},
            )
            started = time.perf_counter()
            result = execute(session, call["name"], call["arguments"])
            duration_ms = _ms_since(started)
            if trace is not None:
                _trace_tool(
                    trace,
                    model_step_id,
                    call,
                    result.ok,
                    result.entities,
                    result.content,
                    duration_ms,
                )
            yield AgentEvent(
                type="tool_result",
                data={
                    "id": call["id"],
                    "name": call["name"],
                    "ok": result.ok,
                    "entities": result.entities,
                },
                audit={
                    "arguments": call["arguments"],
                    "result": result.content,
                    "duration_ms": duration_ms,
                },
            )
            messages.append(
                {"role": "tool", "tool_call_id": call["id"], "content": result.for_model()}
            )

    if trace is not None:
        trace.outcome = "step_limit"
    yield AgentEvent(
        type="error",
        data={"message": f"Stopped after {max_steps} tool steps without a final answer."},
    )


def _trace_tool(
    trace: EvalTrace,
    parent_step_id: int,
    call: dict[str, Any],
    ok: bool,
    entities: list[str],
    content: Any,
    duration_ms: int,
) -> None:
    arguments = redact(call["arguments"] or "")
    arguments_cut = len(arguments) > trace.limits.argument_chars
    if arguments_cut:
        arguments = arguments[: trace.limits.argument_chars]
        trace.mark_truncated("arguments")
    result, size, cut_reason = trace.admit_result(content)
    tool = TOOLS_BY_NAME.get(call["name"])
    trace.add_step(
        ToolStep(
            step_id=trace.next_step_id(),
            parent_step_id=parent_step_id,
            tool_call_id=call["id"],
            name=call["name"],
            capability=tool.capability if tool else None,
            arguments=arguments,
            arguments_truncated=arguments_cut,
            ok=ok,
            entities=entities,
            duration_ms=duration_ms,
            result=result,
            result_bytes=size,
            result_truncated=cut_reason is not None,
            result_cut_reason=cut_reason,
        )
    )
