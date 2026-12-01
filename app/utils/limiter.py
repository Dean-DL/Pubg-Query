"""单进程、单事件循环内共享的 Key 配额控制。"""
import asyncio
import math
import time
from collections import deque
from datetime import timezone
from email.utils import parsedate_to_datetime


class KeyUnavailableError(RuntimeError):
    pass


class AsyncRateLimiter:
    def __init__(self, interval=6.1, requests_per_minute=10, safety_margin=0.1,
                 *, clock=time.monotonic, wall_clock=time.time, sleep=asyncio.sleep):
        self.limit = max(1, int(requests_per_minute))
        self.margin = max(0.1, float(safety_margin))
        self.interval = max(float(interval), 60.0 / self.limit + self.margin)
        self._clock, self._wall_clock, self._sleep = clock, wall_clock, sleep
        self._lock = asyncio.Lock()
        # 请求开始直到响应头处理完成，单 Key 只允许一个在途请求。
        self.request_lock = asyncio.Lock()
        self._history = deque()
        self._next_request = 0.0
        self._blocked_until = 0.0
        self._server_remaining = None
        self._server_reset = 0.0
        self.disabled = False
        self.requests = 0
        self.rate_limited = 0

    async def acquire(self):
        async with self._lock:
            while True:
                if self.disabled:
                    raise KeyUnavailableError("API Key 无效或无访问权限，请检查配置")
                now = self._clock()
                while self._history and self._history[0] <= now - 60.0 - self.margin:
                    self._history.popleft()
                if self._server_remaining is not None and now >= self._server_reset:
                    self._server_remaining = None
                deadline = max(self._next_request, self._blocked_until)
                if len(self._history) >= self.limit:
                    deadline = max(deadline, self._history[0] + 60.0 + self.margin)
                if self._server_remaining is not None and self._server_remaining <= 0:
                    deadline = max(deadline, self._server_reset)
                if deadline > now:
                    await self._sleep(deadline - now)
                    continue
                self._history.append(now)
                self._next_request = now + self.interval
                if self._server_remaining is not None:
                    self._server_remaining -= 1
                self.requests += 1
                return

    @staticmethod
    def _number(value):
        try:
            number = float(value)
            return number if math.isfinite(number) else None
        except (ValueError, TypeError):
            return None

    def observe(self, status, headers):
        """处理响应头；冷却状态对同 Key 的所有调用者生效。"""
        now = self._clock()
        wall_now = self._wall_clock()
        # 优先使用服务端 Date，降低本机时钟偏差的影响。
        try:
            wall_now = parsedate_to_datetime(headers.get("Date", "")).timestamp()
        except (ValueError, TypeError, OverflowError):
            pass
        reset = self._number(headers.get("X-RateLimit-Reset"))
        remaining = self._number(headers.get("X-RateLimit-Remaining"))
        server_limit = self._number(headers.get("X-RateLimit-Limit"))
        if server_limit is not None and server_limit >= 1:
            self.limit = min(self.limit, int(server_limit))
            self.interval = max(self.interval, 60.0 / self.limit + self.margin)
        if remaining is not None:
            self._server_remaining = max(0, int(remaining))
            self._server_reset = now + max(0.0, reset - wall_now) + self.margin if reset is not None else now + 60.0 + self.margin
        if status == 429:
            self.rate_limited += 1
            retry = self._number(headers.get("Retry-After"))
            if retry is None:
                try:
                    retry_date = parsedate_to_datetime(headers.get("Retry-After", ""))
                    if retry_date.tzinfo is None:
                        retry_date = retry_date.replace(tzinfo=timezone.utc)
                    retry = retry_date.timestamp() - wall_now
                except (ValueError, TypeError, OverflowError):
                    retry = None
            delay = max(1.0, retry if retry is not None else 60.0,
                        reset - wall_now if reset is not None else 0.0)
            self._blocked_until = max(self._blocked_until, now + delay + self.margin)
        elif status in (401, 403):
            self.disabled = True

    def snapshot(self):
        return {
            "requests": self.requests,
            "rate_limited": self.rate_limited,
            "requests_per_minute": self.limit,
            "interval_seconds": self.interval,
            "cooldown_seconds": round(max(0.0, self._blocked_until - self._clock(),
                self._server_reset - self._clock() if self._server_remaining == 0 else 0.0), 1),
            "disabled": self.disabled,
        }


_key_limiters = {}


def get_key_limiter(api_key, detection):
    if api_key not in _key_limiters:
        _key_limiters[api_key] = AsyncRateLimiter(
            detection.get("min_request_interval", 6.1),
            detection.get("requests_per_minute", 10),
            detection.get("rate_limit_safety_margin", 0.1),
        )
    return _key_limiters[api_key]


def get_rate_limit_status():
    # 只返回编号，避免向接口或日志暴露 Key 内容。
    return [{"key_index": i, **limiter.snapshot()}
            for i, limiter in enumerate(_key_limiters.values(), 1)]
