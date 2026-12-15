"""Operational limits on model calls (PR A): they bound what one request or one run can do.

They aren't spending controls: no budgets, prices or ledgers (owner decision 2026-11-25). Every
provider goes through the same limits; the only difference is that LM Studio gets a longer timeout
and one call at a time per server, because a local GPU serves one request well at a time.

- per call (merged into each LiteLLM call in agent/loop.py): timeout, output-token cap, and
  LiteLLM's own retries off so `with_retries` is the only retry policy;
- per process (the routes that start model work): a rate limit and a concurrency cap.
All values come from Settings (env or the desktop config); nothing is stored.
"""

import asyncio
import random
import time
from collections import Counter
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from typing import Any

import litellm

from app.config import get_settings

LM_STUDIO = "lm_studio"

TOO_MANY = "Too many requests: wait a moment and try again."
BUSY = "Another answer is still running. Wait for it to finish, or stop it first."
RETRY_AFTER_CAP_S = 30.0  # a provider asking for a longer wait fails now instead of hanging


def timeout_message(seconds: float) -> str:
    return f"The model didn't respond within {seconds:g} s. Try again, or pick another model."


def _is_local(model: str) -> bool:
    return model.split("/", 1)[0] == LM_STUDIO


def call_limits(model: str) -> dict[str, Any]:
    """LiteLLM arguments that bound one call. The caller's own kwargs win over these."""
    settings = get_settings()
    return {
        "timeout": settings.llm_timeout_local_s
        if _is_local(model)
        else settings.llm_timeout_cloud_s,
        "max_tokens": settings.llm_max_tokens,
        "max_retries": 0,  # the SDK's hidden retries off: `with_retries` is the one policy
    }


def _retryable(exc: BaseException) -> bool:
    """Connection errors, 429 and 5xx. Never a timeout: retrying it would multiply the wait."""
    if isinstance(exc, litellm.exceptions.Timeout):
        return False
    if isinstance(exc, litellm.exceptions.APIConnectionError | litellm.exceptions.RateLimitError):
        return True
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and status >= 500


def _retry_after(exc: BaseException) -> float | None:
    """The provider's Retry-After in seconds, if it sent one as a number."""
    headers = getattr(exc, "litellm_response_headers", None) or getattr(
        getattr(exc, "response", None), "headers", None
    )
    value = headers.get("retry-after") if headers is not None else None
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


async def with_retries[T](
    start: Callable[[], Awaitable[T]],
    retries: int,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> T:
    """Run `start` (the call that opens a stream), retrying a retryable error up to `retries`
    times with exponential backoff and jitter, or the provider's Retry-After. Only the opening
    call is retried: once tokens stream, a retry would duplicate the answer."""
    for attempt in range(retries + 1):
        try:
            return await start()
        except Exception as exc:
            if attempt == retries or not _retryable(exc):
                raise
            wait = _retry_after(exc)
            if wait is None:
                wait = 2**attempt + random.uniform(0, 0.5)
            elif wait > RETRY_AFTER_CAP_S:
                raise
            await sleep(wait)
    raise AssertionError("unreachable")


class RateLimiter:
    """A token bucket per process: `per_minute` model-starting requests, refilled continuously.
    It catches a stuck client or a loop; it isn't tied to money."""

    def __init__(self) -> None:
        self._tokens: float | None = None
        self._stamp = 0.0

    def allow(self, per_minute: int, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        if self._tokens is None:
            self._tokens = float(per_minute)
        else:
            refill = (now - self._stamp) * per_minute / 60
            self._tokens = min(float(per_minute), self._tokens + refill)
        self._stamp = now
        if self._tokens < 1:
            return False
        self._tokens -= 1
        return True

    def reset(self) -> None:
        self._tokens = None


class Slots:
    """Concurrent model runs: `llm_concurrency_cloud` across cloud providers, and
    `llm_concurrency_local` per LM Studio server. Single event loop, so check-and-take is atomic."""

    def __init__(self) -> None:
        self._used: Counter[str] = Counter()

    @staticmethod
    def key(model: str) -> tuple[str, int]:
        settings = get_settings()
        if _is_local(model):
            server = model.split("/")[1] if model.count("/") >= 2 else ""
            return f"{LM_STUDIO}:{server}", settings.llm_concurrency_local
        return "cloud", settings.llm_concurrency_cloud

    def available(self, model: str) -> bool:
        key, limit = self.key(model)
        return self._used[key] < limit

    def try_take(self, model: str) -> str | None:
        """The slot's key if one was free (pass it to `give_back`), else None."""
        key, limit = self.key(model)
        if self._used[key] >= limit:
            return None
        self._used[key] += 1
        return key

    def give_back(self, key: str) -> None:
        self._used[key] = max(0, self._used[key] - 1)

    def reset(self) -> None:
        self._used.clear()


rate_limiter = RateLimiter()
slots = Slots()


def admit(model: str) -> str | None:
    """The route-level check before any model work: the reason to refuse (rate limit or no free
    slot), or None. A refusal here holds nothing; the slot itself is taken by `guarded`."""
    if not slots.available(model):
        return BUSY
    if not rate_limiter.allow(get_settings().llm_requests_per_minute):
        return TOO_MANY
    return None


async def guarded(
    model: str, stream: AsyncGenerator[str], busy: Callable[[], str]
) -> AsyncIterator[str]:
    """Run `stream` holding a concurrency slot. The slot is taken here, inside the response
    body, so it can't leak if the client leaves before streaming starts; it's given back after
    `stream` has been closed (which saves a partial answer and closes the provider stream).
    `busy` renders the event sent if another request took the last slot in the meantime."""
    key = slots.try_take(model)
    if key is None:
        yield busy()
        return
    try:
        async for chunk in stream:
            yield chunk
    finally:
        try:
            await stream.aclose()
        finally:
            slots.give_back(key)
