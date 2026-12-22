"""Core implementation of RetryForge (stdlib only)."""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
import random
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import (
    Any,
    AsyncIterator,
    Awaitable,
    Callable,
    Iterator,
    Optional,
    Sequence,
    Tuple,
    Type,
    TypeVar,
    Union,
)

__all__ = [
    "CircuitBreaker",
    "CircuitOpenError",
    "CircuitState",
    "RetryExhaustedError",
    "RetryStats",
    "async_call_with_retry",
    "async_retry",
    "async_retrying",
    "call_with_retry",
    "retry",
    "retrying",
]

T = TypeVar("T")
F = TypeVar("F", bound=Callable[..., Any])

ExceptionTypes = Union[Type[BaseException], Tuple[Type[BaseException], ...]]
BeforeSleep = Callable[[int, float, Optional[BaseException]], None]

_JITTERS = ("full", "equal", "none")


class RetryExhaustedError(Exception):
    """Raised when retries are exhausted (and ``reraise=False``, or the
    failure was result-based so there is no exception to re-raise)."""

    def __init__(self, message: str, attempts: int,
                 last_exception: Optional[BaseException] = None,
                 last_result: Any = None) -> None:
        super().__init__(message)
        self.attempts = attempts
        self.last_exception = last_exception
        self.last_result = last_result


class CircuitOpenError(Exception):
    """Raised when a call is rejected because the circuit is open."""

    def __init__(self, message: str = "circuit breaker is open",
                 retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class CircuitState(str, Enum):
    """Circuit breaker states."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class RetryStats:
    """Mutable counters updated in place during retries.

    Pass your own instance via ``stats=`` to inspect it afterwards, or read
    ``wrapper.stats`` on a decorated function.
    """

    attempts: int = 0
    successes: int = 0
    failures: int = 0
    retries: int = 0
    total_delay: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False,
                                   compare=False)

    def reset(self) -> None:
        """Zero all counters."""
        with self._lock:
            self.attempts = self.successes = self.failures = self.retries = 0
            self.total_delay = 0.0

    def snapshot(self) -> dict:
        """Return a plain-dict copy of the counters."""
        with self._lock:
            return {
                "attempts": self.attempts,
                "successes": self.successes,
                "failures": self.failures,
                "retries": self.retries,
                "total_delay": self.total_delay,
            }


@dataclass
class _Policy:
    max_attempts: int = 3
    initial_delay: float = 0.1
    max_delay: float = 30.0
    backoff_factor: float = 2.0
    jitter: str = "full"
    max_elapsed: Optional[float] = None
    retry_on: ExceptionTypes = (Exception,)
    retry_if_exception: Optional[Callable[[BaseException], bool]] = None
    retry_if_result: Optional[Callable[[Any], bool]] = None
    before_sleep: Optional[BeforeSleep] = None
    logger: Optional[logging.Logger] = None
    circuit_breaker: Optional["CircuitBreaker"] = None
    reraise: bool = True
    stats: Optional[RetryStats] = None
    rng: Optional[random.Random] = None
    clock: Callable[[], float] = time.monotonic

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.initial_delay < 0 or self.max_delay < 0:
            raise ValueError("delays must be >= 0")
        if self.backoff_factor < 1:
            raise ValueError("backoff_factor must be >= 1")
        if self.jitter not in _JITTERS:
            raise ValueError("jitter must be one of %r" % (_JITTERS,))
        if self.max_elapsed is not None and self.max_elapsed <= 0:
            raise ValueError("max_elapsed must be > 0")
        if isinstance(self.retry_on, type):
            self.retry_on = (self.retry_on,)
        if self.stats is None:
            self.stats = RetryStats()
        if self.rng is None:
            self.rng = random.Random()

    def delay_for(self, attempt: int) -> float:
        """Backoff delay after failed 1-based ``attempt``, with jitter."""
        raw = min(self.max_delay,
                  self.initial_delay * self.backoff_factor ** (attempt - 1))
        if self.jitter == "none" or raw == 0:
            return raw
        assert self.rng is not None
        if self.jitter == "full":
            return self.rng.uniform(0.0, raw)
        return raw / 2.0 + self.rng.uniform(0.0, raw / 2.0)  # equal

    def exception_retryable(self, exc: BaseException) -> bool:
        if isinstance(exc, CircuitOpenError):
            return False
        if not isinstance(exc, self.retry_on):
            return False
        if self.retry_if_exception is not None:
            return bool(self.retry_if_exception(exc))
        return True

    def result_retryable(self, result: Any) -> bool:
        return bool(self.retry_if_result(result)) if self.retry_if_result else False

    def notify_sleep(self, attempt: int, delay: float,
                     exc: Optional[BaseException]) -> None:
        if self.logger is not None:
            self.logger.warning(
                "retryforge: attempt %d failed (%s); sleeping %.3fs",
                attempt, repr(exc) if exc else "retryable result", delay)
        if self.before_sleep is not None:
            self.before_sleep(attempt, delay, exc)

    def record_attempt(self) -> None:
        assert self.stats is not None
        with self.stats._lock:
            self.stats.attempts += 1

    def record_success(self) -> None:
        assert self.stats is not None
        with self.stats._lock:
            self.stats.successes += 1

    def record_failure(self, delay: Optional[float]) -> None:
        assert self.stats is not None
        with self.stats._lock:
            self.stats.failures += 1
            if delay is not None:
                self.stats.retries += 1
                self.stats.total_delay += delay


def _policy_from(kwargs: dict) -> _Policy:
    return _Policy(**kwargs)


# --------------------------------------------------------------------------
# Circuit breaker
# --------------------------------------------------------------------------

class CircuitBreaker:
    """Thread-safe circuit breaker: closed -> open -> half-open -> closed.

    Args:
        failure_threshold: Consecutive failures that trip the breaker open.
        reset_timeout: Seconds the breaker stays open before allowing a
            half-open trial call.
        half_open_max_calls: Trial calls allowed while half-open. A success
            closes the breaker; a failure re-opens it immediately.
        name: Optional label used in error messages.
        clock: Monotonic clock (injectable for tests).

    Use as ``breaker.call(fn, *args)``, ``await breaker.async_call(fn)``,
    or as a decorator ``@breaker``.
    """

    def __init__(self, failure_threshold: int = 5,
                 reset_timeout: float = 30.0,
                 half_open_max_calls: int = 1,
                 name: Optional[str] = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if reset_timeout < 0:
            raise ValueError("reset_timeout must be >= 0")
        if half_open_max_calls < 1:
            raise ValueError("half_open_max_calls must be >= 1")
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self.half_open_max_calls = half_open_max_calls
        self.name = name
        self._clock = clock
        self._lock = threading.Lock()
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._opened_at: Optional[float] = None
        self._half_open_in_flight = 0
        self.total_calls = 0
        self.successes = 0
        self.failures = 0
        self.rejected = 0

    @property
    def state(self) -> CircuitState:
        """Current state (an open breaker past its timeout reports half-open)."""
        with self._lock:
            return self._effective_state_locked()

    def _effective_state_locked(self) -> CircuitState:
        if (self._state is CircuitState.OPEN and self._opened_at is not None
                and self._clock() - self._opened_at >= self.reset_timeout):
            self._state = CircuitState.HALF_OPEN
            self._half_open_in_flight = 0
        return self._state

    def _before_call(self) -> None:
        with self._lock:
            state = self._effective_state_locked()
            if state is CircuitState.OPEN:
                self.rejected += 1
                retry_after = None
                if self._opened_at is not None:
                    retry_after = max(
                        0.0, self.reset_timeout - (self._clock() - self._opened_at))
                label = " %r" % self.name if self.name else ""
                raise CircuitOpenError(
                    "circuit breaker%s is open" % label, retry_after=retry_after)
            if state is CircuitState.HALF_OPEN:
                if self._half_open_in_flight >= self.half_open_max_calls:
                    self.rejected += 1
                    raise CircuitOpenError(
                        "circuit breaker half-open trial already in flight")
                self._half_open_in_flight += 1
            self.total_calls += 1

    def _on_success(self) -> None:
        with self._lock:
            self.successes += 1
            self._consecutive_failures = 0
            self._half_open_in_flight = 0
            self._state = CircuitState.CLOSED
            self._opened_at = None

    def _on_failure(self) -> None:
        with self._lock:
            self.failures += 1
            self._half_open_in_flight = 0
            if self._state is CircuitState.HALF_OPEN:
                self._trip_locked()
                return
            self._consecutive_failures += 1
            if self._consecutive_failures >= self.failure_threshold:
                self._trip_locked()

    def _trip_locked(self) -> None:
        self._state = CircuitState.OPEN
        self._opened_at = self._clock()

    def reset(self) -> None:
        """Close the breaker and clear counters."""
        with self._lock:
            self._state = CircuitState.CLOSED
            self._consecutive_failures = 0
            self._opened_at = None
            self._half_open_in_flight = 0
            self.total_calls = self.successes = self.failures = self.rejected = 0

    def call(self, func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Call ``func`` through the breaker (sync)."""
        self._before_call()
        try:
            result = func(*args, **kwargs)
        except BaseException:
            self._on_failure()
            raise
        self._on_success()
        return result

    async def async_call(self, func: Callable[..., Awaitable[T]],
                         *args: Any, **kwargs: Any) -> T:
        """Call async ``func`` through the breaker."""
        self._before_call()
        try:
            result = await func(*args, **kwargs)
        except BaseException:
            self._on_failure()
            raise
        self._on_success()
        return result

    def __call__(self, func: F) -> F:
        """Use the breaker as a decorator (sync or async functions)."""
        if inspect.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                return await self.async_call(func, *args, **kwargs)
            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            return self.call(func, *args, **kwargs)
        return wrapper  # type: ignore[return-value]


# --------------------------------------------------------------------------
# Sync retry
# --------------------------------------------------------------------------

def call_with_retry(func: Callable[..., T], *args: Any,
                    sleep: Callable[[float], None] = time.sleep,
                    **policy_kwargs: Any) -> T:
    """Call ``func(*args)`` retrying per policy keyword arguments.

    Keyword arguments are the policy options documented on :func:`retry`;
    pass function keyword arguments via ``functools.partial`` if needed.
    """
    policy = _policy_from(policy_kwargs)
    return _run_sync(policy, func, args, {}, sleep)


def _run_sync(policy: _Policy, func: Callable[..., T], args: tuple,
              kwargs: dict, sleep: Callable[[float], None]) -> T:
    start = policy.clock()
    attempt = 0
    while True:
        attempt += 1
        policy.record_attempt()
        try:
            if policy.circuit_breaker is not None:
                result = policy.circuit_breaker.call(func, *args, **kwargs)
            else:
                result = func(*args, **kwargs)
        except BaseException as exc:
            if not policy.exception_retryable(exc):
                policy.record_failure(None)
                raise
            delay = _next_delay(policy, attempt, start)
            if delay is None:
                policy.record_failure(None)
                if policy.reraise:
                    raise
                raise RetryExhaustedError(
                    "retries exhausted after %d attempt(s)" % attempt,
                    attempts=attempt, last_exception=exc) from exc
            policy.record_failure(delay)
            policy.notify_sleep(attempt, delay, exc)
            sleep(delay)
            continue
        if policy.result_retryable(result):
            delay = _next_delay(policy, attempt, start)
            if delay is None:
                policy.record_failure(None)
                raise RetryExhaustedError(
                    "retryable result persisted after %d attempt(s)" % attempt,
                    attempts=attempt, last_result=result)
            policy.record_failure(delay)
            policy.notify_sleep(attempt, delay, None)
            sleep(delay)
            continue
        policy.record_success()
        return result


def _next_delay(policy: _Policy, attempt: int, start: float) -> Optional[float]:
    """Delay before the next attempt, or None when no retry is allowed."""
    if attempt >= policy.max_attempts:
        return None
    delay = policy.delay_for(attempt)
    if policy.max_elapsed is not None:
        elapsed = policy.clock() - start
        if elapsed + delay > policy.max_elapsed:
            return None
    return delay


def retry(_func: Optional[F] = None, *,
          sleep: Callable[[float], None] = time.sleep,
          **policy_kwargs: Any) -> Any:
    """Decorator: retry a sync function (async functions are auto-detected
    and delegated to :func:`async_retry`).

    Policy options:
        max_attempts: Total attempts including the first (default 3).
        initial_delay: First backoff delay in seconds (default 0.1).
        max_delay: Cap for any single delay (default 30.0).
        backoff_factor: Multiplier per attempt (default 2.0).
        jitter: ``"full"`` (default), ``"equal"`` or ``"none"``.
        max_elapsed: Optional overall time budget in seconds.
        retry_on: Exception type(s) considered retryable.
        retry_if_exception: Extra predicate ``exc -> bool``.
        retry_if_result: Predicate ``result -> bool``; True means retry.
        before_sleep: Callback ``(attempt, delay, exception_or_None)``.
        logger: Optional ``logging.Logger`` warned before each sleep.
        circuit_breaker: Optional :class:`CircuitBreaker` guarding attempts.
        reraise: Re-raise the last exception when exhausted (default True);
            False raises :class:`RetryExhaustedError` instead.
        stats: Optional :class:`RetryStats` to update in place.
        rng / clock: Injectable randomness / monotonic clock (for tests).

    The wrapper exposes ``.stats`` (:class:`RetryStats`).
    """
    def decorator(func: F) -> F:
        if inspect.iscoroutinefunction(func):
            return async_retry(**policy_kwargs)(func)  # type: ignore[return-value]
        policy = _policy_from(policy_kwargs)

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            return _run_sync(policy, func, args, kwargs, sleep)

        wrapper.stats = policy.stats  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]

    if _func is not None:
        return decorator(_func)
    return decorator


# --------------------------------------------------------------------------
# Async retry
# --------------------------------------------------------------------------

async def async_call_with_retry(
        func: Callable[..., Awaitable[T]], *args: Any,
        async_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        **policy_kwargs: Any) -> T:
    """Async counterpart of :func:`call_with_retry`."""
    policy = _policy_from(policy_kwargs)
    return await _run_async(policy, func, args, {}, async_sleep)


async def _run_async(policy: _Policy, func: Callable[..., Awaitable[T]],
                     args: tuple, kwargs: dict,
                     async_sleep: Callable[[float], Awaitable[None]]) -> T:
    start = policy.clock()
    attempt = 0
    while True:
        attempt += 1
        policy.record_attempt()
        try:
            if policy.circuit_breaker is not None:
                result = await policy.circuit_breaker.async_call(
                    func, *args, **kwargs)
            else:
                result = await func(*args, **kwargs)
        except BaseException as exc:
            if not policy.exception_retryable(exc):
                policy.record_failure(None)
                raise
            delay = _next_delay(policy, attempt, start)
            if delay is None:
                policy.record_failure(None)
                if policy.reraise:
                    raise
                raise RetryExhaustedError(
                    "retries exhausted after %d attempt(s)" % attempt,
                    attempts=attempt, last_exception=exc) from exc
            policy.record_failure(delay)
            policy.notify_sleep(attempt, delay, exc)
            await async_sleep(delay)
            continue
        if policy.result_retryable(result):
            delay = _next_delay(policy, attempt, start)
            if delay is None:
                policy.record_failure(None)
                raise RetryExhaustedError(
                    "retryable result persisted after %d attempt(s)" % attempt,
                    attempts=attempt, last_result=result)
            policy.record_failure(delay)
            policy.notify_sleep(attempt, delay, None)
            await async_sleep(delay)
            continue
        policy.record_success()
        return result


def async_retry(_func: Optional[F] = None, *,
                async_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                **policy_kwargs: Any) -> Any:
    """Decorator: retry an async function. Same policy options as
    :func:`retry`. The wrapper exposes ``.stats``."""
    def decorator(func: F) -> F:
        policy = _policy_from(policy_kwargs)

        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            return await _run_async(policy, func, args, kwargs, async_sleep)

        wrapper.stats = policy.stats  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]

    if _func is not None:
        return decorator(_func)
    return decorator


# --------------------------------------------------------------------------
# Context-manager (iterator) API
# --------------------------------------------------------------------------

class _Attempt:
    """One attempt yielded by :func:`retrying`."""

    def __init__(self, owner: "retrying", number: int) -> None:
        self._owner = owner
        self.number = number

    def __enter__(self) -> "_Attempt":
        return self

    def __exit__(self, exc_type: Any, exc: Optional[BaseException],
                 tb: Any) -> bool:
        return self._owner._finish_attempt(self.number, exc)


class retrying:
    """Context-manager style retries::

        for attempt in retrying(max_attempts=3, initial_delay=0.1):
            with attempt:
                result = risky_call()

    A retryable exception is suppressed (after sleeping) and the loop moves
    to the next attempt; success ends the loop; exhaustion re-raises.
    """

    def __init__(self, *, sleep: Callable[[float], None] = time.sleep,
                 **policy_kwargs: Any) -> None:
        self._policy = _policy_from(policy_kwargs)
        self._sleep = sleep
        self._attempt = 0
        self._done = False
        self._start = self._policy.clock()
        self.stats = self._policy.stats

    def __iter__(self) -> Iterator[_Attempt]:
        return self

    def __next__(self) -> _Attempt:
        if self._done or self._attempt >= self._policy.max_attempts:
            raise StopIteration
        self._attempt += 1
        self._policy.record_attempt()
        return _Attempt(self, self._attempt)

    def _finish_attempt(self, number: int,
                        exc: Optional[BaseException]) -> bool:
        if exc is None:
            self._done = True
            self._policy.record_success()
            return False
        if not self._policy.exception_retryable(exc):
            self._done = True
            self._policy.record_failure(None)
            return False
        delay = _next_delay(self._policy, number, self._start)
        if delay is None:
            self._done = True
            self._policy.record_failure(None)
            return False
        self._policy.record_failure(delay)
        self._policy.notify_sleep(number, delay, exc)
        self._sleep(delay)
        return True  # suppress; loop continues with the next attempt


class _AsyncAttempt:
    def __init__(self, owner: "async_retrying", number: int) -> None:
        self._owner = owner
        self.number = number

    async def __aenter__(self) -> "_AsyncAttempt":
        return self

    async def __aexit__(self, exc_type: Any, exc: Optional[BaseException],
                        tb: Any) -> bool:
        return await self._owner._finish_attempt(self.number, exc)


class async_retrying:
    """Async counterpart of :class:`retrying`::

        async for attempt in async_retrying(max_attempts=3):
            async with attempt:
                result = await risky_call()
    """

    def __init__(self, *,
                 async_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 **policy_kwargs: Any) -> None:
        self._policy = _policy_from(policy_kwargs)
        self._async_sleep = async_sleep
        self._attempt = 0
        self._done = False
        self._start = self._policy.clock()
        self.stats = self._policy.stats

    def __aiter__(self) -> AsyncIterator[_AsyncAttempt]:
        return self

    async def __anext__(self) -> _AsyncAttempt:
        if self._done or self._attempt >= self._policy.max_attempts:
            raise StopAsyncIteration
        self._attempt += 1
        self._policy.record_attempt()
        return _AsyncAttempt(self, self._attempt)

    async def _finish_attempt(self, number: int,
                              exc: Optional[BaseException]) -> bool:
        if exc is None:
            self._done = True
            self._policy.record_success()
            return False
        if not self._policy.exception_retryable(exc):
            self._done = True
            self._policy.record_failure(None)
            return False
        delay = _next_delay(self._policy, number, self._start)
        if delay is None:
            self._done = True
            self._policy.record_failure(None)
            return False
        self._policy.record_failure(delay)
        self._policy.notify_sleep(number, delay, exc)
        await self._async_sleep(delay)
        return True
