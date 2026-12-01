import asyncio
import tempfile
import os
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from app import config
from app.api import account_management
from app.core import scheduler, ban_check, rank_check, http
from app.guilds import ACTIVE_GROUPS
from app.main import app
from app.utils import cache, limiter
from test_pubg_client import FakeSession, player
from test_rate_limits import VirtualClock


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        limiter._key_limiters.clear()
        for value in vars(cache).values():
            if isinstance(value, cache.SimpleCache):
                value.clear()
        self.original_keys = list(config.API_KEYS)
        self.original_groups = list(config.ACCOUNT_GROUPS)
        config.API_KEYS[:] = ["test-key"]
        self.clock = VirtualClock()
        limiter._key_limiters["test-key"] = self.clock.limiter()
        self.session = FakeSession()

        @asynccontextmanager
        async def fake_http_session():
            yield self.session

        self.fake_http_session = fake_http_session
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.auth_patch = patch.dict(os.environ, {"PUBG_ADMIN_PASSWORD": "test-only-password"})
        self.auth_patch.start()
        from app.core import auth
        auth._attempts.clear()
        result = await self.api.post("/api/auth/login", json={"password": "test-only-password"})
        self.assertEqual(result.status_code, 200)

    async def asyncTearDown(self):
        await self.api.aclose()
        self.auth_patch.stop()
        config.API_KEYS[:] = self.original_keys
        config.ACCOUNT_GROUPS[:] = self.original_groups
        limiter._key_limiters.clear()

    async def test_health_route_and_task_validation(self):
        self.assertEqual((await self.api.get("/health")).json()["code"], 200)
        self.assertEqual((await self.api.post("/api/task/trigger", json=[])).status_code, 400)
        self.assertEqual((await self.api.post("/api/task/trigger", json={"task_type": 1})).status_code, 400)

    async def test_system_status_exposes_counters_without_key(self):
        response = await self.api.get("/api/system/status")
        result = response.json()["data"]
        self.assertEqual(len(result["api_rate_limits"]), 1)
        self.assertNotIn("test-key", response.text)
        self.assertEqual((await self.api.get("/api/system/logs?lines=0")).status_code, 422)

    async def test_completed_ban_and_rank_share_data_and_complete_progress(self):
        config.ACCOUNT_GROUPS[:] = [("Test group", ["Alpha", "Beta", "Alpha"])]
        with patch.object(ban_check, "http_session", self.fake_http_session), \
             patch.object(rank_check, "http_session", self.fake_http_session):
            ok, ban_result = await ban_check.run_ban_check()
            self.assertTrue(ok)
            self.assertEqual(ban_result[0]["total_count"], 2)
            calls_before_rank = len(self.session.calls)
            ok, rank_result = await rank_check.run_rank_check()
            self.assertTrue(ok)
            self.assertEqual(rank_result["total_count"], 2)
            self.assertEqual(len(self.session.calls), calls_before_rank)
            self.assertEqual(ban_check.get_ban_task_progress(), 100)
            self.assertEqual(rank_check.get_rank_task_progress(), 100)

    async def test_out_of_order_rank_completion_counts_completed_work(self):
        config.ACCOUNT_GROUPS[:] = [("Test group", ["Alpha", "Beta"])]
        second_done, release_first = asyncio.Event(), asyncio.Event()

        async def get_rank(account_id):
            if account_id == "account.Alpha":
                await release_first.wait()
            else:
                second_done.set()
            return "黄金 2", "2200"

        class Client:
            get_current_season_id = AsyncMock(return_value="season.test")
            get_player_ranked_info = staticmethod(get_rank)

        snapshot = {name: player(name) for name in ("Alpha", "Beta")}
        with patch.object(rank_check, "http_session", self.fake_http_session), \
             patch.object(rank_check, "create_client_pool", AsyncMock(return_value=[Client(), Client()])), \
             patch.object(rank_check, "prefetch_players", AsyncMock(return_value=(snapshot, {}))):
            task = asyncio.create_task(rank_check.run_rank_check())
            await second_done.wait()
            try:
                self.assertEqual(rank_check.get_rank_task_progress(), 50)
            finally:
                release_first.set()
                await task
            self.assertEqual(rank_check.get_rank_task_progress(), 100)

    async def test_rank_baseline_starts_with_first_successful_result(self):
        config.ACCOUNT_GROUPS[:] = [("Test group", ["Alpha"])]
        ranked = AsyncMock(side_effect=[("未获取", "0"), ("黄金 2", "2200"), ("黄金 2", "2250")])
        with patch.object(rank_check, "http_session", self.fake_http_session), \
             patch("app.core.pubg_client.PubgApiClient.get_player_ranked_info", ranked):
            await rank_check.run_rank_check()
            _, second = await rank_check.run_rank_check()
            _, third = await rank_check.run_rank_check()
        self.assertEqual(second["rank_list"][0]["rank_change"], 0)
        self.assertEqual(third["rank_list"][0]["rank_change"], 50)

    async def test_config_reload_preserves_references_and_account_edits_update_tasks(self):
        groups = ban_check._TASK_INFO["ban_hwx"]["account_groups"]
        keys, global_config = config.API_KEYS, config.GLOBAL_CONFIG
        config.load_config()
        self.assertIs(config.ACCOUNT_GROUPS, groups)
        self.assertIs(config.API_KEYS, keys)
        self.assertIs(config.GLOBAL_CONFIG, global_config)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "accounts.txt"
            account_management._write_accounts(str(target), ["Alpha", "Beta"])
            self.assertEqual(target.read_text(encoding="utf-8"), "Alpha\nBeta\n")
            self.assertEqual(groups[0][1], ["Alpha", "Beta"])
        config.API_KEYS[:] = ["test-key"]

    async def test_disabled_scheduler_never_starts_task_and_interval_is_used(self):
        with patch.dict(config.GLOBAL_CONFIG, {"scheduler": {"enable_auto_task": False, "interval_hours": 2}}):
            scheduler.start_scheduler()
            self.assertTrue(scheduler._loop_task is None or scheduler._loop_task.done())
            self.assertEqual(scheduler._round_wait_seconds(), 7200)

    async def test_scheduler_shutdown_waits_for_cancelled_loop(self):
        entered = asyncio.Event()
        cleaned = asyncio.Event()

        async def forever():
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        with patch.object(scheduler, "_forever_loop", forever), \
             patch.dict(config.GLOBAL_CONFIG, {"scheduler": {"enable_auto_task": True}}):
            scheduler.start_scheduler()
            await entered.wait()
            await scheduler.shutdown_scheduler()
        self.assertTrue(cleaned.is_set())
        self.assertIsNone(scheduler._loop_task)

    async def test_scheduler_orders_groups_for_cache_reuse(self):
        order = []

        async def run(key):
            order.append(key)
            return True, {}

        with patch.object(scheduler, "run_ban_check", run), patch.object(scheduler, "run_rank_check", run):
            await scheduler._full_task_round()
        self.assertEqual(order, [f"{kind}_{group}" for group in ACTIVE_GROUPS
                                for kind in ("ban", "rank")])

    async def test_lifespan_http_session_is_shared_and_closed(self):
        await http.start_http_session()
        try:
            async with http.http_session() as first:
                async with http.http_session() as second:
                    self.assertIs(first, second)
                    self.assertFalse(first.closed)
            self.assertFalse(first.closed)
        finally:
            await http.close_http_session()
        self.assertTrue(first.closed)

    async def test_cancelled_ban_task_releases_locks_and_clears_running_state(self):
        config.ACCOUNT_GROUPS[:] = [("Test group", ["Alpha"])]
        started = asyncio.Event()
        wait_forever = asyncio.Event()

        async def block(*args):
            started.set()
            await wait_forever.wait()

        with patch.object(ban_check, "http_session", self.fake_http_session), \
             patch("app.core.pubg_client.PubgApiClient.get_batch_ban_status", block):
            task = asyncio.create_task(ban_check.run_ban_check())
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse(ban_check.TASK_RUNNING_LOCK.locked())
        self.assertFalse(ban_check.get_ban_task_status()["is_running"])
        self.assertEqual(ban_check.get_ban_task_status()["last_run_status"], "已取消")

    async def test_failed_manual_task_returns_failure(self):
        from app.api import task
        failed = AsyncMock(return_value=(False, {}))
        with patch.dict(task.TASK_MAP, {"ban_hwx": ("ban_hwx", failed)}):
            result = await self.api.post("/api/task/trigger", json={"task_type": "ban_hwx"})
        self.assertEqual(result.status_code, 503)


if __name__ == "__main__":
    unittest.main()
