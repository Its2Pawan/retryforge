"""RetryForge — smart retries with backoff, jitter and a circuit breaker.

Stdlib-only, Python >= 3.9. Quick start::

    from retryforge import retry

    @retry(max_attempts=4, initial_delay=0.2, jitter="full")
    def fetch():
        ...

    @async_retry(max_attempts=4)
    async def fetch_async():
        ...
"""

from ._core import (
    CircuitBreaker,
    CircuitOpenError,
    CircuitState,
    RetryExhaustedError,
    RetryStats,
    async_call_with_retry,
    async_retry,
    async_retrying,
    call_with_retry,
    retry,
    retrying,
)

__version__ = "0.1.0"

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
    "__version__",
]
