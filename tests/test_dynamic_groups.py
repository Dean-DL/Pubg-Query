import asyncio
import json
import os
import secrets
import tempfile
import threading
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import httpx

from app import config, guilds
from app.api import account_management as accounts, groups, task
from app.core import auth, ban_check, rank_check, results_store, scheduler
from app.core.pubg_client import BAN_CHECK_TIMES
from app.main import app
from app.utils import cache, limiter
from test_pubg_client import FakeSession
from test_rate_limits import VirtualClock


class DynamicGroupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.registry = [dict(group) for group in guilds.GUILDS]
        self.lists = dict(config.ACCOUNT_LISTS)
        self.contents = {key: [(label, list(names)) for label, names in value] for key, value in self.lists.items()}
        self.original_keys = list(config.API_KEYS)
        self.original_config = dict(config.GLOBAL_CONFIG)
        self.patches = [patch.object(config, "CONFIG_DIR", self.temp.name),
            patch.object(accounts, "CONFIG_DIR", self.temp.name),
            patch.object(accounts, "_GROUP_LOCKS", {}),
            patch.object(groups, "_registry_lock", asyncio.Lock()),
            patch.object(results_store, "_path", str(self.directory / "results.sqlite3")),
            patch.object(results_store, "_enabled", False),
            patch.dict(ban_check._TASK_INFO), patch.dict(rank_check._RANK_TASK_INFO), patch.dict(task.TASK_MAP)]
        for item in self.patches:
            item.start()
        guilds.load_group_registry(self.temp.name)
        for guild in guilds.GUILDS:
            config.ACCOUNT_LISTS[guild["storage"]][:] = [(guild["name"], [])]
            (self.directory / guild["file"]).write_text("", encoding="utf-8")
        password = secrets.token_urlsafe(24)
        self.env = patch.dict(os.environ, {"PUBG_ADMIN_PASSWORD": password})
        self.env.start()
        auth._attempts.clear()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.guest = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.assertEqual((await self.client.post("/api/auth/login", json={"password": password})).status_code, 200)
        for value in vars(cache).values():
            if isinstance(value, cache.SimpleCache):
                value.clear()

    async def asyncTearDown(self):
        await task.shutdown_manual_task()
        task._job.clear()
        await self.client.aclose()
        await self.guest.aclose()
        self.env.stop()
        for item in reversed(self.patches):
            item.stop()
        guilds.GUILDS[:] = self.registry
        guilds.ACTIVE_GROUPS[:] = [g["storage"] for g in self.registry]
        guilds.GUILD_NAMES.clear()
        guilds.GUILD_NAMES.update((g["storage"], g["name"]) for g in self.registry)
        guilds.GROUP_FILE_MAP.clear()
        guilds.GROUP_FILE_MAP.update((g["storage"], g["file"]) for g in self.registry)
        config.ACCOUNT_LISTS.clear()
        config.ACCOUNT_LISTS.update(self.lists)
        for key, value in self.contents.items():
            config.ACCOUNT_LISTS[key][:] = value
        config.API_KEYS[:] = self.original_keys
        config.GLOBAL_CONFIG.clear()
        config.GLOBAL_CONFIG.update(self.original_config)
        limiter._key_limiters.clear()
        for value in vars(cache).values():
            if isinstance(value, cache.SimpleCache):
                value.clear()
        self.temp.cleanup()

    async def create(self, name="训练分组"):
        result = await self.client.post("/api/groups", json={"name": name})
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()["data"]["key"]

    async def test_creation_requires_admin_and_same_origin(self):
        self.assertEqual((await self.guest.post("/api/groups", json={"name": "新分组"})).status_code, 401)
        result = await self.client.post("/api/groups", json={"name": "新分组"}, headers={"Origin": "https://elsewhere.invalid"})
        self.assertEqual(result.status_code, 403)
        self.assertEqual(len((await self.guest.get("/api/groups")).json()["data"]), 3)
        self.assertFalse((self.directory / "groups.json").exists())

    async def test_new_group_supports_import_preview_crud_and_live_statistics(self):
        key = await self.create()
        path = self.directory / guilds.GROUP_FILE_MAP[key]
        self.assertEqual(path.read_text(), "")
        preview = (await self.client.post(f"/api/accounts/{key}/import-preview", json={
            "filename": "names.txt", "content": "Alpha\nBeta\nAlpha\nBad Name\n"})).json()["data"]
        self.assertEqual(preview["new_accounts"], ["Alpha", "Beta"])
        self.assertEqual(len(preview["invalid_lines"]), 1)
        self.assertEqual(preview["duplicate_count"], 1)
        self.assertEqual(path.read_text(), "")
        await self.client.post(f"/api/accounts/{key}/batch-add", json={"accounts": preview["new_accounts"]})
        self.assertEqual(config.ACCOUNT_LISTS[key][0][1], ["Alpha", "Beta"])
        cache.ban_result_cache.set(f"ban_check_result_{key}", [{"account_list": [{"account_name": "Alpha", "status": "✅ 正常"}]}])
        overview = (await self.guest.get("/api/clan/overview")).json()["data"]["guilds"][-1]
        self.assertEqual((overview["total_count"], overview["normal_count"], overview["unknown_count"]), (2, 1, 1))
        self.assertEqual((await self.client.put(f"/api/accounts/{key}/Alpha", json={"new_account": "Gamma"})).status_code, 200)
        self.assertEqual((await self.client.delete(f"/api/accounts/{key}/Beta")).status_code, 200)
        self.assertEqual(path.read_text(), "Gamma\n")
        self.assertEqual((await self.guest.get("/api/task/status")).json()["data"][key]["ban"]["last_run_status"], "未执行")
        self.assertEqual(task._select_tasks(f"all_{key}"), [f"ban_{key}", f"rank_{key}"])

    async def test_names_are_validated_and_concurrent_duplicates_only_commit_once(self):
        for name in ("", " \n", "x" * 25, "隐藏\u202e文字"):
            self.assertEqual((await self.client.post("/api/groups", json={"name": name})).status_code, 422)
        for name in ("7XI", " ７ＸＩ公会 ", "波妞"):
            self.assertEqual((await self.client.post("/api/groups", json={"name": name})).status_code, 409)
        results = await asyncio.gather(*(self.client.post("/api/groups", json={"name": "新增组"}) for _ in range(2)))
        self.assertEqual(sorted(result.status_code for result in results), [201, 409])
        self.assertEqual(len(json.loads((self.directory / "groups.json").read_text(encoding="utf-8"))), 1)

    async def test_registry_failure_rolls_back_the_empty_roster_and_live_state(self):
        original = groups.atomic_write

        def fail_registry(path, content):
            if str(path).endswith("groups.json"):
                raise OSError("simulated write failure")
            return original(path, content)

        with patch.object(groups, "atomic_write", side_effect=fail_registry):
            self.assertEqual((await self.client.post("/api/groups", json={"name": "新分组"})).status_code, 503)
        self.assertEqual(len(guilds.GUILDS), 3)
        self.assertEqual(list(self.directory.glob("g*_Accounts.txt")), [])
        self.assertFalse((self.directory / "groups.json").exists())

    async def test_cancelled_creation_finishes_the_disk_commit_and_publishes_matching_memory(self):
        entered, release = threading.Event(), threading.Event()
        original = groups.atomic_write

        def paused_registry(path, content):
            if str(path).endswith("groups.json"):
                entered.set()
                if not release.wait(3):
                    raise TimeoutError("test synchronization timeout")
            original(path, content)

        with patch.object(groups, "atomic_write", side_effect=paused_registry):
            request = asyncio.create_task(self.client.post("/api/groups", json={"name": "取消中的分组"}))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                request.cancel()
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await request
        saved = json.loads((self.directory / "groups.json").read_text(encoding="utf-8"))[-1]
        self.assertEqual(guilds.GUILDS[-1]["key"], saved["key"])
        self.assertEqual(config.ACCOUNT_LISTS[saved["key"]][0][1], [])

    async def test_new_group_can_start_a_managed_manual_task_without_restart(self):
        key = await self.create()
        called = []

        async def runner(task_key):
            called.append(task_key)
            return True, {}

        with patch.dict(task.TASK_MAP, {f"ban_{key}": (f"ban_{key}", runner)}):
            result = await self.client.post("/api/task/start", json={"task_type": f"ban_{key}"})
            self.assertEqual(result.status_code, 202)
            await task._manual_task
        self.assertEqual(called, [f"ban_{key}"])
        self.assertEqual(task._job["status"], "completed")

    async def test_invalid_registry_is_preserved_and_never_loaded_as_a_file_path(self):
        path = self.directory / "groups.json"
        payload = json.dumps([{"key": "../../outside", "name": "新分组"}])
        path.write_text(payload)
        with self.assertRaises(ValueError):
            guilds.load_group_registry(self.temp.name)
        self.assertEqual(path.read_text(), payload)
        self.assertEqual((await self.client.post("/api/groups", json={"name": "新分组"})).status_code, 503)
        self.assertEqual(len(guilds.GUILDS), 3)

    async def test_group_name_is_not_used_as_a_path(self):
        name = "../<训练>&组"
        key = await self.create(name)
        self.assertRegex(key, r"^g[0-9a-f]{16}$")
        self.assertEqual(guilds.GROUP_FILE_MAP[key], f"{key}_Accounts.txt")
        self.assertEqual((await self.guest.get("/api/groups")).json()["data"][-1]["name"], name)

    async def test_config_and_detection_results_restore_custom_groups_after_restart(self):
        key = await self.create()
        await self.client.post(f"/api/accounts/{key}/batch-add", json={"accounts": ["Alpha", "Beta"]})
        (self.directory / "config.yaml").write_text("scheduler:\n  enable_auto_task: false\n")
        (self.directory / "api_keys.txt").write_text(secrets.token_urlsafe(24))
        reference = config.ACCOUNT_LISTS[key]
        config.load_config()
        self.assertIs(config.ACCOUNT_LISTS[key], reference)
        self.assertEqual(reference[0][1], ["Alpha", "Beta"])
        self.assertEqual(guilds.public_group(key), key)
        await results_store.restore_results()
        rows = [{"account_list": [{"account_name": "Alpha", "status": "✅ 正常"}]}]
        await results_store.persist_results({f"ban_check_result_{key}": rows})
        cache.ban_result_cache.clear()
        await results_store.restore_results()
        self.assertEqual(ban_check.get_cached_ban_result(f"ban_{key}")[0]["account_list"], rows[0]["account_list"])

    async def test_groups_created_mid_round_join_the_next_scheduled_round(self):
        order, created = [], []

        async def run(key):
            order.append(key)
            if not created:
                created.append(await self.create())
            return True, {}

        with patch.object(scheduler, "run_ban_check", run), patch.object(scheduler, "run_rank_check", run):
            await scheduler._full_task_round()
            self.assertEqual(len(order), 6)
            order.clear()
            await scheduler._full_task_round()
        self.assertEqual(order[-2:], [f"ban_{created[0]}", f"rank_{created[0]}"])

    async def test_scheduled_custom_group_uses_real_runners_with_fake_http_and_shared_cache(self):
        key = await self.create()
        await self.client.post(f"/api/accounts/{key}/batch-add", json={"accounts": ["Alpha", "Beta"]})
        fake_key = secrets.token_urlsafe(24)
        config.API_KEYS[:] = [fake_key]
        limiter._key_limiters[fake_key] = VirtualClock().limiter()
        session = FakeSession()

        @asynccontextmanager
        async def fake_http():
            yield session

        with patch.object(ban_check, "http_session", fake_http), patch.object(rank_check, "http_session", fake_http):
            await scheduler._full_task_round()
        self.assertEqual(ban_check.get_ban_task_progress(f"ban_{key}"), 100)
        self.assertEqual(rank_check.get_rank_task_progress(f"rank_{key}"), 100)
        self.assertEqual(rank_check.get_cached_rank_result(f"rank_{key}")["total_count"], 2)
        # Ban voting needs a majority; the following rank check reuses those players.
        self.assertEqual(sum(url.endswith("/players") for url, _ in session.calls), BAN_CHECK_TIMES // 2 + 1)
        overview = (await self.guest.get("/api/clan/overview")).json()["data"]["guilds"][-1]
        self.assertEqual((overview["total_count"], overview["normal_count"]), (2, 2))

    async def test_more_than_ten_groups_keep_their_cached_results(self):
        keys = [await self.create(f"测试组{i}") for i in range(12)]
        for key in keys:
            cache.ban_result_cache.set(f"ban_check_result_{key}", [])
            cache.rank_result_cache.set(f"rank_check_result_{key}", {"total_count": 0})
            cache.last_rank_cache.set(f"last_rank_result_{key}", {"first_rank_map": {}})
        for key in keys:
            self.assertIsNotNone(cache.ban_result_cache.get(f"ban_check_result_{key}"))
            self.assertIsNotNone(cache.rank_result_cache.get(f"rank_check_result_{key}"))
            self.assertIsNotNone(cache.last_rank_cache.get(f"last_rank_result_{key}"))
