"""Tests for retryforge. unittest style; also runnable under pytest.

Run:  python3 -m unittest discover -s tests -v
"""

import asyncio
import logging
import os
import random
import sys
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), "..", "src"))

from retryforge import (  # noqa: E402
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

NO_SLEEP = lambda delay: None  # noqa: E731


def flaky(fail_times, exc=ValueError("boom"), result="ok"):
    state = {"calls": 0}

    def fn():
        state["calls"] += 1
        if state["calls"] <= fail_times:
            raise exc
        return result

    return fn, state


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class TestSyncRetry(unittest.TestCase):
    def test_succeeds_first_try(self):
        fn, state = flaky(0)
        wrapped = retry(sleep=NO_SLEEP)(fn)
        self.assertEqual(wrapped(), "ok")
        self.assertEqual(state["calls"], 1)

    def test_retries_then_succeeds(self):
        fn, state = flaky(2)
        wrapped = retry(max_attempts=3, sleep=NO_SLEEP)(fn)
        self.assertEqual(wrapped(), "ok")
        self.assertEqual(state["calls"], 3)

    def test_exhausted_reraises_last(self):
        fn, _ = flaky(99)
        wrapped = retry(max_attempts=3, sleep=NO_SLEEP)(fn)
        with self.assertRaises(ValueError):
            wrapped()

    def test_exhausted_no_reraise(self):
        fn, _ = flaky(99)
        wrapped = retry(max_attempts=2, reraise=False, sleep=NO_SLEEP)(fn)
        with self.assertRaises(RetryExhaustedError) as ctx:
            wrapped()
        self.assertEqual(ctx.exception.attempts, 2)
        self.assertIsInstance(ctx.exception.last_exception, ValueError)

    def test_bare_decorator(self):
        @retry
        def ok():
            return 42

        self.assertEqual(ok(), 42)

    def test_retry_on_filter(self):
        fn, state = flaky(99, exc=KeyError("no"))
        wrapped = retry(max_attempts=5, retry_on=ValueError,
                        sleep=NO_SLEEP)(fn)
        with self.assertRaises(KeyError):
            wrapped()
        self.assertEqual(state["calls"], 1)

    def test_retry_on_single_type(self):
        fn, state = flaky(1)
        wrapped = retry(max_attempts=3, retry_on=ValueError,
                        sleep=NO_SLEEP)(fn)
        self.assertEqual(wrapped(), "ok")
        self.assertEqual(state["calls"], 2)

    def test_retry_if_exception_predicate(self):
        fn, state = flaky(99, exc=ValueError("fatal"))
        wrapped = retry(
            max_attempts=5, sleep=NO_SLEEP,
            retry_if_exception=lambda e: "fatal" not in str(e))(fn)
        with self.assertRaises(ValueError):
            wrapped()
        self.assertEqual(state["calls"], 1)

    def test_retry_if_result(self):
        values = iter([None, None, "done"])
        wrapped = retry(max_attempts=5, sleep=NO_SLEEP,
                        retry_if_result=lambda r: r is None)(lambda: next(values))
        self.assertEqual(wrapped(), "done")

    def test_retry_if_result_exhausted(self):
        wrapped = retry(max_attempts=2, sleep=NO_SLEEP,
                        retry_if_result=lambda r: r is None)(lambda: None)
        with self.assertRaises(RetryExhaustedError) as ctx:
            wrapped()
        self.assertIsNone(ctx.exception.last_result)

    def test_exponential_backoff_no_jitter(self):
        delays = []
        fn, _ = flaky(99)
        wrapped = retry(max_attempts=4, initial_delay=0.1, backoff_factor=2.0,
                        jitter="none", sleep=delays.append)(fn)
        with self.assertRaises(ValueError):
            wrapped()
        self.assertEqual(delays, [0.1, 0.2, 0.4])

    def test_max_delay_cap(self):
        delays = []
        fn, _ = flaky(99)
        wrapped = retry(max_attempts=4, initial_delay=1.0, max_delay=1.5,
                        backoff_factor=10.0, jitter="none",
                        sleep=delays.append)(fn)
        with self.assertRaises(ValueError):
            wrapped()
        self.assertEqual(delays, [1.0, 1.5, 1.5])

    def test_full_jitter_bounds(self):
        delays = []
        fn, _ = flaky(99)
        wrapped = retry(max_attempts=5, initial_delay=1.0, jitter="full",
                        rng=random.Random(7), sleep=delays.append)(fn)
        with self.assertRaises(ValueError):
            wrapped()
        for i, d in enumerate(delays):
            self.assertGreaterEqual(d, 0.0)
            self.assertLessEqual(d, 2.0 ** i)

    def test_equal_jitter_bounds(self):
        delays = []
        fn, _ = flaky(99)
        wrapped = retry(max_attempts=4, initial_delay=1.0, jitter="equal",
                        rng=random.Random(7), sleep=delays.append)(fn)
        with self.assertRaises(ValueError):
            wrapped()
        for i, d in enumerate(delays):
            raw = 2.0 ** i
            self.assertGreaterEqual(d, raw / 2.0)
            self.assertLessEqual(d, raw)

    def test_max_elapsed_stops_retries(self):
        clock = FakeClock()
        delays = []

        def sleep(d):
            delays.append(d)
            clock.advance(d)

        fn, state = flaky(99)
        wrapped = retry(max_attempts=100, initial_delay=0.4, jitter="none",
                        backoff_factor=1.0, max_elapsed=1.0,
                        clock=clock, sleep=sleep)(fn)
        with self.assertRaises(ValueError):
            wrapped()
        # attempts at t=0, .4, .8; next delay would end at 1.2 > 1.0
        self.assertEqual(state["calls"], 3)
        self.assertEqual(len(delays), 2)

    def test_before_sleep_callback(self):
        seen = []
        fn, _ = flaky(2)
        wrapped = retry(max_attempts=3, initial_delay=0.05, jitter="none",
                        sleep=NO_SLEEP,
                        before_sleep=lambda a, d, e: seen.append((a, d, e)))(fn)
        self.assertEqual(wrapped(), "ok")
        self.assertEqual([s[0] for s in seen], [1, 2])
        self.assertEqual([s[1] for s in seen], [0.05, 0.1])
        self.assertTrue(all(isinstance(s[2], ValueError) for s in seen))

    def test_logger_hook(self):
        logger = logging.getLogger("retryforge-test")
        fn, _ = flaky(1)
        wrapped = retry(max_attempts=2, sleep=NO_SLEEP, logger=logger)(fn)
        with self.assertLogs("retryforge-test", level="WARNING"):
            self.assertEqual(wrapped(), "ok")

    def test_stats_on_wrapper(self):
        fn, _ = flaky(2)
        wrapped = retry(max_attempts=3, initial_delay=0.1, jitter="none",
                        sleep=NO_SLEEP)(fn)
        wrapped()
        snap = wrapped.stats.snapshot()
        self.assertEqual(snap["attempts"], 3)
        self.assertEqual(snap["successes"], 1)
        self.assertEqual(snap["failures"], 2)
        self.assertEqual(snap["retries"], 2)
        self.assertAlmostEqual(snap["total_delay"], 0.3)

    def test_stats_injected_and_reset(self):
        stats = RetryStats()
        fn, _ = flaky(1)
        call_with_retry(fn, max_attempts=2, sleep=NO_SLEEP, stats=stats)
        self.assertEqual(stats.attempts, 2)
        stats.reset()
        self.assertEqual(stats.snapshot()["attempts"], 0)

    def test_call_with_retry_args(self):
        self.assertEqual(
            call_with_retry(lambda a, b: a + b, 2, 3, sleep=NO_SLEEP), 5)

    def test_invalid_policy(self):
        with self.assertRaises(ValueError):
            retry(max_attempts=0)(lambda: None)
        with self.assertRaises(ValueError):
            retry(jitter="wild")(lambda: None)
        with self.assertRaises(ValueError):
            retry(backoff_factor=0.5)(lambda: None)

    def test_wraps_preserves_name(self):
        @retry(sleep=NO_SLEEP)
        def my_func():
            """Doc."""
            return 1

        self.assertEqual(my_func.__name__, "my_func")
        self.assertEqual(my_func.__doc__, "Doc.")


class TestRetryingContext(unittest.TestCase):
    def test_context_manager_success_after_failures(self):
        fn, state = flaky(2)
        result = None
        for attempt in retrying(max_attempts=3, sleep=NO_SLEEP):
            with attempt:
                result = fn()
        self.assertEqual(result, "ok")
        self.assertEqual(state["calls"], 3)

    def test_context_manager_exhausted_raises(self):
        fn, state = flaky(99)
        with self.assertRaises(ValueError):
            for attempt in retrying(max_attempts=2, sleep=NO_SLEEP):
                with attempt:
                    fn()
        self.assertEqual(state["calls"], 2)

    def test_context_manager_non_retryable(self):
        fn, state = flaky(99, exc=KeyError("x"))
        with self.assertRaises(KeyError):
            for attempt in retrying(max_attempts=5, retry_on=ValueError,
                                    sleep=NO_SLEEP):
                with attempt:
                    fn()
        self.assertEqual(state["calls"], 1)


class TestCircuitBreaker(unittest.TestCase):
    def test_opens_after_threshold(self):
        breaker = CircuitBreaker(failure_threshold=2, reset_timeout=60)
        fn, state = flaky(99)
        for _ in range(2):
            with self.assertRaises(ValueError):
                breaker.call(fn)
        self.assertEqual(breaker.state, CircuitState.OPEN)
        with self.assertRaises(CircuitOpenError):
            breaker.call(fn)
        self.assertEqual(state["calls"], 2)  # third call never ran
        self.assertEqual(breaker.rejected, 1)

    def test_half_open_success_closes(self):
        clock = FakeClock()
        breaker = CircuitBreaker(failure_threshold=1, reset_timeout=10,
                                 clock=clock)
        fn, _ = flaky(1)
        with self.assertRaises(ValueError):
            breaker.call(fn)
        self.assertEqual(breaker.state, CircuitState.OPEN)
        clock.advance(10)
        self.assertEqual(breaker.state, CircuitState.HALF_OPEN)
        self.assertEqual(breaker.call(fn), "ok")
        self.assertEqual(breaker.state, CircuitState.CLOSED)

    def test_half_open_failure_reopens(self):
        clock = FakeClock()
        breaker = CircuitBreaker(failure_threshold=1, reset_timeout=10,
                                 clock=clock)
        fn, _ = flaky(99)
        with self.assertRaises(ValueError):
            breaker.call(fn)
        clock.advance(11)
        with self.assertRaises(ValueError):
            breaker.call(fn)  # trial fails
        self.assertEqual(breaker.state, CircuitState.OPEN)
        with self.assertRaises(CircuitOpenError):
            breaker.call(fn)

    def test_success_resets_failure_count(self):
        breaker = CircuitBreaker(failure_threshold=2, reset_timeout=60)
        fn, _ = flaky(1)
        with self.assertRaises(ValueError):
            breaker.call(fn)
        self.assertEqual(breaker.call(fn), "ok")
        fn2, _ = flaky(1)
        with self.assertRaises(ValueError):
            breaker.call(fn2)
        self.assertEqual(breaker.state, CircuitState.CLOSED)

    def test_breaker_as_decorator_and_reset(self):
        breaker = CircuitBreaker(failure_threshold=1, reset_timeout=60)

        @breaker
        def boom():
            raise ValueError("x")

        with self.assertRaises(ValueError):
            boom()
        with self.assertRaises(CircuitOpenError):
            boom()
        breaker.reset()
        self.assertEqual(breaker.state, CircuitState.CLOSED)
        with self.assertRaises(ValueError):
            boom()

    def test_retry_with_breaker_stops_when_open(self):
        breaker = CircuitBreaker(failure_threshold=2, reset_timeout=60)
        fn, state = flaky(99)
        wrapped = retry(max_attempts=10, sleep=NO_SLEEP,
                        circuit_breaker=breaker)(fn)
        with self.assertRaises(CircuitOpenError):
            wrapped()
        self.assertEqual(state["calls"], 2)

    def test_invalid_breaker_args(self):
        with self.assertRaises(ValueError):
            CircuitBreaker(failure_threshold=0)


class TestAsyncRetry(unittest.IsolatedAsyncioTestCase):
    async def test_async_decorator(self):
        calls = {"n": 0}

        @async_retry(max_attempts=3, async_sleep=lambda d: asyncio.sleep(0))
        async def fn():
            calls["n"] += 1
            if calls["n"] < 3:
                raise ValueError("boom")
            return "ok"

        self.assertEqual(await fn(), "ok")
        self.assertEqual(fn.stats.attempts, 3)

    async def test_retry_autodetects_async(self):
        calls = {"n": 0}

        @retry(max_attempts=2)
        async def fn():
            calls["n"] += 1
            if calls["n"] < 2:
                raise ValueError("boom")
            return "ok"

        self.assertEqual(await fn(), "ok")

    async def test_async_call_with_retry_exhausted(self):
        async def fn():
            raise ValueError("boom")

        with self.assertRaises(RetryExhaustedError):
            await async_call_with_retry(
                fn, max_attempts=2, reraise=False,
                async_sleep=lambda d: asyncio.sleep(0))

    async def test_async_retrying_context(self):
        calls = {"n": 0}
        result = None
        async for attempt in async_retrying(
                max_attempts=3, async_sleep=lambda d: asyncio.sleep(0)):
            async with attempt:
                calls["n"] += 1
                if calls["n"] < 2:
                    raise ValueError("boom")
                result = "ok"
        self.assertEqual(result, "ok")
        self.assertEqual(calls["n"], 2)

    async def test_async_breaker_decorator(self):
        breaker = CircuitBreaker(failure_threshold=1, reset_timeout=60)

        @breaker
        async def boom():
            raise ValueError("x")

        with self.assertRaises(ValueError):
            await boom()
        with self.assertRaises(CircuitOpenError):
            await boom()


if __name__ == "__main__":
    unittest.main()
