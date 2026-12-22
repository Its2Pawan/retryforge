"""Sync retry + circuit breaker example. Run from the package root:

    PYTHONPATH=src python3 examples/basic_usage.py
"""

from retryforge import CircuitBreaker, CircuitOpenError, retry, retrying

attempts = {"n": 0}


@retry(max_attempts=4, initial_delay=0.05, jitter="full",
       before_sleep=lambda a, d, e: print(f"  attempt {a} failed ({e}); "
                                          f"sleeping {d:.3f}s"))
def flaky_api():
    attempts["n"] += 1
    if attempts["n"] < 3:
        raise ConnectionError("server busy")
    return {"status": "ok", "data": [1, 2, 3]}


def main():
    print("decorator:")
    print(" ", flaky_api())
    print("  stats:", flaky_api.stats.snapshot())

    print("context manager:")
    calls = {"n": 0}
    result = None
    for attempt in retrying(max_attempts=3, initial_delay=0.01, jitter="none"):
        with attempt:
            calls["n"] += 1
            if calls["n"] < 2:
                raise TimeoutError("slow")
            result = "done"
    print(" ", result, "after", calls["n"], "calls")

    print("circuit breaker:")
    breaker = CircuitBreaker(failure_threshold=2, reset_timeout=5)

    @breaker
    def always_down():
        raise ConnectionError("down")

    for i in range(3):
        try:
            always_down()
        except (ConnectionError, CircuitOpenError) as exc:
            print(f"  call {i + 1}: {type(exc).__name__}: {exc} "
                  f"(state={breaker.state.value})")


if __name__ == "__main__":
    main()
