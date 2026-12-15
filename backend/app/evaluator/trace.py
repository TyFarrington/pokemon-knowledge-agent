"""What one agent turn did, as the evaluator sees it (docs/architecture/adr-003).

The model router (each LiteLLM call) and the tool dispatcher (each tool run) append steps to an
`EvalTrace`, and the finished trace goes to a `TraceSink`. They only observe: nothing here can
change which tool runs, what the model says, how it streams, or which provider answers. With the
evaluator off the sink is `NoopSink`, which keeps nothing.

One contract for every provider. Fields a provider doesn't report (token counts, response ids)
stay None rather than being estimated, so numbers are never compared across providers that
measure them differently.

Capture is transient and bounded: a trace lives in memory until its sink takes it, and every
large part (tool results, arguments, the answer, the number of steps) has a cap. Anything cut is
flagged, and a cut trace is never `complete`, so it can't be scored as a whole answer. Never
captured: API keys, raw provider payloads, provider error messages (only the error's class), or
the system prompt itself (only a fingerprint of the fixed, non-sensitive template). Nothing here
writes to disk; what is kept, and for how long, is the storage layer's decision.

Persistence boundary: the answer text and raw tool outputs are transient evidence. They are
excluded from serialisation (`model_dump`, JSON), so a trace written anywhere by accident carries
only metadata, counts, ids and evidence references. Storage must take what it keeps field by
field from an allowlist, never by dumping the trace.

Limits (`TraceLimits`) are configurable and recorded on every trace, so results captured under
different limits are never compared as if alike. Byte limits count the UTF-8 size of the value's
compact JSON, not Python's in-memory size (which is larger; tools/trace_budget_benchmark.py
measures both). Units: KB = 1,000 bytes and MB = 1,000,000; KiB = 1,024 and MiB = 1,048,576.
Worst case per turn with the defaults: 1 MB of tool evidence, a 32,000-character answer and 64
steps with arguments of up to 4,000 characters each.
"""

import hashlib
import json
import re
import threading
import uuid
from collections import deque
from datetime import datetime
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, Field, PrivateAttr

from app.models.column_types import utcnow

SCHEMA_VERSION = 2


class TraceLimits(BaseModel, frozen=True):
    """Caps on what one trace holds in memory. Hitting one records which part was cut.

    The defaults are the production values until the capture-budget benchmark is reviewed
    (spec Section G). The largest real tool outputs (measured 2026-11-13 at each tool's
    maximum arguments) are semantic_search at limit 20, 95,450 bytes, and graph_neighborhood,
    60,812 bytes."""

    name: str = "default"
    tool_result_bytes: int = 256_000  # one tool's output (256 KB, decimal)
    turn_evidence_bytes: int = 1_000_000  # all of one turn's tool outputs together (1 MB)
    argument_chars: int = 4_000
    answer_chars: int = 32_000
    steps: int = 64  # model + tool steps


DEFAULT_LIMITS = TraceLimits()
# Why a tool result wasn't kept: over the per-result cap, over what was left of the turn's
# budget, or not representable as JSON at all.
CutReason = Literal["tool_cap", "turn_budget", "unserialisable"]

# What a cut can hit. The answer, tool results and steps are what claims are scored against, so
# losing any of them makes the trace incomplete. Arguments only feed routing diagnostics.
TruncatedPart = Literal["answer", "tool_result", "steps", "arguments"]
SCORING_PARTS: frozenset[str] = frozenset({"answer", "tool_result", "steps"})


# Key-shaped strings (the same shapes .githooks/pre-commit blocks). Tool arguments are the only
# serialised field that can echo what a person typed, so they are redacted when captured: a key
# pasted into the chat and copied into a tool call by the model never reaches a trace record.
KEY_SHAPES = re.compile(
    r"sk-ant-[A-Za-z0-9_-]{20,}|sk-proj-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9]{40,}|AKIA[0-9A-Z]{16}"
    r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|hf_[A-Za-z0-9]{30,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)


def redact(text: str) -> str:
    return KEY_SHAPES.sub("[redacted]", text)


def prompt_version(prompt: str) -> str:
    """A short, stable fingerprint of the system prompt template: which instructions the answer
    followed. Only for the fixed template, never for anything a person typed."""
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]


class TraceRef(BaseModel):
    """Where a turn came from, so scores can point back to it without copying it.

    Dynamic (live chat): the conversation and the id of the user's message that started the turn
    (saved before the agent runs). The caller may choose the `trace_id` up front, so the same id
    can be stamped on the assistant message once it is saved; "the next message after
    the question" is only a fallback, since two turns in one conversation could interleave.
    Offline (benchmark): the run and the benchmark case."""

    trace_id: uuid.UUID | None = None  # becomes EvalTrace.trace_id; generated when None
    mode: Literal["dynamic", "offline"] = "dynamic"
    conversation_id: uuid.UUID | None = None
    user_message_id: int | None = None
    run_id: str | None = None
    case_id: str | None = None


class ModelStep(BaseModel):
    kind: Literal["model"] = "model"
    step_id: int  # position in the trace, model and tool steps together
    round: int  # 0-based model call within the turn
    response_id: str | None = None  # the provider's id for the response, when it sends one
    duration_ms: int
    input_tokens: int | None = None  # as the provider reports them; None when it doesn't
    output_tokens: int | None = None
    # tool_calls: the model asked for tools; answer: it finished with text; error: the provider
    # failed (class name in `error`, never its message, which may echo request details).
    finish: Literal["tool_calls", "answer", "error"]
    error: str | None = None


class ToolStep(BaseModel):
    kind: Literal["tool"] = "tool"
    step_id: int
    parent_step_id: int  # the model step that asked for this call
    tool_call_id: str | None
    name: str
    capability: str | None  # structured / semantic / graph, from the tool registry
    arguments: str  # exactly as the model sent them (may be invalid JSON), up to the cap
    arguments_truncated: bool = False  # cut: this call's routing/argument diagnostics are invalid
    ok: bool
    entities: list[str] = []  # evidence references: the graph ids the result is about
    duration_ms: int
    # The tool's output, held only in memory: the evidence for grounding. Never serialised.
    result: Any = Field(default=None, exclude=True)
    result_bytes: int | None = None  # its compact-JSON size, whether kept or not
    result_truncated: bool = False  # over a cap: `result` is None, `entities` still hold
    result_cut_reason: CutReason | None = None


Step = Annotated[ModelStep | ToolStep, Field(discriminator="kind")]


class EvalTrace(BaseModel):
    schema_version: int = SCHEMA_VERSION
    trace_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    ref: TraceRef = TraceRef()
    provider: str  # the LiteLLM prefix: anthropic, openai, lm_studio…
    model: str
    prompt_version: str
    started_at: datetime = Field(default_factory=utcnow)
    ended_at: datetime | None = None
    steps: list[Step] = []
    # Every text token the model streamed this turn, in order, up to the cap. Never serialised:
    # stored scores point at the saved chat message instead of copying it.
    answer: str = Field(default="", exclude=True)
    # answered: finished with text; error: a provider error ended it; step_limit: stopped by the
    # loop's cap; cancelled: the client went away mid-turn (e.g. the user pressed Stop).
    outcome: Literal["answered", "error", "step_limit", "cancelled"] | None = None
    truncated_parts: list[TruncatedPart] = []  # which caps were hit, each listed once
    limits: TraceLimits = DEFAULT_LIMITS  # recorded, so differently-capped results aren't mixed
    _evidence_bytes: int = PrivateAttr(default=0)

    @property
    def truncated(self) -> bool:
        return bool(self.truncated_parts)

    @property
    def complete(self) -> bool:
        """A whole answer with its evidence intact: the only kind answer metrics may score.
        Cut arguments don't count against it (they only affect routing diagnostics)."""
        return self.outcome == "answered" and not SCORING_PARTS.intersection(self.truncated_parts)

    def mark_truncated(self, part: TruncatedPart) -> None:
        if part not in self.truncated_parts:
            self.truncated_parts.append(part)

    def add_text(self, text: str) -> None:
        room = self.limits.answer_chars - len(self.answer)
        if len(text) > room:
            self.mark_truncated("answer")
        self.answer += text[: max(room, 0)]

    def add_step(self, step: ModelStep | ToolStep) -> None:
        if len(self.steps) >= self.limits.steps:
            self.mark_truncated("steps")
            return
        self.steps.append(step)

    def next_step_id(self) -> int:
        return len(self.steps)

    @property
    def evidence_bytes(self) -> int:
        """Compact-JSON bytes of the tool results this trace kept."""
        return self._evidence_bytes

    def admit_result(self, content: Any) -> tuple[Any, int | None, CutReason | None]:
        """(the result, its size, None) when it fits both the per-result cap and what's left of
        the turn's evidence budget; else (None, size, why) and the trace records a cut result."""
        try:
            size = len(json.dumps(content, default=str, separators=(",", ":")).encode("utf-8"))
        except (TypeError, ValueError):
            self.mark_truncated("tool_result")
            return None, None, "unserialisable"
        reason: CutReason | None = None
        if size > self.limits.tool_result_bytes:
            reason = "tool_cap"
        elif self._evidence_bytes + size > self.limits.turn_evidence_bytes:
            reason = "turn_budget"
        if reason:
            self.mark_truncated("tool_result")
            return None, size, reason
        self._evidence_bytes += size
        return content, size, None


class TraceSink(Protocol):
    def record(self, trace: EvalTrace) -> None:
        """Called once per turn, after it ends however it ends. Must be quick (hand the trace
        off, don't evaluate it here) and should not raise; if it does, the loop logs the
        exception's class and carries on."""
        ...


class NoopSink:
    """The evaluator is off: the trace is dropped, nothing is stored or scored."""

    def record(self, trace: EvalTrace) -> None:
        return None


class ListSink:
    """Keeps every finished trace in memory (tests)."""

    def __init__(self) -> None:
        self.traces: list[EvalTrace] = []

    def record(self, trace: EvalTrace) -> None:
        self.traces.append(trace)


class BoundedSink:
    """The trace collector: a fixed-size in-memory queue the evaluator worker drains (,
    later the dynamic worker). Never blocks; when full, the newest trace is dropped and counted,
    so a slow evaluator can't grow memory or hold up a chat."""

    def __init__(self, maxlen: int = 64) -> None:
        self._queue: deque[EvalTrace] = deque()
        self._maxlen = maxlen
        self._lock = threading.Lock()
        self.dropped = 0

    def record(self, trace: EvalTrace) -> None:
        with self._lock:
            if len(self._queue) >= self._maxlen:
                self.dropped += 1
                return
            self._queue.append(trace)

    def drain(self) -> list[EvalTrace]:
        with self._lock:
            traces = list(self._queue)
            self._queue.clear()
        return traces

    def __len__(self) -> int:
        return len(self._queue)
