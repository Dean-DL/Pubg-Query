"""SQLite transactions, ownership checks and encrypted account credentials."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager, closing

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from .rules import parse_start, local_time, schedule, STATUS_LABELS
from .schemas import RecordInput
from .security import username_pair, password_hash, password_matches, token_hash, load_key

SESSION_SECONDS = 8 * 3600
DEFAULT_ACCOUNT_STATUSES = ("自用", "闲置", "借出", "待出售", "已出售")
LEGACY_SECRET_FIELDS = frozenset(("password", "secondary_password", "email_password", "unlock_code"))
PAYLOAD_FIELDS = ("login_account", "rank", "level", "equipment", "asset_notes", "notes", "steam_id", "phone", "email", "email_url")
OFFICIAL_COLUMNS = "o.payload AS official_payload,o.updated AS official_updated,o.attempted AS official_attempted,o.error AS official_error"
OFFICIAL_JOIN = " LEFT JOIN ledger_official o ON o.record_id=a.id"
OFFICIAL_CASE = "CASE WHEN o.record_id IS NULL THEN 'unsynced' WHEN COALESCE(json_extract(o.payload,'$.ban_ok'),0)=0 THEN 'unknown' ELSE COALESCE(json_extract(o.payload,'$.status'),'unknown') END"


class LedgerStore:
    def __init__(self, path, key_path, clock=time.time, *, manual_expiry=True):
        self.path, self.key_path, self.clock = str(path), str(key_path), clock
        self.cipher = None
        self.key = None
        self.dummy = password_hash(secrets.token_urlsafe(32))
        self.manual_expiry = manual_expiry

    @contextmanager
    def connection(self, write=False):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=FULL")
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self, super_username=None, super_password=None):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            if conn.execute("PRAGMA user_version").fetchone()[0] > 3:
                raise ValueError("台账数据库版本高于当前程序，请使用对应版本程序")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS ledger_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS ledger_users(
                    id INTEGER PRIMARY KEY, username TEXT NOT NULL, username_key TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL, is_super INTEGER NOT NULL DEFAULT 0,
                    auth_version INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS ledger_sessions(
                    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES ledger_users(id),
                    auth_version INTEGER NOT NULL, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS ledger_accounts(
                    id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES ledger_users(id),
                    identity_hash TEXT NOT NULL, game_id TEXT NOT NULL, category TEXT NOT NULL,
                    source_status TEXT NOT NULL, current_status TEXT NOT NULL,
                    ban_start REAL, ban_days REAL, ban_until REAL, payload TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL, updated REAL NOT NULL, deleted REAL);
                CREATE UNIQUE INDEX IF NOT EXISTS ledger_live_identity ON ledger_accounts(owner_id,identity_hash) WHERE deleted IS NULL;
                CREATE INDEX IF NOT EXISTS ledger_owner_status ON ledger_accounts(owner_id,deleted,current_status);
                CREATE INDEX IF NOT EXISTS ledger_expiry ON ledger_accounts(ban_until) WHERE current_status='temp';
                CREATE TABLE IF NOT EXISTS ledger_history(
                    id INTEGER PRIMARY KEY, record_id INTEGER NOT NULL REFERENCES ledger_accounts(id),
                    owner_id INTEGER NOT NULL REFERENCES ledger_users(id), actor_id INTEGER REFERENCES ledger_users(id),
                    action TEXT NOT NULL, detail TEXT NOT NULL, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS ledger_previews(
                    id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES ledger_users(id),
                    payload TEXT NOT NULL, expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS ledger_official(
                    record_id INTEGER PRIMARY KEY REFERENCES ledger_accounts(id),
                    game_id TEXT NOT NULL,payload TEXT NOT NULL DEFAULT '{}',
                    updated REAL,attempted REAL NOT NULL,error TEXT NOT NULL DEFAULT '');
            """)
            has_records = bool(conn.execute("SELECT 1 FROM ledger_accounts LIMIT 1").fetchone())
            self.key = load_key(self.key_path, has_records)
            self.cipher = Fernet(self.key)
            fingerprint = hashlib.sha256(self.key).hexdigest()
            old = conn.execute("SELECT value FROM ledger_settings WHERE key='key_fingerprint'").fetchone()
            if old and not hmac.compare_digest(old[0], fingerprint):
                raise ValueError("台账加密密钥不匹配，请恢复原密钥；未改写账号数据")
            conn.execute("INSERT OR IGNORE INTO ledger_settings VALUES('key_fingerprint',?)", (fingerprint,))
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(ledger_accounts)")}
            if "management_status" not in columns:
                conn.execute("ALTER TABLE ledger_accounts ADD COLUMN management_status TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS ledger_owner_management_status ON ledger_accounts(owner_id,deleted,management_status)")
            conn.execute("PRAGMA user_version=3")
        if super_username and super_password:
            display, key = username_pair(super_username)
            if not 6 <= len(super_password) <= 128:
                raise ValueError("超级管理员初始密码长度应为6至128个字符")
            with self.connection(True) as conn:
                existing = conn.execute("SELECT is_super FROM ledger_users WHERE username_key=?", (key,)).fetchone()
                if existing and not existing[0]:
                    raise ValueError("超级管理员用户名已被普通用户占用，停止自动提权")
                if not existing:
                    conn.execute("INSERT INTO ledger_users(username,username_key,password_hash,is_super,created) VALUES(?,?,?,1,?)",
                                 (display, key, password_hash(super_password), self.clock()))
        with self.connection() as conn:
            return bool(conn.execute("SELECT 1 FROM ledger_users WHERE is_super=1").fetchone())

    def encrypt(self, value):
        return self.cipher.encrypt(json.dumps(value, ensure_ascii=False).encode()).decode()

    def decrypt(self, value):
        try:
            return json.loads(self.cipher.decrypt(value.encode()))
        except (InvalidToken, ValueError, TypeError):
            raise HTTPException(503, "台账凭据无法解密，请检查加密密钥及备份")

    def identity(self, record):
        identity = (record["login_account"] or record["game_id"]).strip().casefold()
        return hmac.new(self.key, identity.encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def public_user(row):
        return {"id": row["id"], "username": row["username"], "is_super": bool(row["is_super"])}

    def desktop_owner(self):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM ledger_users WHERE is_super=1 ORDER BY id LIMIT 1").fetchone()
            return self.public_user(row) if row else None

    def register(self, username, password):
        display, key = username_pair(username)
        digest = password_hash(password)
        try:
            with self.connection(True) as conn:
                conn.execute("INSERT INTO ledger_users(username,username_key,password_hash,created) VALUES(?,?,?,?)",
                             (display, key, digest, self.clock()))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "用户名已存在")
        return self.login(username, password)

    def login(self, username, password):
        try:
            _, key = username_pair(username)
        except ValueError:
            key = ""
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM ledger_users WHERE username_key=?", (key,)).fetchone()
        if not password_matches(password, row["password_hash"] if row else self.dummy) or not row:
            raise HTTPException(401, "用户名或密码不正确")
        token = secrets.token_urlsafe(32)
        with self.connection(True) as conn:
            conn.execute("DELETE FROM ledger_sessions WHERE expires<=?", (self.clock(),))
            conn.execute("INSERT INTO ledger_sessions VALUES(?,?,?,?)",
                         (token_hash(token), row["id"], row["auth_version"], self.clock() + SESSION_SECONDS))
        return self.public_user(row), token

    def session(self, token):
        if not token or len(token) > 100:
            return None
        with self.connection() as conn:
            row = conn.execute("""SELECT u.* FROM ledger_users u JOIN ledger_sessions s ON u.id=s.user_id
                WHERE s.token_hash=? AND s.expires>? AND s.auth_version=u.auth_version""", (token_hash(token), self.clock())).fetchone()
        return self.public_user(row) if row else None

    def logout(self, token):
        with self.connection(True) as conn:
            conn.execute("DELETE FROM ledger_sessions WHERE token_hash=?", (token_hash(token or ""),))

    def change_password(self, user, current, new):
        with self.connection() as conn:
            old = conn.execute("SELECT password_hash FROM ledger_users WHERE id=?", (user["id"],)).fetchone()[0]
        if not password_matches(current, old):
            raise HTTPException(403, "原密码不正确")
        if current == new:
            raise HTTPException(400, "新密码不能与原密码相同")
        digest = password_hash(new)
        with self.connection(True) as conn:
            # A second tab changing the password must not overwrite the first change.
            changed = conn.execute("UPDATE ledger_users SET password_hash=?,auth_version=auth_version+1 WHERE id=? AND password_hash=?",
                                   (digest, user["id"], old)).rowcount
            if not changed:
                raise HTTPException(409, "密码已变更，请重新登录")
            conn.execute("DELETE FROM ledger_sessions WHERE user_id=?", (user["id"],))

    def _event(self, conn, row, action, actor=None, detail=None):
        conn.execute("INSERT INTO ledger_history(record_id,owner_id,actor_id,action,detail,created) VALUES(?,?,?,?,?,?)",
                     (row["id"], row["owner_id"], actor, action, json.dumps(detail or {}, ensure_ascii=False), self.clock()))

    def _expire(self, conn):
        if not self.manual_expiry:
            return
        now = self.clock()
        rows = conn.execute("SELECT id,owner_id,ban_until FROM ledger_accounts WHERE current_status='temp' AND ban_until<=?", (now,)).fetchall()
        for row in rows:
            conn.execute("""UPDATE ledger_accounts SET source_status='正常',current_status='normal',ban_start=NULL,
                ban_days=NULL,ban_until=NULL,version=version+1,updated=? WHERE id=?""", (now, row["id"]))
            self._event(conn, row, "到期恢复正常", detail={"预计解封时间": local_time(row["ban_until"])})
        conn.execute("DELETE FROM ledger_previews WHERE expires<=?", (now,))

    def expire(self):
        with self.connection(True) as conn:
            self._expire(conn)

    def _prepare(self, data):
        record = RecordInput.model_validate(data).model_dump()
        start = parse_start(record["ban_start"])
        state, start, days, until = schedule(record["source_status"], start, record["ban_days"], self.clock())
        if state == "normal" and record["ban_start"]:
            record["source_status"] = "正常"
        if state == "permanent":
            record["source_status"] = "永久"
        return record, state, start, days, until

    def _insert(self, conn, owner, data):
        record, state, start, days, until = self._prepare(data)
        now = self.clock()
        cursor = conn.execute("""INSERT INTO ledger_accounts(owner_id,identity_hash,game_id,category,source_status,current_status,
            ban_start,ban_days,ban_until,payload,created,updated,management_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (owner, self.identity(record), record["game_id"], record["category"], record["source_status"], state,
             start, days, until, self.encrypt({key: record[key] for key in PAYLOAD_FIELDS}), now, now, record["management_status"]))
        row = {"id": cursor.lastrowid, "owner_id": owner}
        self._event(conn, row, "新增账号", owner, {"状态": STATUS_LABELS[state]})
        if until or state == "permanent":
            self._event(conn, row, "登记封禁", owner, {"开始时间": local_time(start), "天数": days, "预计解封": local_time(until) or "永久"})
        return cursor.lastrowid

    def _find(self, conn, user, record_id, write=False):
        where, params = "a.id=?", [record_id]
        if write or not user["is_super"]:
            where += " AND a.owner_id=?"
            params.append(user["id"])
        row = conn.execute(f"SELECT a.*,u.username AS owner_name,{OFFICIAL_COLUMNS} FROM ledger_accounts a JOIN ledger_users u ON u.id=a.owner_id {OFFICIAL_JOIN} WHERE {where}", params).fetchone()
        if row is None:
            raise HTTPException(404, "账号记录不存在或无权访问")
        return row

    def _view(self, row, user):
        payload = self.decrypt(row["payload"])
        result = {key: row[key] for key in ("id", "owner_id", "owner_name", "game_id", "category", "source_status", "current_status", "ban_until", "ban_days", "version")}
        result.update({key: payload.get(key, "") for key in PAYLOAD_FIELDS})
        result["management_status"] = row["management_status"]
        result.setdefault("asset_notes", "")
        result["ban_start"] = local_time(row["ban_start"])
        result["deleted"] = row["deleted"] is not None
        result["can_edit"] = user["id"] == row["owner_id"]
        result["official"] = None
        if "official_payload" in row.keys() and row["official_payload"] is not None:
            result["official"] = {**json.loads(row["official_payload"]), "updated": row["official_updated"],
                                  "attempted": row["official_attempted"], "error": row["official_error"]}
        if not self.manual_expiry:
            verified = result["official"] or {}
            result["rank"] = verified.get("rank_tier", "")
            result["level"] = verified.get("survival_level", "")
        return result

    @staticmethod
    def _scope(user, owner_id):
        if owner_id is not None and owner_id != user["id"] and not user["is_super"]:
            raise HTTPException(403, "不能访问其他用户的台账")
        return owner_id if user["is_super"] else user["id"]

    def _filters(self, user, owner_id=None, category="", q="", trash=False, management_status="", **kwargs):
        owner = self._scope(user, owner_id)
        parts, params = ["a.deleted IS NOT NULL" if trash else "a.deleted IS NULL"], []
        if owner is not None:
            parts.append("a.owner_id=?")
            params.append(owner)
        if category:
            parts.append("a.category=?")
            params.append(category)
        if management_status:
            parts.append("a.management_status=?")
            params.append(management_status)
        if q:
            escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            parts.append("(a.game_id LIKE ? ESCAPE '\\' OR a.identity_hash=?)")
            params.extend(["%" + escaped + "%", hmac.new(self.key, q.strip().casefold().encode(), hashlib.sha256).hexdigest()])
        return " AND ".join(parts), params

    def list_records(self, user, page=1, page_size=50, status="", official_status="", sort="status", desktop=False, **filters):
        where, params = self._filters(user, **filters)
        if status and status not in STATUS_LABELS:
            raise HTTPException(400, "未知的账号状态筛选")
        if official_status not in ("", "normal", "temp", "permanent", "unknown", "unsynced"):
            raise HTTPException(400, "未知的官方状态筛选")
        with self.connection(True) as conn:
            self._expire(conn)
            counts = {row[0]: row[1] for row in conn.execute(f"SELECT current_status,COUNT(*) FROM ledger_accounts a WHERE {where} GROUP BY current_status", params)}
            counts["all"] = sum(counts.values())
            # Missing rank/level must not hide a successfully verified official ban.
            official_case = OFFICIAL_CASE
            official_counts = {row[0]: row[1] for row in conn.execute(f"SELECT {official_case},COUNT(*) FROM ledger_accounts a {OFFICIAL_JOIN} WHERE {where} GROUP BY 1", params)}
            official_counts['all'] = counts['all']
            selected = where + (" AND a.current_status=?" if status else "") + (f" AND ({official_case})=?" if official_status else "")
            selected_params = params + ([status] if status else []) + ([official_status] if official_status else [])
            total = conn.execute(f"SELECT COUNT(*) FROM ledger_accounts a {OFFICIAL_JOIN} WHERE {selected}", selected_params).fetchone()[0]
            pages = max(1, (total + page_size - 1) // page_size)
            page = min(page, pages)
            order = (
                "json_extract(o.payload,'$.rank_point') IS NULL, CAST(json_extract(o.payload,'$.rank_point') AS REAL) DESC"
                if sort == "rank" else
                "CASE WHEN json_extract(o.payload,'$.status')='permanent' THEN 0 WHEN json_extract(o.payload,'$.status')='temp' "
                "THEN 1 WHEN a.current_status='temp' THEN 2 ELSE 3 END,a.ban_until"
            )
            if desktop and sort == "status":
                order = f"CASE ({official_case}) WHEN 'permanent' THEN 0 WHEN 'temp' THEN 1 ELSE 2 END"
            rows = conn.execute(f"""SELECT a.*,u.username AS owner_name,{OFFICIAL_COLUMNS} FROM ledger_accounts a JOIN ledger_users u ON u.id=a.owner_id {OFFICIAL_JOIN}
                WHERE {selected} ORDER BY {order},a.id DESC LIMIT ? OFFSET ?""",
                [*selected_params, page_size, (page - 1) * page_size]).fetchall()
            owner = self._scope(user, filters.get("owner_id"))
            categories = [row[0] for row in conn.execute("SELECT DISTINCT category FROM ledger_accounts WHERE deleted IS NULL" + (" AND owner_id=?" if owner is not None else "") + " ORDER BY category", [owner] if owner is not None else [])]
            scope, scope_params = self._filters(user, owner_id=owner, trash=filters.get("trash", False))
            management_statuses = [row[0] for row in conn.execute(
                f"SELECT DISTINCT a.management_status FROM ledger_accounts a WHERE {scope} AND a.management_status<>'' ORDER BY 1", scope_params)]
            manual_statuses = [row[0] for row in conn.execute("""SELECT DISTINCT source_status FROM ledger_accounts
                WHERE owner_id=? AND deleted IS NULL AND source_status<>'' ORDER BY 1""", (user["id"],))]
            account_status_options = self._status_options(conn, user["id"]) if desktop else []
        return {"rows": [self._view(row, user) for row in rows], "counts": counts, "official_counts": official_counts, "total": total, "page": page,
                "pages": pages, "page_size": page_size, "server_now": self.clock(), "categories": categories,
                "management_statuses": management_statuses, "manual_statuses": manual_statuses,
                "account_status_options": account_status_options}

    def create_record(self, user, data, *, desktop=False):
        try:
            with self.connection(True) as conn:
                if desktop:
                    self._validate_status_option(conn, user["id"], data.get("management_status"))
                record_id = self._insert(conn, user["id"], data)
                row = self._find(conn, user, record_id)
        except sqlite3.IntegrityError:
            raise HTTPException(409, "当前用户已有相同登录账号或游戏ID，请编辑已有记录")
        return self._view(row, user)

    @staticmethod
    def _version(row, version):
        if version is None or row["version"] != version:
            raise HTTPException(409, "记录已发生变化，请刷新列表后重试")

    def update_record(self, user, record_id, data, *, desktop=False):
        try:
            with self.connection(True) as conn:
                self._expire(conn)
                old = self._find(conn, user, record_id, True)
                self._version(old, data.get("version"))
                if old["deleted"] is not None:
                    raise HTTPException(409, "请先从回收站恢复此账号")
                if desktop:
                    self._validate_status_option(conn, user["id"], data.get("management_status"))
                old_payload = self.decrypt(old["payload"])
                merged = {**{key: old_payload.get(key, "") for key in PAYLOAD_FIELDS},
                          **{key: old[key] for key in ("game_id", "category", "source_status", "ban_days", "management_status")},
                          "ban_start": local_time(old["ban_start"]) or None}
                if data.get("source_status", old["source_status"]) != old["source_status"] and "ban_start" not in data and "ban_days" not in data:
                    merged.update(ban_start=None, ban_days=None)
                merged.update(data)
                record, state, start, days, until = self._prepare(merged)
                if desktop:
                    record["source_status"] = old["source_status"]
                    state, start, days, until = (old[key] for key in ("current_status", "ban_start", "ban_days", "ban_until"))
                if record["game_id"] != old["game_id"]:
                    conn.execute("DELETE FROM ledger_official WHERE record_id=?", (record_id,))
                conn.execute("""UPDATE ledger_accounts SET identity_hash=?,game_id=?,category=?,source_status=?,current_status=?,
                    ban_start=?,ban_days=?,ban_until=?,payload=?,management_status=?,version=version+1,updated=? WHERE id=?""",
                    (self.identity(record), record["game_id"], record["category"], record["source_status"], state, start, days, until,
                     self.encrypt({**old_payload, **{key: record[key] for key in PAYLOAD_FIELDS}}), record["management_status"], self.clock(), record_id))
                self._event(conn, old, "编辑账号", user["id"], {"原状态": STATUS_LABELS[old["current_status"]], "新状态": STATUS_LABELS[state]})
                row = self._find(conn, user, record_id)
        except sqlite3.IntegrityError:
            raise HTTPException(409, "相同登录账号或游戏ID已存在")
        return self._view(row, user)

    def _status_options(self, conn, owner_id):
        stored = conn.execute("SELECT value FROM ledger_settings WHERE key=?", (f"account_statuses:{owner_id}",)).fetchone()
        used = [row[0] for row in conn.execute("""SELECT DISTINCT management_status FROM ledger_accounts
            WHERE owner_id=? AND management_status<>'' ORDER BY 1""", (owner_id,))]
        labels = json.loads(stored[0]) if stored else DEFAULT_ACCOUNT_STATUSES
        return list(dict.fromkeys((*labels, *used)))

    def _validate_status_option(self, conn, owner_id, label):
        if label and label not in self._status_options(conn, owner_id):
            raise HTTPException(400, "请从已配置的账号状态中选择")

    def save_status_options(self, user, original, options):
        owner_id = user["id"]
        labels = [option["label"] for option in options]
        previous = [option["original"] for option in options if option["original"]]
        if (not all(labels) or len(set(labels)) != len(labels)
                or len(set(previous)) != len(previous) or not set(previous) <= set(original)):
            raise HTTPException(400, "账号状态不能为空，旧选项及新名称不能重复")
        with self.connection(True) as conn:
            if self._status_options(conn, owner_id) != original:
                raise HTTPException(409, "状态配置已变化，请刷新后重试")
            mapping = {option["original"]: option["label"] for option in options if option["original"]}
            changed = [(label, mapping.get(label, "")) for label in original if mapping.get(label) != label]
            if changed:
                cases = " ".join("WHEN ? THEN ?" for _ in changed)
                placeholders = ",".join("?" for _ in changed)
                params = [value for pair in changed for value in pair]
                conn.execute(f"""UPDATE ledger_accounts SET management_status=CASE management_status {cases} END,
                    version=version+1,updated=? WHERE owner_id=? AND management_status IN ({placeholders})""",
                    [*params, self.clock(), owner_id, *(source for source, _ in changed)])
            conn.execute("INSERT OR REPLACE INTO ledger_settings VALUES(?,?)",
                         (f"account_statuses:{owner_id}", json.dumps(labels, ensure_ascii=False)))
        return labels

    def update_account_status(self, user, record_id, version, management_status):
        with self.connection(True) as conn:
            row = self._find(conn, user, record_id, True)
            self._version(row, version)
            if row["deleted"] is not None:
                raise HTTPException(409, "请先从回收站恢复此账号")
            self._validate_status_option(conn, user["id"], management_status)
            if management_status != row["management_status"]:
                conn.execute("UPDATE ledger_accounts SET management_status=?,version=version+1,updated=? WHERE id=?",
                             (management_status, self.clock(), record_id))
                self._event(conn, row, "修改账号状态", user["id"],
                            {"原状态": row["management_status"], "新状态": management_status})
            return self._view(self._find(conn, user, record_id), user)

    def update_metadata(self, user, record_id, version, asset_notes, management_status):
        with self.connection(True) as conn:
            row = self._find(conn, user, record_id, True)
            self._version(row, version)
            if row["deleted"] is not None:
                raise HTTPException(409, "请先从回收站恢复此账号")
            payload = self.decrypt(row["payload"])
            payload["asset_notes"] = asset_notes
            conn.execute("""UPDATE ledger_accounts SET payload=?,management_status=?,version=version+1,updated=?
                WHERE id=?""", (self.encrypt(payload), management_status, self.clock(), record_id))
            self._event(conn, row, "编辑资产备注与自定义状态", user["id"])
            updated = self._find(conn, user, record_id)
        return self._view(updated, user)

    def record_ban(self, user, record_id, start_at, days, version):
        start = parse_start(start_at)
        state, start, days, until = schedule("封禁中", start, days, self.clock())
        source = "永久" if state == "permanent" else "正常" if state == "normal" else "封禁中"
        with self.connection(True) as conn:
            self._expire(conn)
            row = self._find(conn, user, record_id, True)
            self._version(row, version)
            if row["deleted"] is not None:
                raise HTTPException(409, "回收站中的账号不能登记封禁")
            conn.execute("UPDATE ledger_accounts SET source_status=?,current_status=?,ban_start=?,ban_days=?,ban_until=?,version=version+1,updated=? WHERE id=?",
                         (source, state, start, days, until, self.clock(), record_id))
            self._event(conn, row, "重新登记封禁" if row["ban_start"] is not None else "登记封禁", user["id"],
                        {"开始时间": local_time(start), "天数": days, "预计解封": local_time(until) or ("永久" if state == "permanent" else "已到期")})
            return self._view(self._find(conn, user, record_id), user)

    def update_manual_status(self, user, record_id, version, source_status, ban_start, ban_days):
        if not source_status and (ban_start is not None or ban_days is not None):
            raise HTTPException(400, "填写封禁时间时需要同时填写手动状态")
        stamp = parse_start(ban_start)
        state, start, days, until = schedule(source_status, stamp, ban_days, self.clock())
        label = "永久" if state == "permanent" else "正常" if stamp is not None and state == "normal" else source_status
        with self.connection(True) as conn:
            self._expire(conn)
            row = self._find(conn, user, record_id, True)
            self._version(row, version)
            if row["deleted"] is not None:
                raise HTTPException(409, "请先从回收站恢复此账号")
            conn.execute("""UPDATE ledger_accounts SET source_status=?,current_status=?,ban_start=?,ban_days=?,
                ban_until=?,version=version+1,updated=? WHERE id=?""",
                         (label, state, start, days, until, self.clock(), record_id))
            self._event(conn, row, "设定手动状态" if label else "清除手动状态", user["id"],
                        {"原状态": row["source_status"], "新状态": label})
            return self._view(self._find(conn, user, record_id), user)

    def trash_record(self, user, record_id, version, restore=False):
        try:
            with self.connection(True) as conn:
                self._expire(conn)
                row = self._find(conn, user, record_id, True)
                self._version(row, version)
                if (row["deleted"] is None) == restore:
                    raise HTTPException(409, "记录状态已变化，请刷新")
                conn.execute("UPDATE ledger_accounts SET deleted=?,version=version+1,updated=? WHERE id=?",
                             (None if restore else self.clock(), self.clock(), record_id))
                self._event(conn, row, "恢复账号" if restore else "移入回收站", user["id"])
        except sqlite3.IntegrityError:
            raise HTTPException(409, "已存在相同账号，不能重复恢复")

    def get_record(self, user, record_id):
        with self.connection() as conn:
            row = self._find(conn, user, record_id)
            return self._view(row, user)

    def history(self, user, record_id):
        with self.connection() as conn:
            self._find(conn, user, record_id)
            rows = conn.execute("""SELECT h.action,h.detail,h.created,u.username AS actor FROM ledger_history h
                LEFT JOIN ledger_users u ON h.actor_id=u.id WHERE h.record_id=? ORDER BY h.id DESC LIMIT 100""", (record_id,)).fetchall()
        return [{"action": row["action"], "detail": json.loads(row["detail"]), "at": local_time(row["created"]), "actor": row["actor"] or "系统"} for row in rows]

    def users(self):
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("SELECT id,username,is_super FROM ledger_users ORDER BY id")]

    @staticmethod
    def _import_keys(conn, owner_id, distinct_game_ids):
        rows = conn.execute("SELECT identity_hash,game_id FROM ledger_accounts WHERE owner_id=? AND deleted IS NULL",
                            (owner_id,)).fetchall()
        return {row[0] for row in rows}, {row[1].casefold() for row in rows if row[1]} if distinct_game_ids else set()

    def save_preview(self, user, records, errors, duplicates, distinct_game_ids=False, desktop=False):
        valid = []
        with self.connection(True) as conn:
            self._expire(conn)
            identities, game_ids = self._import_keys(conn, user["id"], distinct_game_ids)
            allowed = set(self._status_options(conn, user["id"])) if desktop else set()
            for index, record in enumerate(records, 1):
                record = RecordInput.model_validate(record).model_dump()
                identity = self.identity(record)
                game_id = record["game_id"].casefold()
                if identity in identities or (distinct_game_ids and game_id in game_ids):
                    duplicates += 1
                elif desktop and record["management_status"] and record["management_status"] not in allowed:
                    errors.append({"sheet": "导入记录", "row": index, "reason": "账号状态尚未配置，请先设置选项"})
                else:
                    valid.append(record)
                    identities.add(identity)
                    if distinct_game_ids:
                        game_ids.add(game_id)
            token = secrets.token_urlsafe(24)
            data = {"records": valid, "has_errors": bool(errors), "distinct_game_ids": distinct_game_ids}
            conn.execute("INSERT INTO ledger_previews VALUES(?,?,?,?,0)", (token, user["id"], self.encrypt(data), self.clock() + 900))
        return {"preview_id": token, "new_count": len(valid), "duplicate_count": duplicates, "invalid_count": len(errors),
                "errors": errors[:100], "rows": [{"game_id": row["game_id"], "login_account": row["login_account"], "category": row["category"],
                  "source_status": row["source_status"]} for row in valid[:30]], "expires_in": 900}

    def confirm_preview(self, user, token, skip_invalid, *, desktop=False):
        with self.connection(True) as conn:
            row = conn.execute("SELECT * FROM ledger_previews WHERE id=? AND owner_id=?", (token, user["id"])).fetchone()
            if not row or row["expires"] <= self.clock():
                raise HTTPException(410, "导入预览已失效，请重新选择文件")
            if row["used"]:
                raise HTTPException(409, "此预览已导入，请勿重复提交")
            preview = self.decrypt(row["payload"])
            if preview["has_errors"] and not skip_invalid:
                raise HTTPException(400, "请先明确确认跳过错误行")
            added, duplicate = 0, 0
            distinct_game_ids = preview.get("distinct_game_ids", False)
            identities, game_ids = self._import_keys(conn, user["id"], distinct_game_ids)
            if desktop:
                allowed = set(self._status_options(conn, user["id"]))
                if any(value.get("management_status") and value["management_status"] not in allowed for value in preview["records"]):
                    raise HTTPException(409, "账号状态选项已变化，请重新预览")
            for record in preview["records"]:
                record = {key: value for key, value in record.items() if key not in LEGACY_SECRET_FIELDS}
                if desktop:
                    record.update(source_status="", rank="", level="", ban_start=None, ban_days=None)
                identity, game_id = self.identity(record), record["game_id"].casefold()
                if identity in identities or (distinct_game_ids and game_id in game_ids):
                    duplicate += 1
                    continue
                self._insert(conn, user["id"], record)
                identities.add(identity)
                if distinct_game_ids:
                    game_ids.add(game_id)
                added += 1
            # Remove encrypted staging credentials after a successful commit.
            conn.execute("UPDATE ledger_previews SET used=1,payload=? WHERE id=?", (self.encrypt({}), token))
        return {"added": added, "skipped": duplicate}

    def export_rows(self, user, status="", official_status="", **filters):
        where, params = self._filters(user, **filters)
        if status:
            if status not in STATUS_LABELS:
                raise HTTPException(400, "未知状态")
            where += " AND a.current_status=?"
            params.append(status)
        if official_status:
            if official_status not in ('normal','temp','permanent','unknown','unsynced'):
                raise HTTPException(400,'未知官方状态')
            where += f" AND ({OFFICIAL_CASE})=?"
            params.append(official_status)
        with self.connection(True) as conn:
            self._expire(conn)
            rows = conn.execute(f"SELECT a.*,u.username AS owner_name,{OFFICIAL_COLUMNS} FROM ledger_accounts a JOIN ledger_users u ON u.id=a.owner_id {OFFICIAL_JOIN} WHERE {where} ORDER BY a.id LIMIT 10001", params).fetchall()
            if len(rows) > 10000:
                raise HTTPException(400, "单次导出最多10000条，请按分类或用户筛选")
            for row in rows:
                self._event(conn, row, "导出账号记录", user["id"])
        return [self._view(row, user) for row in rows]

    def backup(self, destination):
        """Use SQLite's online backup API, including committed WAL contents."""
        with self.connection() as source, closing(sqlite3.connect(destination)) as target:
            source.backup(target)
            target.commit()

    def sync_targets(self, user=None, record_id=None, category=""):
        """Scheduler-only all-owner access; HTTP callers always pass their user."""
        with self.connection() as conn:
            if record_id is not None:
                self._find(conn, user, record_id, True)
            where = "a.deleted IS NULL AND a.game_id<>''"
            params = []
            if user:
                where += " AND a.owner_id=?"
                params.append(user['id'])
            if record_id is not None:
                where += " AND a.id=?"
                params.append(record_id)
            if category:
                where += " AND a.category=?"
                params.append(category)
            return [dict(row) for row in conn.execute(f"""SELECT a.id,a.owner_id,a.game_id,o.attempted FROM ledger_accounts a
                {OFFICIAL_JOIN} WHERE {where} ORDER BY a.id""", params)]

    def save_official(self, record_id, game_id, data, error=""):
        """Sync cannot change manual state, credentials or the edit version."""
        allowed = ('status', 'rank_tier', 'rank_point', 'survival_level', 'latest_match', 'match_details')
        with self.connection(True) as conn:
            row = conn.execute("SELECT id,owner_id,game_id,deleted FROM ledger_accounts WHERE id=?", (record_id,)).fetchone()
            if not row or row['deleted'] is not None or row['game_id'] != game_id:
                return False  # The user edited the ID or removed the row during HTTP work.
            old = conn.execute("SELECT * FROM ledger_official WHERE record_id=?", (record_id,)).fetchone()
            payload = json.loads(old['payload']) if old else {}
            previous_status = payload.get('status')
            payload.update({key: data[key] for key in allowed if key in data})
            payload['ban_ok'] = data.get('status') in ('normal','temp','permanent')
            updated = self.clock() if data.get('status') in ('normal','temp','permanent') else old['updated'] if old else None
            conn.execute("""INSERT INTO ledger_official(record_id,game_id,payload,updated,attempted,error) VALUES(?,?,?,?,?,?)
                ON CONFLICT(record_id) DO UPDATE SET game_id=excluded.game_id,payload=excluded.payload,
                updated=excluded.updated,attempted=excluded.attempted,error=excluded.error""",
                (record_id, game_id, json.dumps(payload, ensure_ascii=False), updated, self.clock(), error))
            if data.get('status') and data['status'] != previous_status:
                labels={'normal':'正常','temp':'临时封禁','permanent':'永久封禁'}
                self._event(conn, row, '官方状态更新', detail={'官方状态': labels.get(data['status'],'未知')})
            return True
