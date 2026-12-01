"""Exchange a native launch grant for separated, process-local browser sessions."""
import secrets
from threading import Lock

from cachetools import TTLCache
from fastapi import HTTPException


def desktop_access(request):
    return getattr(request.app.state, "desktop_access", None)


class DesktopAccess:
    def __init__(self, origin):
        self.origin = origin
        suffix = secrets.token_hex(8)
        self.ledger_cookie = f"pubg_local_ledger_{suffix}"
        self.admin_cookie = f"pubg_local_admin_{suffix}"
        self.owner = None
        self._grants = TTLCache(maxsize=8, ttl=120)
        self._lock = Lock()
        self._ledger_sessions = TTLCache(maxsize=16, ttl=86400)
        self._admin_sessions = TTLCache(maxsize=16, ttl=86400)

    def launch_url(self):
        grant = secrets.token_urlsafe(32)
        with self._lock:
            self._grants[grant] = True
        return f"{self.origin}/desktop-open.html#{grant}"

    def exchange(self, request, response, grant):
        if request.headers.get("origin") != self.origin or str(request.base_url).rstrip("/") != self.origin:
            raise HTTPException(403, "请从桌面窗口打开工作台")
        if self.owner is None:
            raise HTTPException(503, "本机台账尚未就绪")
        with self._lock:
            if not self._grants.pop(grant, False):
                raise HTTPException(401, "打开链接已使用或过期，请在桌面窗口重新打开")
        for name, sessions, path in (
            (self.ledger_cookie, self._ledger_sessions, "/api/ledger"),
            (self.admin_cookie, self._admin_sessions, "/api"),
        ):
            sessions.pop(request.cookies.get(name), None)
            token = secrets.token_urlsafe(32)
            sessions[token] = True
            response.set_cookie(name, token, httponly=True, samesite="strict", path=path)

    def ledger_user(self, request):
        return self.owner if self._ledger_sessions.get(request.cookies.get(self.ledger_cookie)) else None

    def admin_authenticated(self, request):
        return bool(self._admin_sessions.get(request.cookies.get(self.admin_cookie)))
