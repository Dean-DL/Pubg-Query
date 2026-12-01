import asyncio
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from app.main import app
from app import config
from app.api import account_management as accounts, task, system
from app.core import auth, ban_check, results_store
from app.utils import cache, storage


class ManagementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.original_groups = {key: list(groups) for key, groups in accounts.GROUP_LISTS.items()}
        for key, groups in accounts.GROUP_LISTS.items():
            groups[:] = [(key, ["Alpha", "Beta"])]
            (self.directory / accounts.GROUP_FILE_MAP[key]).write_text("Alpha\nBeta\n", encoding="utf-8")
        self.patches = [patch.object(accounts, "CONFIG_DIR", self.temp.name),
                        patch.object(accounts, "_GROUP_LOCKS", {key: asyncio.Lock() for key in accounts.GROUP_FILE_MAP}),
                        patch.dict(os.environ, {"PUBG_ADMIN_PASSWORD": "test-only-password"})]
        for item in self.patches:
            item.start()
        auth._attempts.clear()
        auth._sessions.clear()
        for value in vars(cache).values():
            if isinstance(value, cache.SimpleCache):
                value.clear()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test")
        self.guest = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test")
        login = await self.client.post("/api/auth/login", json={"password": "test-only-password"})
        self.assertEqual(login.status_code, 200)
        self.login_response = login

    async def asyncTearDown(self):
        await task.shutdown_manual_task()
        task._job.clear()
        await self.client.aclose()
        await self.guest.aclose()
        for item in reversed(self.patches):
            item.stop()
        for key, groups in self.original_groups.items():
            accounts.GROUP_LISTS[key][:] = groups
        self.temp.cleanup()

    async def test_guests_can_read_names_and_changes_but_cannot_modify_or_read_logs(self):
        self.assertEqual((await self.guest.get("/api/accounts/hwx")).status_code, 200)
        self.assertEqual((await self.guest.get("/api/system/changelog")).status_code, 200)
        self.assertEqual((await self.guest.get("/api/system/logs")).status_code, 401)
        for path, body in (("/api/accounts/hwx/add", {"account": "Gamma"}),
                           ("/api/task/start", {"task_type": "ban_hwx"}),
                           ("/api/task/cancel", {})):
            self.assertEqual((await self.guest.post(path, json=body)).status_code, 401)

    async def test_session_cookie_is_httponly_and_logout_invalidates_it(self):
        cookie = self.login_response.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        self.assertEqual((await self.client.get("/api/auth/session")).json()["data"]["authenticated"], True)
        await self.client.post("/api/auth/logout")
        self.assertEqual((await self.client.post("/api/accounts/hwx/add", json={"account": "Gamma"})).status_code, 401)

    async def test_cross_origin_mutations_and_login_are_rejected(self):
        response = await self.client.post("/api/accounts/hwx/add", json={"account": "Gamma"}, headers={"Origin": "https://other.example"})
        self.assertEqual(response.status_code, 403)
        response = await self.guest.post("/api/auth/login", json={"password": "test-only-password"}, headers={"Origin": "https://other.example"})
        self.assertEqual(response.status_code, 403)

    async def test_repeated_wrong_passwords_are_throttled(self):
        for _ in range(5):
            self.assertEqual((await self.guest.post("/api/auth/login", json={"password": "wrong"})).status_code, 401)
        self.assertEqual((await self.guest.post("/api/auth/login", json={"password": "wrong"})).status_code, 429)

    async def test_add_rename_delete_update_disk_and_shared_task_lists(self):
        reference = ban_check._TASK_INFO["ban_hwx"]["account_groups"]
        response = await self.client.post("/api/accounts/hwx/add", json={"account": " Gamma "})
        self.assertEqual(response.json()["data"]["accounts"], ["Alpha", "Beta", "Gamma"])
        response = await self.client.put("/api/accounts/hwx/Gamma", json={"new_account": " Delta "})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(reference[0][1], ["Alpha", "Beta", "Delta"])
        self.assertIn("Delta", (self.directory / "accounts.txt").read_text())
        response = await self.client.delete("/api/accounts/hwx/Delta")
        self.assertEqual(response.json()["data"]["accounts"], ["Alpha", "Beta"])
        self.assertIs(reference, config.ACCOUNT_GROUPS)

    async def test_normalized_duplicates_and_configuration_injection_are_rejected(self):
        self.assertEqual((await self.client.post("/api/accounts/hwx/add", json={"account": " Alpha "})).status_code, 409)
        for value in ("", " ", "Alpha\nInjected", "#Comment", "Alpha,Beta", "../file", "abc\x00def"):
            response = await self.client.post("/api/accounts/hwx/add", json={"account": value})
            self.assertEqual(response.status_code, 422, value)
        self.assertEqual((self.directory / "accounts.txt").read_text(), "Alpha\nBeta\n")

    async def test_batch_add_delete_are_deduplicated_and_preserve_order(self):
        response = await self.client.post("/api/accounts/hwx/batch-add", json={"accounts": ["Alpha", "Gamma", " Gamma ", "Delta"]})
        self.assertEqual(response.json()["data"]["added"], ["Gamma", "Delta"])
        response = await self.client.post("/api/accounts/hwx/batch-delete", json={"accounts": ["Alpha", "Gamma", "Missing"]})
        self.assertEqual(response.json()["data"]["accounts"], ["Beta", "Delta"])
        self.assertEqual(response.json()["data"]["not_found"], ["Missing"])

    async def test_concurrent_additions_do_not_overwrite_each_other(self):
        responses = await asyncio.gather(*(self.client.post("/api/accounts/hwx/add", json={"account": f"Player{i}"}) for i in range(12)))
        self.assertTrue(all(response.status_code == 200 for response in responses))
        names = (await self.client.get("/api/accounts/hwx")).json()["data"]["accounts"]
        self.assertEqual(len(names), 14)
        self.assertEqual(set(names), {"Alpha", "Beta", *(f"Player{i}" for i in range(12))})

    async def test_failed_atomic_replace_preserves_file_and_memory(self):
        with patch.object(storage.os, "replace", side_effect=OSError("simulated failure")):
            response = await self.client.post("/api/accounts/hwx/add", json={"account": "Gamma"})
        self.assertEqual(response.status_code, 500)
        self.assertEqual((self.directory / "accounts.txt").read_text(), "Alpha\nBeta\n")
        self.assertEqual(config.ACCOUNT_GROUPS[0][1], ["Alpha", "Beta"])
        self.assertFalse(list(self.directory.glob("*.tmp")))

    async def test_cancellation_during_write_finishes_memory_sync(self):
        entered, release = threading.Event(), threading.Event()
        original = accounts._atomic_write_only

        def write(path, names):
            entered.set()
            release.wait(timeout=5)
            original(path, names)

        with patch.object(accounts, "_atomic_write_only", write):
            operation = asyncio.create_task(accounts.add_account("hwx", accounts.AddAccountRequest(account="Gamma")))
            await asyncio.to_thread(entered.wait, 5)
            operation.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await operation
        self.assertEqual(config.ACCOUNT_GROUPS[0][1], ["Alpha", "Beta", "Gamma"])
        self.assertIn("Gamma", (self.directory / "accounts.txt").read_text())

    async def test_deletion_prunes_display_results_and_daily_baseline(self):
        cache.ban_result_cache.set("ban_check_result_hwx", [{"account_list": [{"account_name": "Alpha", "status": "✅ 正常"}, {"account_name": "Beta", "status": "❌ 永久封禁"}]}])
        cache.rank_result_cache.set("rank_check_result_hwx", {"rank_list": [{"account_name": "Alpha", "rank": 1}, {"account_name": "Beta", "rank": 2}]})
        cache.last_rank_cache.set("last_rank_result_hwx", {"first_rank_map": {"Alpha": 1, "Beta": 2}})
        await self.client.delete("/api/accounts/hwx/Alpha")
        bans = cache.ban_result_cache.get("ban_check_result_hwx")[0]
        self.assertEqual((bans["total_count"], bans["normal_count"], bans["perm_ban_count"]), (1, 0, 1))
        self.assertEqual(cache.rank_result_cache.get("rank_check_result_hwx")["rank_list"][0]["rank"], 1)
        self.assertEqual(cache.last_rank_cache.get("last_rank_result_hwx")["first_rank_map"], {"Beta": 2})

    async def test_external_config_edits_are_loaded_without_restart(self):
        (self.directory / "accounts.txt").write_text("Alpha\nExternalID\n", encoding="utf-8")
        result = await self.client.get("/api/accounts/hwx")
        self.assertEqual(result.json()["data"]["accounts"], ["Alpha", "ExternalID"])
        self.assertEqual(config.ACCOUNT_GROUPS[0][1], ["Alpha", "ExternalID"])

    async def test_background_start_returns_immediately_and_rejects_duplicates(self):
        release = asyncio.Event()

        async def runner(_):
            await release.wait()
            return True, {}

        with patch.dict(task.TASK_MAP, {"ban_hwx": ("ban_hwx", runner)}):
            response = await self.client.post("/api/task/start", json={"task_type": "ban_hwx"})
            self.assertEqual(response.status_code, 202)
            self.assertEqual((await self.client.post("/api/task/start", json={"task_type": "ban_hwx"})).status_code, 409)
            status = (await self.client.get("/api/task/status")).json()["data"]["job"]
            self.assertEqual(status["id"], response.json()["data"]["id"])
            release.set()
            await task._manual_task
        self.assertEqual(task._job["status"], "completed")

    async def test_background_failure_and_cancellation_are_visible(self):
        with patch.dict(task.TASK_MAP, {"ban_hwx": ("ban_hwx", AsyncMock(return_value=(False, {})))}):
            await self.client.post("/api/task/start", json={"task_type": "ban_hwx"})
            await task._manual_task
        self.assertEqual(task._job["status"], "failed")
        release = asyncio.Event()

        async def runner(_):
            await release.wait()
            return True, {}

        with patch.dict(task.TASK_MAP, {"ban_hwx": ("ban_hwx", runner)}):
            await self.client.post("/api/task/start", json={"task_type": "ban_hwx"})
            response = await self.client.post("/api/task/cancel")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(task._job["status"], "cancelled")

    async def test_removed_features_and_data_are_absent(self):
        for path in ("/api/bounty/list", "/api/steam/accounts/list"):
            self.assertEqual((await self.client.get(path)).status_code, 404)
        for name in ("steam_accounts.json", "bounty_data.json"):
            self.assertFalse(Path(config.BASE_DIR, "data", name).exists())

    async def test_changelog_reloads_after_file_change(self):
        target = self.directory / "CHANGELOG.json"
        target.write_text('[{"version":"test-one"}]', encoding="utf-8")
        with patch.object(system, "RESOURCE_ROOT", self.directory):
            self.assertEqual((await self.client.get("/api/system/changelog")).json()["data"][0]["version"], "test-one")
            target.write_text('[{"version":"test-two-longer"}]', encoding="utf-8")
            self.assertEqual((await self.client.get("/api/system/changelog")).json()["data"][0]["version"], "test-two-longer")

    async def test_corrupted_json_is_not_treated_as_empty_or_overwritten(self):
        target = self.directory / "data.json"
        target.write_text('{broken', encoding="utf-8")
        with self.assertRaises(ValueError):
            storage.read_json_list(str(target))
        self.assertEqual(target.read_text(), '{broken')

    async def test_txt_import_previews_correct_guild_and_requires_explicit_write(self):
        text = "\ufeffAlpha\r\nGamma\r\nGamma\r\n\r\n# comment\r\nBad Name\r\nDelta\r\n"
        before = (self.directory / "BN_Accounts.txt").read_text()
        preview = (await self.client.post("/api/accounts/bn/import-preview", json={"filename": "accounts.TXT", "content": text})).json()["data"]
        self.assertEqual(preview["group"], "bn")
        self.assertEqual(preview["accounts"], ["Alpha", "Gamma", "Delta"])
        self.assertEqual(preview["new_accounts"], ["Gamma", "Delta"])
        self.assertEqual(preview["duplicate_count"], 1)
        self.assertEqual(preview["invalid_lines"][0]["line"], 6)
        self.assertEqual((self.directory / "BN_Accounts.txt").read_text(), before)
        result = await self.client.post("/api/accounts/bn/batch-add", json={"accounts": preview["new_accounts"]})
        self.assertEqual(result.json()["data"]["added"], ["Gamma", "Delta"])
        self.assertEqual(config.BN_ACCOUNT_GROUPS[0][1], ["Alpha", "Beta", "Gamma", "Delta"])
        self.assertEqual(config.ACCOUNT_GROUPS[0][1], ["Alpha", "Beta"])

    async def test_txt_import_limits_type_and_destination(self):
        for group, filename, text, expected in (("bad", "names.txt", "Gamma", 400),
            ("hwx", "names.csv", "Gamma", 400), ("hwx", "names.txt", "x\n"*10001, 400),
            ("hwx", "names.txt", "\n".join(f"Player{i}" for i in range(1001)), 400)):
            response = await self.client.post(f"/api/accounts/{group}/import-preview", json={"filename": filename, "content": text})
            self.assertEqual(response.status_code, expected)

    async def test_txt_import_handles_empty_comments_and_unicode_lines(self):
        result = await self.client.post("/api/accounts/701/import-preview", json={"filename": "names.txt", "content": "\n# notes\n 玩家甲 \n玩家甲\n"})
        data = result.json()["data"]
        self.assertEqual(data["new_accounts"], ["玩家甲"])
        self.assertEqual(data["duplicate_count"], 1)
        self.assertEqual(data["ignored_count"], 2)

    async def test_changed_admin_password_invalidates_existing_session(self):
        with patch.dict(os.environ, {"PUBG_ADMIN_PASSWORD": "different-test-only-password"}):
            self.assertEqual((await self.client.post("/api/accounts/hwx/add", json={"account": "Gamma"})).status_code, 401)

    async def test_results_and_rank_baseline_survive_restart(self):
        path = str(self.directory / "results.sqlite3")
        with patch.object(results_store, "_path", path), patch.object(results_store, "_enabled", False):
            await results_store.restore_results()
            payload = {"rank_list": [{"account_name": "Alpha", "rank_point": "2200"}]}
            baseline = {"date": "2026-10-16", "first_rank_map": {"Alpha": 2200}}
            await results_store.persist_results({"rank_check_result_hwx": payload, "last_rank_result_hwx": baseline})
            cache.rank_result_cache.clear()
            cache.last_rank_cache.clear()
            await results_store.restore_results()
            self.assertEqual(cache.rank_result_cache.get("rank_check_result_hwx"), payload)
            self.assertEqual(cache.last_rank_cache.get("last_rank_result_hwx"), baseline)

    async def test_corrupted_result_store_does_not_overwrite_original(self):
        path = self.directory / "results.sqlite3"
        path.write_bytes(b"not a sqlite database")
        with patch.object(results_store, "_path", str(path)), patch.object(results_store, "_enabled", False):
            await results_store.restore_results()
            self.assertFalse(results_store._enabled)
        self.assertEqual(path.read_bytes(), b"not a sqlite database")

    async def test_application_lifespan_restores_storage_and_closes_session(self):
        from app.core import http
        with patch("app.main.load_config"), patch("app.main.initialize_ledger"), patch("app.main.start_expiry_loop"), patch("app.main.stop_expiry_loop"), patch("app.main.start_ledger_sync"), patch("app.main.stop_ledger_sync"), patch.object(results_store, "_path", str(self.directory / "lifecycle.sqlite3")), \
             patch.object(results_store, "_enabled", False), patch.dict(config.GLOBAL_CONFIG, {"scheduler": {"enable_auto_task": False}}):
            async with app.router.lifespan_context(app):
                self.assertTrue((self.directory / "lifecycle.sqlite3").exists())
                self.assertIsNotNone(http._session)
                self.assertEqual((await self.client.get("/health")).status_code, 200)
            self.assertIsNone(http._session)


if __name__ == "__main__":
    unittest.main()
