"""Async retry example. Run from the package root:

    PYTHONPATH=src python3 examples/async_usage.py
"""

import asyncio

from retryforge import async_retry, async_retrying

calls = {"n": 0}


@async_retry(max_attempts=4, initial_delay=0.05, jitter="equal",
             retry_on=(ConnectionError, TimeoutError))
async def fetch_user(user_id):
    calls["n"] += 1
    if calls["n"] < 3:
        raise ConnectionError("gateway timeout")
    return {"id": user_id, "name": "Pawan"}


async def main():
    print("async decorator:", await fetch_user(7))
    print("stats:", fetch_user.stats.snapshot())

    n = {"count": 0}
    result = None
    async for attempt in async_retrying(max_attempts=3, initial_delay=0.01):
        async with attempt:
            n["count"] += 1
            if n["count"] < 2:
                raise TimeoutError("slow")
            result = "async context ok"
    print(result, "after", n["count"], "calls")


if __name__ == "__main__":
    asyncio.run(main())
