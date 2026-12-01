import asyncio
import base64
import io
import json
import secrets
import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

import httpx

from app.api import ledger
from app.core.desktop_access import DesktopAccess
from app.ledger.store import LedgerStore
from app.ledger.rules import CHINA, classify, schedule, local_time
from app.ledger.excel import read_workbook, build_export
from app.main import app


class LedgerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.now = datetime(2026, 10, 21, 12, tzinfo=CHINA).timestamp()
        self.store = LedgerStore(self.directory / "ledger.sqlite3", self.directory / "ledger.key", lambda: self.now)
        self.super_name = "root_" + secrets.token_hex(4)
        self.super_password = secrets.token_urlsafe(24)
        self.store.initialize(self.super_name, self.super_password)
        self.patch = patch.object(ledger, "_store", self.store)
        self.patch.start()
        ledger._attempts.clear()
        ledger._registrations.clear()
        self.clients = [httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") for _ in range(4)]
        self.a, self.b, self.super, self.guest = self.clients
        self.name_a = "user_a_" + secrets.token_hex(3)
        self.password_a = secrets.token_urlsafe(24)
        self.name_b = "user_b_" + secrets.token_hex(3)
        self.password_b = secrets.token_urlsafe(24)
        self.user_a = (await self.a.post("/api/ledger/register", json={"username": self.name_a, "password": self.password_a})).json()["data"]["user"]
        self.user_b = (await self.b.post("/api/ledger/register", json={"username": self.name_b, "password": self.password_b})).json()["data"]["user"]
        await self.super.post("/api/ledger/login", json={"username": self.super_name, "password": self.super_password})
        self.secret = "00" + secrets.token_urlsafe(24)

    async def asyncTearDown(self):
        for client in self.clients:
            await client.aclose()
        self.patch.stop()
        self.temp.cleanup()

    def record(self, suffix="one", **extra):
        return {"game_id": "Preview_" + suffix, "login_account": "login_" + suffix,
                "category": "训练组", **extra}

    async def create(self, client=None, **extra):
        response = await (client or self.a).post("/api/ledger/records", json=self.record(**extra))
        self.assertEqual(response.status_code, 200)
        return response.json()["data"]

    async def test_user_registration_is_not_super_and_unauthenticated_access_is_denied(self):
        self.assertFalse(self.user_a["is_super"])
        self.assertEqual((await self.guest.get("/api/ledger/records")).status_code, 401)
        self.assertEqual((await self.a.get("/api/ledger/users")).status_code, 403)
        attempt = await self.guest.post("/api/ledger/register", json={"username": "someone", "password": self.secret, "is_super": True})
        self.assertEqual(attempt.status_code, 422)
        bad = await self.guest.post("/api/ledger/register", json={"username": self.super_name, "password": self.secret})
        self.assertEqual(bad.status_code, 409)

    async def test_desktop_grant_is_origin_bound_and_single_use(self):
        local = DesktopAccess("https://test")
        local.owner = self.store.desktop_owner()
        grant = local.launch_url().split("#", 1)[1]
        with patch.object(app.state, "desktop_access", local, create=True):
            self.assertFalse((await self.super.get("/api/auth/session")).json()["data"]["authenticated"])
            self.assertEqual((await self.super.get("/api/ledger/records")).status_code, 401)
            exchange = "/api/auth/desktop-grant"
            denied = await self.guest.post(exchange, headers={"Origin": "https://elsewhere"}, json={"grant": grant})
            self.assertEqual(denied.status_code, 403)
            headers = {"Origin": "https://test"}
            allowed = await self.guest.post(exchange, headers=headers, json={"grant": grant})
            self.assertEqual(allowed.status_code, 200)
            self.assertEqual(len(allowed.headers.get_list("set-cookie")), 2)
            self.assertTrue((await self.guest.get("/api/auth/session")).json()["data"]["authenticated"])
            self.assertEqual((await self.guest.get("/api/ledger/session")).json()["data"]["user"], local.owner)
            self.assertEqual((await self.guest.get("/api/ledger/records")).status_code, 200)
            replay = await self.a.post(exchange, headers=headers, json={"grant": grant})
            self.assertEqual(replay.status_code, 401)
            self.assertEqual((await self.a.get("/api/ledger/records")).status_code, 401)
            self.guest.cookies.delete(local.ledger_cookie)
            self.assertEqual((await self.guest.get("/api/ledger/records")).status_code, 401)
            self.assertTrue((await self.guest.get("/api/auth/session")).json()["data"]["authenticated"])

    async def test_owner_scope_is_enforced_for_every_record_operation(self):
        row = await self.create()
        other_rows = (await self.b.get("/api/ledger/records")).json()["data"]
        self.assertEqual(other_rows["total"], 0)
        self.assertEqual((await self.b.get("/api/ledger/records", params={"owner_id": self.user_a["id"]})).status_code, 403)
        self.assertEqual((await self.b.get(f"/api/ledger/records/{row['id']}")).status_code, 404)
        operations = [("GET", "history", None), ("POST", "ban", {"start_at": local_time(self.now), "days": 3, "version": 1}),
                      ("POST", "trash", {"version": 1}), ("POST", "restore", {"version": 1})]
        for method, action, body in operations:
            response = await self.b.request(method, f"/api/ledger/records/{row['id']}/{action}", json=body)
            self.assertEqual(response.status_code, 404)
        body = self.record(version=1)
        self.assertEqual((await self.b.put(f"/api/ledger/records/{row['id']}", json=body)).status_code, 404)
        self.assertEqual((await self.b.post("/api/ledger/export", json={"owner_id": self.user_a["id"]})).status_code, 403)
        self.assertEqual((await self.a.post("/api/ledger/records", json={**body, "owner_id": self.user_b["id"]})).status_code, 422)

    async def test_superadmin_reads_all_users_but_does_not_overwrite_other_owners(self):
        row = await self.create()
        await self.create(self.b)
        listing = (await self.super.get("/api/ledger/records")).json()["data"]
        self.assertEqual(listing["total"], 2)
        self.assertTrue(all(not item["can_edit"] for item in listing["rows"]))
        self.assertEqual((await self.super.get(f"/api/ledger/records/{row['id']}")).json()["data"]["game_id"], row["game_id"])
        filtered = (await self.super.get("/api/ledger/records", params={"owner_id": self.user_a["id"]})).json()["data"]
        self.assertEqual(filtered["total"], 1)
        self.assertEqual((await self.super.post(f"/api/ledger/records/{row['id']}/trash", json={"version": 1})).status_code, 404)
        self.assertEqual(len((await self.super.get("/api/ledger/users")).json()["data"]), 3)

    async def test_legacy_record_password_is_hidden_and_new_writes_rejected(self):
        row = await self.create()
        self.assertNotIn("password", row)
        with self.store.connection(True) as conn:
            payload = conn.execute("SELECT payload FROM ledger_accounts WHERE id=?", (row["id"],)).fetchone()[0]
            legacy = {**self.store.decrypt(payload), "password": self.secret}
            conn.execute("UPDATE ledger_accounts SET payload=? WHERE id=?", (self.store.encrypt(legacy), row["id"]))
        response = await self.a.get("/api/ledger/records")
        self.assertNotIn(self.secret, response.text)
        record = await self.a.get(f"/api/ledger/records/{row['id']}")
        self.assertNotIn(self.secret, record.text)
        self.assertIn((await self.a.post(f"/api/ledger/records/{row['id']}/reveal")).status_code, (404, 405))
        rejected = await self.a.post("/api/ledger/records", json={**self.record("two"), "password": self.secret})
        self.assertEqual(rejected.status_code, 422)
        self.assertNotIn(self.secret, rejected.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        history = await self.a.get(f"/api/ledger/records/{row['id']}/history")
        self.assertNotIn(self.secret, history.text)
        with self.store.connection() as conn:
            account = conn.execute("SELECT payload FROM ledger_accounts").fetchone()[0]
            digest = conn.execute("SELECT password_hash FROM ledger_users WHERE id=?", (self.user_a["id"],)).fetchone()[0]
        self.assertNotIn(self.secret, account)
        self.assertNotIn(self.password_a, digest)
        for p in self.directory.glob("ledger.sqlite3*"):
            self.assertNotIn(self.secret.encode(), p.read_bytes())

    async def test_expiry_is_exact_and_only_emits_one_history_event(self):
        row = await self.create(source_status="3天")
        result = await self.a.post(f"/api/ledger/records/{row['id']}/ban", json={"start_at": local_time(self.now), "days": 3, "version": 1})
        current = result.json()["data"]
        self.assertEqual(current["ban_until"], self.now + 3 * 86400)
        self.now += 3 * 86400 - 1
        await self.a.post("/api/ledger/login", json={"username": self.name_a, "password": self.password_a})
        self.assertEqual((await self.a.get("/api/ledger/records")).json()["data"]["rows"][0]["current_status"], "temp")
        self.now += 1
        self.store.expire()
        self.store.expire()
        with self.store.connection() as conn:
            state = conn.execute("SELECT source_status,current_status FROM ledger_accounts WHERE id=?", (row["id"],)).fetchone()
            events = conn.execute("SELECT COUNT(*) FROM ledger_history WHERE action='到期恢复正常'").fetchone()[0]
        self.assertEqual(tuple(state), ("正常", "normal"))
        self.assertEqual(events, 1)

    async def test_relogging_ban_preserves_history_and_uses_latest_deadline(self):
        row = await self.create()
        result = (await self.a.post(f"/api/ledger/records/{row['id']}/ban", json={"start_at": local_time(self.now), "days": 1, "version": 1})).json()["data"]
        result = (await self.a.post(f"/api/ledger/records/{row['id']}/ban", json={"start_at": local_time(self.now), "days": 7, "version": result["version"]})).json()["data"]
        self.assertEqual(result["ban_until"], self.now + 7 * 86400)
        history = (await self.a.get(f"/api/ledger/records/{row['id']}/history")).json()["data"]
        self.assertIn("重新登记封禁", [item["action"] for item in history])

    async def test_editing_metadata_keeps_login_identifier_and_countdown(self):
        row = await self.create()
        banned = (await self.a.post(f"/api/ledger/records/{row['id']}/ban", json={"start_at": local_time(self.now), "days": 3, "version": 1})).json()["data"]
        edited = await self.a.put(f"/api/ledger/records/{row['id']}", json={"game_id": row["game_id"], "notes": "更新备注", "version": banned["version"]})
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.json()["data"]["ban_until"], banned["ban_until"])
        updated = (await self.a.get(f"/api/ledger/records/{row['id']}")).json()["data"]
        self.assertEqual(updated["login_account"], row["login_account"])

    async def test_stale_updates_and_same_owner_duplicates_are_rejected(self):
        row = await self.create()
        body = self.record(notes="first", version=1)
        self.assertEqual((await self.a.put(f"/api/ledger/records/{row['id']}", json=body)).status_code, 200)
        self.assertEqual((await self.a.put(f"/api/ledger/records/{row['id']}", json=body)).status_code, 409)
        self.assertEqual((await self.a.post("/api/ledger/records", json=self.record())).status_code, 409)
        self.assertEqual((await self.b.post("/api/ledger/records", json=self.record())).status_code, 200)

    async def test_manual_status_create_edit_clear_and_keep_official(self):
        row = await self.create(source_status="")
        self.store.save_official(row["id"], row["game_id"], {"status": "normal"})
        url = f"/api/ledger/records/{row['id']}/manual-status"
        body = {"version": row["version"], "source_status": "训练号"}
        self.assertEqual((await self.super.patch(url, json=body)).status_code, 404)
        added = (await self.a.patch(url, json=body)).json()["data"]
        self.assertEqual(added["source_status"], "训练号")
        edited = (await self.a.patch(url, json={
            "version": added["version"], "source_status": "临时封禁",
            "ban_start": local_time(self.now), "ban_days": 0.5,
        })).json()["data"]
        self.assertEqual(edited["current_status"], "temp")
        self.assertEqual(edited["ban_until"], self.now + 43200)
        removed = (await self.a.patch(url, json={"version": edited["version"]})).json()["data"]
        self.assertEqual(removed["source_status"], "")
        self.assertIsNone(removed["ban_until"])
        self.assertEqual(removed["official"]["status"], "normal")
        self.assertEqual((await self.a.patch(url, json=body)).status_code, 409)

    async def test_desktop_account_status_options_and_official_fields(self):
        local = DesktopAccess("https://test")
        local.owner = self.user_a
        self.store.manual_expiry = False
        row = await self.create(rank="旧手填段位", level="旧手填等级", source_status="永久", management_status="原有状态")
        self.store.save_official(row["id"], row["game_id"], {"status": "normal", "rank_tier": "黄金", "survival_level": "80"})
        with patch.object(app.state, "desktop_access", local, create=True):
            await self.guest.post("/api/auth/desktop-grant", headers={"Origin": "https://test"},
                                  json={"grant": local.launch_url().split("#", 1)[1]})
            listing = (await self.guest.get("/api/ledger/records")).json()["data"]
            original = listing["account_status_options"]
            self.assertIn("原有状态", original)
            item = listing["rows"][0]
            self.assertEqual((item["rank"], item["level"], item["official"]["status"]), ("黄金", "80", "normal"))
            endpoint = f"/api/ledger/records/{row['id']}"
            rejected = await self.guest.put(endpoint, json={"game_id": row["game_id"], "rank": "手填", "version": row["version"]})
            self.assertEqual(rejected.status_code, 400)
            self.assertEqual((await self.guest.patch(endpoint + "/manual-status", json={"version": row["version"]})).status_code, 404)
            options = [{"original": label, "label": "替换状态" if label == "原有状态" else label} for label in original]
            options_api = "/api/ledger/account-status-options"
            self.assertEqual((await self.guest.put(options_api, json={"original": original, "options": options})).status_code, 200)
            renamed = (await self.guest.get(endpoint)).json()["data"]
            self.assertEqual(renamed["management_status"], "替换状态")
            selection = {"version": renamed["version"], "management_status": "未配置"}
            self.assertEqual((await self.guest.patch(endpoint + "/account-status", json=selection)).status_code, 400)
            original = [entry["label"] for entry in options]
            options = [{"original": label, "label": label} for label in original if label != "替换状态"]
            self.assertEqual((await self.guest.put(options_api, json={"original": original, "options": options})).status_code, 200)
            record = (await self.guest.get(endpoint)).json()["data"]
            self.assertEqual(record["management_status"], "")
            selection = {"version": record["version"], "management_status": "自用"}
            self.assertEqual((await self.guest.patch(endpoint + "/account-status", json=selection)).status_code, 200)
            self.assertEqual((await self.guest.get(endpoint)).json()["data"]["official"]["status"], "normal")

    async def test_roster_preview_deduplicates_ids_and_feeds_group_rank_view(self):
        existing = await self.create()
        response = await self.a.post("/api/ledger/roster-preview", json={
            "category": "第二组", "content": "preview_ONE\nNew_Group\nBad ID\nNew_Group",
        })
        preview = response.json()["data"]
        self.assertEqual((preview["new_count"], preview["duplicate_count"], preview["invalid_count"]), (1, 2, 1))
        self.assertFalse(self.store.sync_targets(self.user_a, category="第二组"))
        acceptance = {"preview_id": preview["preview_id"]}
        self.assertEqual((await self.a.post("/api/ledger/import-confirm", json=acceptance)).status_code, 400)
        result = await self.a.post("/api/ledger/import-confirm", json={**acceptance, "skip_invalid": True})
        self.assertEqual(result.json()["data"]["added"], 1)
        new, = self.store.sync_targets(self.user_a, category="第二组")
        self.assertEqual(new["game_id"], "New_Group")
        self.store.save_official(existing["id"], existing["game_id"], {"rank_point": 1000})
        self.store.save_official(new["id"], new["game_id"], {"rank_point": 3000})
        ranked = (await self.a.post("/api/ledger/search", json={"sort": "rank"})).json()["data"]["rows"]
        self.assertEqual([row["game_id"] for row in ranked], [new["game_id"], existing["game_id"]])

    async def test_asset_metadata_is_private_filterable_and_round_trips(self):
        row = await self.create()
        await self.create(suffix="two", management_status="自用")
        await self.create(client=self.b, suffix="three", management_status="借出")
        url = f"/api/ledger/records/{row['id']}/metadata"
        self.store.save_official(row["id"], row["game_id"], {"status": "permanent"})
        body = {"version": row["version"], "asset_notes": "头盔\n皮肤套装", "management_status": " 待出售 "}
        self.assertEqual((await self.super.patch(url, json=body)).status_code, 404)
        self.assertEqual((await self.b.patch(url, json=body)).status_code, 404)
        saved = (await self.a.patch(url, json=body)).json()["data"]
        self.assertEqual(saved["management_status"], "待出售")
        self.assertEqual(saved["official"]["status"], "permanent")
        self.assertEqual(saved["current_status"], row["current_status"])
        self.assertNotIn("password", saved)
        self.assertEqual((await self.a.patch(url, json=body)).status_code, 409)
        view = (await self.a.post("/api/ledger/search", json={"management_status": "待出售"})).json()["data"]
        self.assertEqual([record["id"] for record in view["rows"]], [row["id"]])
        self.assertNotIn("借出", view["management_statuses"])
        with self.store.connection() as conn:
            raw = conn.execute("SELECT payload FROM ledger_accounts WHERE id=?", (row["id"],)).fetchone()[0]
            self.assertNotIn("皮肤套装", raw)
        workbook = await self.a.post("/api/ledger/export", json={"management_status": "待出售"})
        exported, errors = read_workbook(workbook.content)
        self.assertFalse(errors)
        self.assertEqual([(item["asset_notes"], item["management_status"]) for item in exported],
                         [(body["asset_notes"], "待出售")])

    async def test_trash_restore_and_duplicate_restore_conflict(self):
        row = await self.create()
        self.assertEqual((await self.a.post(f"/api/ledger/records/{row['id']}/trash", json={"version": 1})).status_code, 200)
        self.assertEqual((await self.a.get("/api/ledger/records")).json()["data"]["total"], 0)
        trash = (await self.a.get("/api/ledger/records", params={"trash": True})).json()["data"]["rows"][0]
        await self.create()
        self.assertEqual((await self.a.post(f"/api/ledger/records/{row['id']}/restore", json={"version": trash["version"]})).status_code, 409)

    async def test_password_change_revokes_all_sessions_and_does_not_reset_on_restart(self):
        await self.guest.post("/api/ledger/login", json={"username": self.name_a, "password": self.password_a})
        new = secrets.token_urlsafe(24)
        changed = await self.a.post("/api/ledger/password", json={"current_password": self.password_a, "new_password": new})
        self.assertEqual(changed.status_code, 200)
        self.assertEqual((await self.guest.get("/api/ledger/records")).status_code, 401)
        self.assertEqual((await self.a.get("/api/ledger/records")).status_code, 401)
        self.assertEqual((await self.a.post("/api/ledger/login", json={"username": self.name_a, "password": new})).status_code, 200)
        self.store.initialize(self.super_name, self.super_password)
        self.assertEqual((await self.a.get("/api/ledger/records")).status_code, 200)

    async def test_cookie_security_and_session_expiry(self):
        response = await self.guest.post("/api/ledger/login", json={"username": self.name_a, "password": self.password_a})
        cookie = response.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("secure", cookie)
        self.assertIn("samesite=strict", cookie)
        self.assertIn("path=/api/ledger", cookie)
        self.now += 8 * 3600
        self.assertEqual((await self.guest.get("/api/ledger/records")).status_code, 401)

    async def test_rate_limit_and_origin_check(self):
        response = await self.guest.post("/api/ledger/login", json={"username": self.name_a, "password": self.password_a}, headers={"Origin": "https://other.invalid"})
        self.assertEqual(response.status_code, 403)
        for _ in range(5):
            self.assertEqual((await self.guest.post("/api/ledger/login", json={"username": self.name_a, "password": self.secret})).status_code, 401)
        self.assertEqual((await self.guest.post("/api/ledger/login", json={"username": self.name_a, "password": self.secret})).status_code, 429)

    async def test_reference_statuses_and_permanent_deadlines(self):
        expected = {"正常": "normal", "上架": "normal", "数据号": "data", "已卖": "sold", "永久": "permanent", "24": "pending", "3天号": "pending", "举报秒踢号": "pending", "自定义": "unclassified"}
        for source, state in expected.items():
            self.assertEqual(classify(source), state)
        self.assertEqual(schedule("永久", None, None, self.now)[0], "permanent")
        self.assertEqual(schedule("正常", self.now, 36500, self.now)[0], "permanent")
        row = await self.create(source_status="永久")
        self.assertIsNone(row["ban_until"])

    def workbook(self, extra_rows=None):
        row = {**self.record(), "ban_start": "", "ban_days": None, "source_status": "正常", "current_status": "normal", "owner_name": self.name_a}
        return build_export([row, *(extra_rows or [])], self.now)

    async def test_excel_preview_is_scoped_confirmed_and_deduplicated(self):
        data = self.workbook()
        request = {"filename": "names.xlsx", "content": base64.b64encode(data).decode()}
        response = await self.a.post("/api/ledger/import-preview", json=request)
        self.assertEqual(response.status_code, 200)
        preview = response.json()["data"]
        self.assertNotIn(self.secret, response.text)
        self.assertEqual((await self.a.get("/api/ledger/records")).json()["data"]["total"], 0)
        self.assertEqual((await self.b.post("/api/ledger/import-confirm", json={"preview_id": preview["preview_id"]})).status_code, 410)
        self.assertEqual((await self.a.post("/api/ledger/import-confirm", json={"preview_id": preview["preview_id"]})).json()["data"]["added"], 1)
        self.assertEqual((await self.a.post("/api/ledger/import-confirm", json={"preview_id": preview["preview_id"]})).status_code, 409)
        again = (await self.a.post("/api/ledger/import-preview", json=request)).json()["data"]
        self.assertEqual((again["new_count"], again["duplicate_count"]), (0, 1))
        row = (await self.a.get("/api/ledger/records")).json()["data"]["rows"][0]
        self.assertEqual((await self.a.get(f"/api/ledger/records/{row['id']}")).json()["data"]["login_account"], row["login_account"])

    async def test_excel_invalid_rows_need_explicit_confirmation_and_preview_expires(self):
        good = self.record()
        token = self.store.save_preview(self.user_a, [good], [{"row": 2, "reason": "格式错误"}], 0)["preview_id"]
        self.assertEqual((await self.a.post("/api/ledger/import-confirm", json={"preview_id": token})).status_code, 400)
        self.assertEqual((await self.a.post("/api/ledger/import-confirm", json={"preview_id": token, "skip_invalid": True})).status_code, 200)
        expired = self.store.save_preview(self.user_a, [], [], 0)["preview_id"]
        self.now += 901
        self.assertEqual((await self.a.post("/api/ledger/import-confirm", json={"preview_id": expired})).status_code, 410)

    async def test_export_is_private_and_has_no_credential_mode(self):
        row = await self.create()
        masked = await self.a.post("/api/ledger/export", json={})
        self.assertEqual(masked.status_code, 200)
        parsed, errors = read_workbook(masked.content)
        self.assertNotIn("password", parsed[0])
        self.assertEqual((await self.a.post("/api/ledger/export", json={"include_passwords": True})).status_code, 422)
        self.assertEqual((await self.b.post("/api/ledger/export", json={})).status_code, 200)
        self.assertEqual(read_workbook((await self.b.post("/api/ledger/export", json={})).content)[0], [])

    async def test_database_and_key_restore_and_missing_key_protection(self):
        row = await self.create()
        backup = self.directory / "backup.sqlite3"
        self.store.backup(backup)
        restored = LedgerStore(backup, self.directory / "ledger.key", lambda: self.now)
        self.assertTrue(restored.initialize())
        self.assertEqual(restored.get_record(self.user_a, row["id"])["login_account"], row["login_account"])
        with self.assertRaises(ValueError):
            LedgerStore(backup, self.directory / "missing.key").initialize()
        self.assertFalse((self.directory / "missing.key").exists())

    async def test_search_and_default_fifty_record_pages(self):
        for i in range(53):
            self.store.create_record(self.user_a, self.record(str(i)))
        listing = (await self.a.get("/api/ledger/records")).json()["data"]
        self.assertEqual((len(listing["rows"]), listing["page_size"], listing["pages"]), (50, 50, 2))
        self.assertEqual(len((await self.a.get("/api/ledger/records?page=2")).json()["data"]["rows"]), 3)
        self.assertEqual((await self.a.post("/api/ledger/search", json={"q": "login_12"})).json()["data"]["total"], 1)

    async def test_validation_never_reflects_credential_payload(self):
        response = await self.a.post('/api/ledger/records', json={**self.record(), 'category': 'x' * 49})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(self.secret, response.text)
        too_big = await self.a.post('/api/ledger/records', content=b'{}', headers={'content-length': '7200001'})
        self.assertEqual(too_big.status_code, 413)
        self.assertEqual(too_big.headers['cache-control'], 'no-store')
        async def chunked():
            yield b'x' * 4_000_000
            yield b'x' * 3_300_000
        response = await self.a.post('/api/ledger/records', content=chunked(), headers={'content-type': 'application/json'})
        self.assertEqual(response.status_code, 413)

    async def test_excel_formula_macro_and_untrusted_owner_handling(self):
        original = self.workbook()
        def changed(transform, macro=False):
            buffer = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(buffer, 'w') as target:
                for item in source.infolist():
                    data = source.read(item.filename)
                    if item.filename == 'xl/worksheets/sheet1.xml':
                        root = ET.fromstring(data)
                        transform(root)
                        data = ET.tostring(root)
                    target.writestr(item.filename, data)
                if macro:
                    target.writestr('xl/vbaProject.bin', b'not-executed')
            return buffer.getvalue()
        ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
        def formula(root, ref):
            cell = root.find(f'.//{ns}c[@r="{ref}"]')
            cell.clear()
            cell.set('r', ref)
            ET.SubElement(cell, ns+'f').text = '1+1'
        computed = changed(lambda root: formula(root, 'S2'))
        self.assertEqual(len(read_workbook(computed)[0]), 1)
        credentials = changed(lambda root: formula(root, 'D2'))
        rows, errors = read_workbook(credentials)
        self.assertEqual(len(rows), 0)
        self.assertEqual(len(errors), 1)
        self.assertNotIn(self.secret, json.dumps(errors))
        def add_legacy_password(root):
            for row_number, value in ((1, "密码"), (2, self.secret)):
                row = root.find(f'.//{ns}row[@r="{row_number}"]')
                cell = ET.SubElement(row, ns + 'c', {"r": f"AA{row_number}", "t": "inlineStr"})
                ET.SubElement(ET.SubElement(cell, ns + 'is'), ns + 't').text = value
        parsed, errors = read_workbook(changed(add_legacy_password))
        self.assertFalse(errors)
        self.assertEqual(len(parsed), 1)
        self.assertNotIn(self.secret, json.dumps(parsed))
        with self.assertRaises(ValueError):
            read_workbook(changed(lambda root: None, macro=True))
        with self.assertRaises(ValueError):
            read_workbook(b'not an xlsx')
        row = await self.create()
        exported = (await self.a.post('/api/ledger/export', json={})).content
        preview = (await self.b.post('/api/ledger/import-preview', json={'filename': 'export.xlsx', 'content': base64.b64encode(exported).decode()})).json()['data']
        await self.b.post('/api/ledger/import-confirm', json={'preview_id': preview['preview_id']})
        owned = (await self.b.get('/api/ledger/records')).json()['data']['rows'][0]
        self.assertEqual(owned['owner_id'], self.user_b['id'])

    async def test_template_download_is_authenticated_and_template_is_parseable(self):
        self.assertEqual((await self.guest.get('/api/ledger/template')).status_code, 401)
        response = await self.a.get('/api/ledger/template')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(read_workbook(response.content), ([], []))

    async def test_numeric_bootstrap_password_is_rejected_before_leading_zero_loss(self):
        import os
        (self.directory/'ledger.yaml').write_text('superadmin_username: bootstrap_demo\nsuperadmin_password: 1234567\n',encoding='utf-8')
        with patch.object(ledger.config,'CONFIG_DIR',str(self.directory)),patch.dict(os.environ,{'LEDGER_SUPERADMIN_PASSWORD':''}):
            with self.assertRaises(ValueError):
                await ledger.initialize_ledger()
