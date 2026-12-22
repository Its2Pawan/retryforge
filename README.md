# RetryForge

[![Python](https://img.shields.io/badge/python-%3E%3D3.9-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen.svg)](#install)
[![Typed](https://img.shields.io/badge/typing-py.typed-blue.svg)](#api)
[![Author](https://img.shields.io/badge/author-Its2Pawan-black.svg)](https://github.com/Its2Pawan)

**Smart retries for Python** — exponential backoff, full/equal jitter, max attempts *and* max elapsed time, exception + result predicates, a built-in **circuit breaker**, sync **and** async decorators, context-manager style, hooks, logging and stats. **Zero dependencies**, stdlib only, Python ≥ 3.9.

Keywords: `retry` · `backoff` · `exponential-backoff` · `jitter` · `circuit-breaker` · `resilience` · `asyncio` · `fault-tolerance`

## Install

Direct from GitHub — this works today, before the first PyPI release:

```bash
pip install git+https://github.com/Its2Pawan/retryforge
```

Pin a release tag once one exists:

```bash
pip install git+https://github.com/Its2Pawan/retryforge@v0.1.0
```

From PyPI — after the first PyPI publish (see
[docs/PUBLISHING.md](docs/PUBLISHING.md)):

```bash
pip install retryforge
```

Requires Python >= 3.9. No runtime dependencies.

## Quickstart (sync)

```python
from retryforge import retry

@retry(max_attempts=4, initial_delay=0.2, jitter="full",
       retry_on=(ConnectionError, TimeoutError))
def fetch():
    ...  # flaky network call

result = fetch()
print(fetch.stats.snapshot())
# {'attempts': 3, 'successes': 1, 'failures': 2, 'retries': 2, 'total_delay': 0.31}
```

Retry on a bad **result**, not just exceptions:

```python
@retry(max_attempts=5, retry_if_result=lambda r: r is None or r.status == 503)
def poll():
    ...
```

Fine-grained exception control:

```python
@retry(max_attempts=5,
       retry_if_exception=lambda e: getattr(e, "status", 0) >= 500)
def call_api():
    ...
```

Function-call and context-manager styles:

```python
from retryforge import call_with_retry, retrying

value = call_with_retry(fetch_raw, max_attempts=3, initial_delay=0.1)

for attempt in retrying(max_attempts=3, initial_delay=0.1):
    with attempt:
        value = fetch_raw()
```

## Quickstart (async)

```python
import asyncio
from retryforge import async_retry, async_retrying

@async_retry(max_attempts=4, initial_delay=0.2, jitter="equal")
async def fetch():
    ...  # await something flaky

async def main():
    print(await fetch())

    async for attempt in async_retrying(max_attempts=3):
        async with attempt:
            result = await fetch()

asyncio.run(main())
```

> `@retry` also auto-detects `async def` functions and behaves like `@async_retry`.

## Circuit breaker

Stop hammering a dead service: after N consecutive failures the breaker **opens** and calls fail fast with `CircuitOpenError`. After `reset_timeout` seconds it goes **half-open** and lets a trial call through — success closes it, failure re-opens it.

```python
from retryforge import CircuitBreaker, CircuitOpenError, retry

breaker = CircuitBreaker(failure_threshold=5, reset_timeout=30)

@retry(max_attempts=3, initial_delay=0.1, circuit_breaker=breaker)
def fetch():
    ...

try:
    fetch()
except CircuitOpenError as e:
    print("service down, retry after", e.retry_after, "seconds")

print(breaker.state)  # CircuitState.CLOSED / OPEN / HALF_OPEN
```

The breaker also works standalone — `breaker.call(fn, *args)`, `await breaker.async_call(fn)`, or as a decorator `@breaker` (sync and async).

## Hooks & logging

```python
import logging
from retryforge import retry

@retry(max_attempts=4,
       logger=logging.getLogger("myapp"),
       before_sleep=lambda attempt, delay, exc:
           print(f"attempt {attempt} failed: {exc}; sleeping {delay:.2f}s"))
def fetch():
    ...
```

## API

| Name | Kind | Description |
|---|---|---|
| `retry(...)` | decorator | Retry a sync function (async auto-detected). Bare `@retry` works too. |
| `async_retry(...)` | decorator | Retry an `async def` function. |
| `call_with_retry(fn, *args, **policy)` | function | One-off retried call without decorating. |
| `async_call_with_retry(fn, *args, **policy)` | coroutine | Async one-off retried call. |
| `retrying(**policy)` | context manager | `for attempt in retrying(...): with attempt: ...` |
| `async_retrying(**policy)` | async context manager | `async for attempt in ...: async with attempt: ...` |
| `CircuitBreaker(failure_threshold, reset_timeout, half_open_max_calls=1)` | class | Closed/open/half-open breaker; `.call`, `.async_call`, `@breaker`, `.state`, `.reset()`. |
| `RetryStats` | dataclass | `attempts`, `successes`, `failures`, `retries`, `total_delay`; `.snapshot()`, `.reset()`. |
| `RetryExhaustedError` | exception | Raised when exhausted with `reraise=False`, or a retryable result persists. |
| `CircuitOpenError` | exception | Raised when the breaker rejects a call; carries `retry_after`. |
| `CircuitState` | enum | `CLOSED`, `OPEN`, `HALF_OPEN`. |

### Policy options (all retry entry points)

| Option | Default | Meaning |
|---|---|---|
| `max_attempts` | `3` | Total attempts, including the first. |
| `initial_delay` | `0.1` | First backoff delay, seconds. |
| `max_delay` | `30.0` | Cap for any single delay. |
| `backoff_factor` | `2.0` | Delay multiplier per attempt. |
| `jitter` | `"full"` | `"full"` → `U(0, delay)`; `"equal"` → `delay/2 + U(0, delay/2)`; `"none"`. |
| `max_elapsed` | `None` | Overall time budget in seconds; no sleep that would exceed it. |
| `retry_on` | `(Exception,)` | Exception type(s) considered retryable. |
| `retry_if_exception` | `None` | Extra predicate `exc -> bool`. |
| `retry_if_result` | `None` | Predicate `result -> bool`; `True` means retry. |
| `before_sleep` | `None` | Callback `(attempt, delay, exception_or_None)`. |
| `logger` | `None` | `logging.Logger` warned before each sleep. |
| `circuit_breaker` | `None` | `CircuitBreaker` guarding every attempt. |
| `reraise` | `True` | Re-raise last exception when exhausted; `False` → `RetryExhaustedError`. |
| `stats` | new | Your own `RetryStats` to update in place. |
| `rng` / `clock` | — | Injectable `random.Random` / monotonic clock (deterministic tests). |

Decorated functions expose `.stats`. `CircuitOpenError` is never retried, even with the default `retry_on`.

## FAQ

**1. How is this different from tenacity / backoff?**
RetryForge bundles the circuit breaker, result predicates, elapsed-time budget, hooks and stats in one tiny stdlib-only module — no dependencies to audit or pin, and the same policy options work for sync, async, function-call and context-manager styles.

**2. Which jitter should I use?**
`"full"` (default) spreads competing clients best and is the AWS-architecture-blog recommendation. Use `"equal"` when you want a guaranteed minimum wait, and `"none"` only for deterministic tests or local calls.

**3. Does it retry `KeyboardInterrupt` / `SystemExit`?**
No. The default `retry_on=(Exception,)` excludes `BaseException` subclasses like `KeyboardInterrupt`, so Ctrl-C always works.

**4. Is it thread-safe?**
Yes — `RetryStats` counters and the `CircuitBreaker` state machine are lock-guarded, so one breaker/stats object can be shared across threads. Async use is safe within a single event loop.

## Development

```bash
python3 -m unittest discover -s tests -v   # no pytest needed (works with it too)
PYTHONPATH=src python3 examples/basic_usage.py
PYTHONPATH=src python3 examples/async_usage.py
```

## Author

Built by **Pawan Kumar** ([@Its2Pawan](https://github.com/Its2Pawan)).

- GitHub: https://github.com/Its2Pawan
- HQ: https://its2pawan.github.io/its2pawan-hq/
- Portfolio: https://its2pawan.us.ci
- Sponsor: https://github.com/sponsors/ALLAY-XD-20

## License

[MIT](LICENSE) © Pawan Kumar
