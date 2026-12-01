import asyncio
import unittest
from email.utils import formatdate

from app.utils.limiter import AsyncRateLimiter, KeyUnavailableError, get_key_limiter
from app.utils import limiter as limiter_module


class VirtualClock:
    def __init__(self):
        self.now = 0.0
        self.wall = 1_800_000_000.0
        self.waits = []

    async def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)

    def limiter(self, **kwargs):
        return AsyncRateLimiter(clock=lambda: self.now, wall_clock=lambda: self.wall + self.now,
                                sleep=self.sleep, **kwargs)


class RateLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_callers_never_exceed_rolling_minute(self):
        clock = VirtualClock()
        limiter = clock.limiter(interval=0)
        starts = []

        async def request():
            async with limiter.request_lock:
                await limiter.acquire()
                starts.append(clock.now)

        await asyncio.gather(*(request() for _ in range(35)))
        self.assertEqual(len(starts), 35)
        for i in range(1, len(starts)):
            self.assertGreaterEqual(starts[i] - starts[i - 1], 6.099999)
        for start in starts:
            self.assertLessEqual(sum(start <= value < start + 60 for value in starts), 10)

    async def test_same_key_shares_state_and_different_keys_are_independent(self):
        limiter_module._key_limiters.clear()
        first = get_key_limiter("test-key", {})
        self.assertIs(first, get_key_limiter("test-key", {}))
        self.assertIsNot(first, get_key_limiter("other-test-key", {}))
        limiter_module._key_limiters.clear()

    async def test_remaining_zero_waits_until_reset(self):
        clock = VirtualClock()
        limiter = clock.limiter()
        await limiter.acquire()
        limiter.observe(200, {"X-RateLimit-Remaining": "0",
                              "X-RateLimit-Reset": str(clock.wall + 40)})
        await limiter.acquire()
        self.assertGreaterEqual(clock.now, 40.1)

    async def test_429_blocks_every_caller_and_uses_longer_reset(self):
        clock = VirtualClock()
        limiter = clock.limiter()
        limiter.observe(429, {"Retry-After": "5", "X-RateLimit-Reset": str(clock.wall + 45)})
        await limiter.acquire()
        self.assertGreaterEqual(clock.now, 45.1)
        self.assertEqual(limiter.rate_limited, 1)

    async def test_retry_after_http_date_and_invalid_values(self):
        clock = VirtualClock()
        limiter = clock.limiter()
        limiter.observe(429, {"Retry-After": formatdate(clock.wall + 30, usegmt=True)})
        await limiter.acquire()
        self.assertGreaterEqual(clock.now, 30.1)
        before = clock.now
        limiter.observe(429, {"Retry-After": "nan", "X-RateLimit-Reset": "garbage"})
        await limiter.acquire()
        self.assertGreaterEqual(clock.now - before, 60.0999)

    async def test_server_date_handles_local_clock_skew(self):
        clock = VirtualClock()
        limiter = clock.limiter()
        limiter.observe(200, {"Date": formatdate(clock.wall + 3600, usegmt=True),
                              "X-RateLimit-Remaining": "0",
                              "X-RateLimit-Reset": str(clock.wall + 3630)})
        await limiter.acquire()
        self.assertAlmostEqual(clock.now, 30.1)

    async def test_smaller_server_limit_reduces_local_budget(self):
        clock = VirtualClock()
        limiter = clock.limiter()
        limiter.observe(200, {"X-RateLimit-Limit": "5"})
        await limiter.acquire()
        await limiter.acquire()
        self.assertEqual(limiter.limit, 5)
        self.assertGreaterEqual(clock.now, 12.1)

    async def test_invalid_key_stops_queued_requests(self):
        limiter = VirtualClock().limiter()
        limiter.observe(401, {})
        with self.assertRaises(KeyUnavailableError):
            await limiter.acquire()
        self.assertEqual(limiter.requests, 0)

    async def test_cancelling_waiter_does_not_consume_a_request_or_leave_lock(self):
        started = asyncio.Event()
        blocked = asyncio.Event()

        async def sleep(_):
            started.set()
            await blocked.wait()

        limiter = AsyncRateLimiter(clock=lambda: 0.0, sleep=sleep)
        await limiter.acquire()
        task = asyncio.create_task(limiter.acquire())
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(limiter.requests, 1)
        self.assertFalse(limiter._lock.locked())


if __name__ == "__main__":
    unittest.main()
