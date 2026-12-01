import asyncio
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app import config
from app.api import account_management as accounts, task
from app.core import auth
from app.guilds import GUILDS
from app.main import app
from app.utils import cache


class GuildOverviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.original = {key: list(groups) for key, groups in config.ACCOUNT_LISTS.items()}
        for key, groups in config.ACCOUNT_LISTS.items():
            groups[:] = [(key, ["Alpha", "Beta"])]
            (self.directory / accounts.GROUP_FILE_MAP[key]).write_text("Alpha\nBeta\n", encoding="utf-8")
        for value in vars(cache).values():
            if isinstance(value, cache.SimpleCache):
                value.clear()
        self.patches = [patch.object(accounts, "CONFIG_DIR", self.temp.name),
                        patch.object(accounts, "_GROUP_LOCKS", {key: asyncio.Lock() for key in accounts.GROUP_LISTS})]
        for item in self.patches:
            item.start()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.guest = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        password = secrets.token_urlsafe(24)
        self.auth_patch = patch.dict(os.environ, {"PUBG_ADMIN_PASSWORD": password})
        self.auth_patch.start()
        auth._attempts.clear()
        response = await self.client.post("/api/auth/login", json={"password": password})
        self.assertEqual(response.status_code, 200)

    async def asyncTearDown(self):
        await task.shutdown_manual_task()
        task._job.clear()
        await self.client.aclose()
        await self.guest.aclose()
        self.auth_patch.stop()
        for item in reversed(self.patches):
            item.stop()
        for key, groups in self.original.items():
            config.ACCOUNT_LISTS[key][:] = groups
        for value in vars(cache).values():
            if isinstance(value, cache.SimpleCache):
                value.clear()
        self.temp.cleanup()

    async def test_overview_has_registered_groups_and_accurate_totals(self):
        response = await self.guest.get("/api/clan/overview")
        data = response.json()["data"]
        self.assertEqual([row["key"] for row in data["guilds"]], [guild["key"] for guild in GUILDS])
        self.assertEqual(data["guilds"][0]["name"], "7XI 公会")
        self.assertEqual(data["totals"]["total_count"], len(GUILDS) * 2)
        self.assertEqual(data["totals"]["unknown_count"], len(GUILDS) * 2)
        self.assertNotIn("HWX", data["guilds"][0]["name"])

    async def test_counts_use_current_unique_roster_and_do_not_treat_failures_as_normal(self):
        config.ACCOUNT_GROUPS[:] = [("7XI 公会", ["Alpha", "Beta", "Gamma", "Delta", "ErrorOne", "Alpha"])]
        cache.ban_result_cache.set("ban_check_result_hwx", [{"update_time": "2026-10-19T12:00:00", "account_list": [
            {"account_name": "Alpha", "status": "✅ 正常"},
            {"account_name": "Beta", "status": "⚠️ 临时封禁"},
            {"account_name": "Gamma", "status": "❌ 永久封禁"},
            {"account_name": "ErrorOne", "status": "账号不存在"},
            {"account_name": "Removed", "status": "❌ 永久封禁"},
        ]}])
        data = (await self.guest.get("/api/clan/overview")).json()["data"]["guilds"][0]
        self.assertEqual([data[key] for key in ("total_count", "normal_count", "temp_ban_count", "perm_ban_count", "unknown_count")], [5, 1, 1, 1, 2])
        self.assertTrue(data["has_results"])
        self.assertEqual(data["updated_at"], "2026-10-19T12:00:00")

    async def test_empty_guild_is_zero_and_missing_results_are_pending(self):
        config.BN_ACCOUNT_GROUPS[:] = [("波妞公会", [])]
        data = (await self.guest.get("/api/clan/overview")).json()["data"]["guilds"]
        self.assertEqual(data[1]["total_count"], 0)
        self.assertEqual(data[1]["unknown_count"], 0)
        self.assertFalse(data[1]["has_results"])
        self.assertIsNone(data[1]["updated_at"])
        self.assertEqual(data[0]["unknown_count"], 2)

    async def test_7xi_alias_keeps_original_file_shared_memory_and_cached_results(self):
        cache.ban_result_cache.set("ban_check_result_hwx", [{"account_list": [{"account_name": "Alpha", "status": "✅ 正常"}]}])
        self.assertEqual((await self.guest.get("/api/clan/ban-list-7xi")).json(), (await self.guest.get("/api/clan/ban-list")).json())
        result = await self.client.post("/api/accounts/7xi/add", json={"account": "Gamma"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(config.ACCOUNT_GROUPS[0][1], ["Alpha", "Beta", "Gamma"])
        self.assertEqual((self.directory / "accounts.txt").read_text(), "Alpha\nBeta\nGamma\n")
        legacy = (await self.guest.get("/api/accounts/hwx")).json()["data"]
        self.assertEqual(legacy["group"], "7xi")
        overview = (await self.guest.get("/api/clan/overview")).json()["data"]["guilds"][0]
        self.assertEqual((overview["total_count"], overview["normal_count"], overview["unknown_count"]), (3, 1, 2))

    async def test_7xi_rename_delete_and_import_remain_authenticated_and_atomic(self):
        response = await self.guest.post("/api/accounts/7xi/add", json={"account": "Gamma"})
        self.assertEqual(response.status_code, 401)
        preview = await self.client.post("/api/accounts/7xi/import-preview", json={"filename": "names.txt", "content": "Gamma\nBad Name\n"})
        self.assertEqual(preview.json()["data"]["group"], "7xi")
        self.assertEqual((self.directory / "accounts.txt").read_text(), "Alpha\nBeta\n")
        renamed = await self.client.put("/api/accounts/7xi/Alpha", json={"new_account": "Gamma"})
        self.assertEqual(renamed.status_code, 200)
        deleted = await self.client.delete("/api/accounts/7xi/Beta")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(config.ACCOUNT_GROUPS[0][1], ["Gamma"])
        self.assertEqual((self.directory / "accounts.txt").read_text(), "Gamma\n")

    async def test_inactive_guild_and_independent_query_routes_are_unavailable(self):
        self.assertEqual((await self.guest.get("/api/accounts/bd")).status_code, 400)
        self.assertEqual((await self.guest.get("/api/clan/ban-list-bd")).status_code, 404)
        self.assertEqual((await self.guest.get("/api/clan/rank-list-bd")).status_code, 404)
        for kind in ("ban_bd", "rank_bd", "all_bd"):
            self.assertEqual((await self.client.post("/api/task/start", json={"task_type": kind})).status_code, 400)
        for path in ("/api/query/single", "/api/query/multi"):
            self.assertIn((await self.guest.post(path, json={})).status_code, (404, 405))
        self.assertFalse(any(path.startswith("/api/query/") for path in app.openapi()["paths"]))

    async def test_task_aliases_and_status_expose_only_active_public_guilds(self):
        self.assertEqual(task._select_tasks("all_7xi"), ["ban_hwx", "rank_hwx"])
        self.assertEqual(task._select_tasks("all"), [f"{kind}_{guild['storage']}" for guild in GUILDS for kind in ("ban", "rank")])
        status = (await self.guest.get("/api/task/status")).json()["data"]
        self.assertEqual(set(status), {"job", *(guild["key"] for guild in GUILDS)})
        progress = (await self.guest.get("/api/task/progress")).json()["data"]
        self.assertEqual(set(progress), {guild["key"] for guild in GUILDS})
        stats = (await self.guest.get("/api/system/status")).json()["data"]
        self.assertEqual(stats["total_accounts"], len(GUILDS) * 2)

    async def test_reading_cards_and_details_never_creates_pubg_clients(self):
        with patch("app.core.pubg_client.create_client_pool", side_effect=AssertionError("Unexpected upstream request")):
            self.assertEqual((await self.guest.get("/api/clan/overview")).status_code, 200)
            self.assertEqual((await self.guest.get("/api/clan/ban-list-7xi")).status_code, 200)
            self.assertEqual((await self.guest.get("/api/clan/rank-list-7xi")).status_code, 200)

    async def test_public_7xi_task_name_runs_the_existing_storage_task(self):
        entered = asyncio.Event()
        seen = []

        async def runner(key):
            seen.append(key)
            entered.set()
            return True, {}

        with patch.dict(task.TASK_MAP, {"ban_hwx": ("ban_hwx", runner)}):
            response = await self.client.post("/api/task/start", json={"task_type": "ban_7xi"})
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.json()["data"]["task_type"], "ban_7xi")
            await asyncio.wait_for(entered.wait(), timeout=1)
        self.assertEqual(seen, ["ban_hwx"])
