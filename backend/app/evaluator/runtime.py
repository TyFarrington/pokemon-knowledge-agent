"""The evaluator's rolling memory: one trace per turn, a bounded queue, a few workers,
commit-then-release. Evaluator off means none of this exists: no collector, no queue, no thread.

Lifecycle of one turn:

1. The chat route asks for a `TurnCollector` (None when the evaluator is off) and passes it to
   the agent loop as its sink. The finished `EvalTrace` lands there: one owner, never shared.
2. After the assistant message is saved, the route calls `collector.submit(message_id, text)`.
   Admission is checked without blocking: job count, the trace-buffer budget and the core
   budget. Refused jobs become `skipped` records (a reason, no counts, no score) and their
   evidence is released at once.
3. A worker evaluates, commits the compact result to user.db in one transaction, and
   only then releases the answer and evidence. A failed write is retried once, then recorded as
   `failed` if possible; either way the buffers are released.

Memory figures are application-level accounting (compact-JSON bytes × the measured 2.3-2.4×
allocation factor, rounded up to 2.5), used for admission. They are not a hard RAM cap: one
Python process can't enforce that. A hard cap needs a separate worker process under an OS limit
(ADR-003, "Evaluator resource management").

There is no disk spool: a crash or kill loses evaluations not yet committed, by design.
"""

import logging
import pickle
import sys
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.evaluator import store
from app.evaluator.engine import Evaluator
from app.evaluator.facts import Facts
from app.evaluator.store import EvaluatorSettings, JobMeta
from app.evaluator.trace import EvalTrace

log = logging.getLogger(__name__)

MEMORY_FACTOR = 2.5  # Python allocations per compact-JSON byte (measured 2.3-2.4x, PR #12)
JOB_OVERHEAD = 64 * 1024  # trace header, steps, verdict objects (accounted)
WORKER_ALLOWANCE = 8 * 1024 * 1024  # working memory per worker during one evaluation (accounted)
WRITE_ATTEMPTS = 3
MAINTENANCE_EVERY = 200  # commits between retention passes (also once at start)


def process_memory_bytes() -> int | None:
    """Current resident memory of the whole process (all of it, not just the evaluator)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                *(
                    (n, ctypes.c_size_t)
                    for n in (
                        "PeakWorkingSetSize",
                        "WorkingSetSize",
                        "QuotaPeakPagedPoolUsage",
                        "QuotaPagedPoolUsage",
                        "QuotaPeakNonPagedPoolUsage",
                        "QuotaNonPagedPoolUsage",
                        "PagefileUsage",
                        "PeakPagefileUsage",
                    )
                ),
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        current = ctypes.windll.kernel32.GetCurrentProcess
        current.restype = wintypes.HANDLE
        info = ctypes.windll.psapi.GetProcessMemoryInfo
        info.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        info.restype = wintypes.BOOL
        return (
            int(counters.WorkingSetSize)
            if info(current(), ctypes.byref(counters), counters.cb)
            else None
        )
    try:
        with open("/proc/self/statm") as f:  # Linux: resident pages
            import os

            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except OSError:
        return None


@dataclass
class Job:
    trace: EvalTrace | None
    meta: JobMeta
    text: str | None  # the answer exactly as stored: claim offsets point into this
    cost: int
    enqueued_at: float = field(default_factory=time.monotonic)


@dataclass
class _Skip:
    meta: JobMeta
    status: Literal["skipped", "interrupted"]
    reason: str


class TurnCollector:
    """The sink for one turn. Holds that turn's trace alone until it is submitted or dropped."""

    def __init__(
        self,
        service: "EvaluationService",
        mode: Literal["dynamic", "offline"] = "dynamic",
        golden_case_id: str | None = None,
        run_id: str | None = None,
    ) -> None:
        self._service = service
        self._mode = mode
        self._golden_case_id = golden_case_id
        self._run_id = run_id
        self.trace: EvalTrace | None = None

    def record(self, trace: EvalTrace) -> None:  # TraceSink
        self.trace = trace

    def submit(
        self, text: str, assistant_message_id: int | None = None, conversation_id: Any = None
    ) -> bool:
        """Hand the trace to the evaluator. Returns whether it was queued (False: skipped)."""
        trace, self.trace = self.trace, None  # ownership moves to the job, or ends here
        if trace is None:
            return False
        meta = JobMeta(
            trace_id=trace.trace_id,
            mode=self._mode,
            provider=trace.provider,
            model=trace.model,
            assistant_message_id=assistant_message_id,
            conversation_id=conversation_id or trace.ref.conversation_id,
            golden_case_id=self._golden_case_id or trace.ref.case_id,
            run_id=self._run_id or trace.ref.run_id,
            message_fingerprint=store.fingerprint(text),
            outcome=trace.outcome,
            history_epoch=self._service.history_epoch,
        )
        return self._service.submit(trace, meta, text)


class EvaluationService:
    """Owns the queue and workers. Construct with `settings.mode == "off"` and nothing runs."""

    def __init__(
        self,
        engine: Engine,
        settings: EvaluatorSettings,
        canonical: Callable[[], Facts] | None = None,
        golden_answers: Callable[[], dict[str, str]] | None = None,
    ) -> None:
        self.engine = engine
        self.settings = settings.validate()
        self._canonical_loader = canonical
        self.golden_answers = golden_answers or dict
        self._evaluator: Evaluator | None = None
        self._canonical_bytes = 0
        self._queue: deque[Job] = deque()
        self._skips: deque[_Skip] = deque(maxlen=1024)
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._write_lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._stopping = False
        self.queued_bytes = 0
        self.in_flight_bytes = 0
        self.in_flight = 0
        self.counters: Counter = Counter()
        self._commits_since_maintenance = 0
        self.history_epoch: int | None = None  # changed by history_cleared()
        if self.enabled:
            self._load_epoch()  # at construction, never on the chat path

    # --- Lifecycle --------------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self.settings.mode != "off"

    def start(self) -> None:
        if not self.enabled or self._threads:
            return
        self._stopping = False
        self.maintain()
        for i in range(self.settings.workers):
            t = threading.Thread(target=self._work, name=f"evaluator-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self, timeout: float = 5.0) -> None:
        """Finish what's running; pending jobs become `interrupted` records and are released."""
        with self._lock:
            self._stopping = True
            pending = list(self._queue)
            self._queue.clear()
            self.queued_bytes = 0
            for job in pending:
                self._skips.append(_Skip(job.meta, "interrupted", "shutdown"))
                job.trace = job.text = None
            self._wake.notify_all()
        for t in self._threads:
            t.join(timeout)
        self._threads = []
        self._drain_skips()

    def _load_epoch(self) -> None:
        with Session(self.engine) as s:
            self.history_epoch = store.history_epoch(s)

    def history_cleared(self, epoch: int) -> None:
        """The user deleted history: drop everything queued (it belongs to the deleted history)
        and stamp new turns with the new version. Running jobs are refused at commit time."""
        with self._lock:
            self.history_epoch = epoch
            for job in self._queue:
                job.trace = job.text = None
                self.counters["discarded:history_cleared"] += 1
            self._queue.clear()
            self.queued_bytes = 0
            self._skips.clear()

    def collector(self, **kwargs: Any) -> TurnCollector | None:
        return TurnCollector(self, **kwargs) if self.enabled and not self._stopping else None

    # --- Admission --------------------------------------------------------------------------

    def _cost(self, trace: EvalTrace, text: str) -> int:
        return (
            int((trace.evidence_bytes + len(text.encode("utf-8"))) * MEMORY_FACTOR) + JOB_OVERHEAD
        )

    def core_accounted(self) -> int:
        workers = max(1, self.settings.workers)
        return (
            self._canonical_bytes
            + self.queued_bytes
            + self.in_flight_bytes
            + workers * WORKER_ALLOWANCE
        )

    def submit(self, trace: EvalTrace, meta: JobMeta, text: str) -> bool:
        cost = self._cost(trace, text)
        with self._lock:
            reason = None
            if self._stopping or not self.enabled:
                reason = "evaluator_stopping"
            elif len(self._queue) >= self.settings.queue_max_jobs:
                reason = "queue_full"
            elif self.queued_bytes + self.in_flight_bytes + cost > self.settings.trace_buffer_bytes:
                reason = "trace_buffer_budget"
            elif self.core_accounted() + cost > self.settings.core_bytes:
                reason = "core_budget"
            if reason:
                self.counters[f"skipped:{reason}"] += 1
                self._skips.append(_Skip(meta, "skipped", reason))
                self._wake.notify()
                return False  # the trace is dropped here: nothing keeps it
            self._queue.append(Job(trace, meta, text, cost))
            self.queued_bytes += cost
            self.counters["queued"] += 1
            self._wake.notify()
            return True

    # --- Work -------------------------------------------------------------------------------

    def _work(self) -> None:
        while True:
            with self._lock:
                while not self._queue and not self._skips and not self._stopping:
                    self._wake.wait()
                if self._stopping and not self._queue:
                    return
                job = self._take()
            if job is not None:
                self._process(job)
            self._drain_skips()

    def _take(self) -> Job | None:
        if not self._queue:
            return None
        job = self._queue.popleft()
        self.queued_bytes -= job.cost
        self.in_flight_bytes += job.cost
        self.in_flight += 1
        return job

    def run_pending(self) -> None:
        """Process everything queued, in the caller's thread (tests; workers=0 deployments)."""
        while True:
            with self._lock:
                job = self._take()
            if job is None:
                break
            self._process(job)
        self._drain_skips()

    def evaluator(self) -> Evaluator:
        with self._lock:
            if self._evaluator is None:
                if self._canonical_loader is not None:
                    canonical = self._canonical_loader()
                else:
                    with Session(self.engine) as s:
                        canonical = Facts.from_reference(s)
                self._canonical_bytes = int(len(pickle.dumps(canonical)) * MEMORY_FACTOR)
                self._evaluator = Evaluator(canonical)
            return self._evaluator

    def _process(self, job: Job) -> None:
        try:
            if time.monotonic() - job.enqueued_at > self.settings.job_timeout_s:
                self._record(job.meta, "interrupted", "timeout")  # waited too long: evidence stale
                return
            assert job.trace is not None and job.text is not None
            result = self.evaluator().evaluate(job.trace, answer=job.text)
            status = "scored" if result.cai is not None else "na"
            if not self._record(job.meta, status, None, result):
                self._record(job.meta, "failed", "write_failed")
        except Exception as exc:  # noqa: BLE001 - a bad turn must not kill the worker
            log.error("evaluation failed (%s)", type(exc).__name__)
            self.counters["failed"] += 1
            self._record(job.meta, "failed", type(exc).__name__[:64])
        finally:
            job.trace = job.text = None  # release the answer and evidence
            with self._lock:
                self.in_flight_bytes -= job.cost
                self.in_flight -= 1

    def _record(self, meta: JobMeta, status: str, reason: str | None, result: Any = None) -> bool:
        """Commit one outcome. Commits take turns (evaluation itself stays parallel): two SQLite
        writers that both read first can't both upgrade to a write lock. Retries a database
        error with a short backoff. Returns whether it was written."""
        for attempt in range(1, WRITE_ATTEMPTS + 1):
            try:
                with self._write_lock, Session(self.engine) as s, s.begin():
                    known = self._evaluator.known_identifiers if self._evaluator else None
                    outcome = store.record(
                        s, self.settings, meta, status, reason, result, known=known
                    )
                if outcome.discarded:  # history cleared or chat deleted meanwhile: nothing written
                    self.counters[f"discarded:{outcome.discarded}"] += 1
                    return True
                self.counters[f"committed:{status}"] += 1
                self._commits_since_maintenance += 1
                if self._commits_since_maintenance >= MAINTENANCE_EVERY:
                    self.maintain()
                return True
            except SQLAlchemyError as exc:
                log.error("evaluation write failed (%s), attempt %d", type(exc).__name__, attempt)
                if attempt < WRITE_ATTEMPTS:
                    time.sleep(0.05 * 2**attempt)
        self.counters["write_failed"] += 1
        return False

    def _drain_skips(self) -> None:
        while True:
            with self._lock:
                if not self._skips:
                    return
                skip = self._skips.popleft()
            self._record(skip.meta, skip.status, skip.reason)

    def maintain(self) -> dict[str, int]:
        """Apply the retention settings (logged in eval_maintenance_log)."""
        self._commits_since_maintenance = 0
        try:
            with Session(self.engine) as s, s.begin():
                return store.apply_retention(s, self.settings)
        except SQLAlchemyError as exc:
            log.error("evaluation retention failed (%s)", type(exc).__name__)
            return {}

    # --- Reporting --------------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        with Session(self.engine) as s:
            used = store.evaluator_bytes(s)
        with self._lock:
            return {
                "mode": self.settings.mode,
                "running": bool(self._threads) or (self.enabled and self.settings.workers == 0),
                "workers": len(self._threads),
                "queued": len(self._queue),
                "in_flight": self.in_flight,
                # Admission budgets, not measurements and not RAM caps. core = canonical facts
                # + per-worker allowance + trace buffers; trace buffers = (evidence + answer bytes)
                # x 2.5 + a fixed per-job overhead, for queued and in-flight jobs.
                "accounted_bytes": {
                    "trace_buffers": self.queued_bytes + self.in_flight_bytes,
                    "trace_buffer_budget": self.settings.trace_buffer_bytes,
                    "canonical_facts": self._canonical_bytes,
                    "worker_allowance": max(1, self.settings.workers) * WORKER_ALLOWANCE,
                    "core": self.core_accounted() if self.enabled else 0,
                    "core_budget": self.settings.core_bytes,
                    "note": "application-level accounting for admission, not a hard RAM cap",
                },
                "process_memory_bytes": process_memory_bytes(),
                "storage": {
                    "evaluator_bytes": used,
                    "quota_bytes": self.settings.quota_bytes,
                    "note": "logical evaluator-owned bytes, not the user.db file size",
                },
                "counters": dict(self.counters),
                "limits": {k: v for k, v in self.settings.__dict__.items()},
            }


# --- The app's single service ------------------------------------------------------------------

_service: EvaluationService | None = None


def service() -> EvaluationService | None:
    return _service


def install(new: EvaluationService | None) -> EvaluationService | None:
    """Replace the running service (stopping the old one). Returns the previous service."""
    global _service
    old, _service = _service, new
    if old is not None:
        old.stop()
    if new is not None:
        new.start()
    return old
