# RetryForge v0.1.0 — Release Notes

First public release of **RetryForge**: smart retries for Python with zero dependencies (stdlib only, Python >= 3.9).

## Features

- Exponential backoff with `full`, `equal`, or `none` jitter.
- Stop conditions by max attempts **and** max elapsed time (`max_elapsed`).
- Retry on exceptions (`retry_on`, `retry_if_exception`) or on bad results (`retry_if_result`, e.g. HTTP 503).
- Built-in circuit breaker: closed / open / half-open states, `CircuitOpenError` with `retry_after`, standalone `breaker.call()` / `await breaker.async_call()`, or `@breaker` decorator.
- Sync and async support: `@retry` (auto-detects `async def`), `@async_retry`, `call_with_retry` / `async_call_with_retry`, and context-manager styles `retrying()` / `async_retrying()`.
- Hooks and logging: `before_sleep` callback and optional `logging.Logger`.
- Stats: decorated functions expose `.stats` (`attempts`, `successes`, `failures`, `retries`, `total_delay`, `.snapshot()`).
- Typed package (`py.typed`), thread-safe stats/breaker state, injectable `rng`/`clock` for deterministic tests.
- `KeyboardInterrupt` / `SystemExit` are not retried by default, so Ctrl-C still works.

## Install

Registry (PyPI — use once v0.1.0 is published there):

```bash
pip install retryforge==0.1.0
```

Direct from Git (works before / without a PyPI release):

```bash
pip install "git+https://github.com/Its2Pawan/retryforge.git@v0.1.0"
# or, from a local clone:
git clone https://github.com/Its2Pawan/retryforge.git
cd retryforge
pip install .
```

## Honest limits

- This is a first `0.1.0` release; the API may still change before `1.0.0`. Pin the version if you depend on it.
- In-process only: no distributed/shared circuit-breaker state across processes or machines.
- Retries can amplify load on a struggling service if delays/jitter are tuned badly — set `max_attempts` / `max_elapsed` deliberately.
- Async safety is within a single event loop; it is not a job queue and does not persist or schedule work.

## Author

Built by **Pawan Kumar (Its2Pawan)**.

- GitHub: https://github.com/Its2Pawan
- HQ: https://its2pawan.github.io/its2pawan-hq/
- Portfolio: https://its2pawan.us.ci
- Sponsor: https://github.com/sponsors/ALLAY-XD-20

## License

MIT — see `LICENSE` in the repository.
