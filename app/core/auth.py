"""管理会话：密码只在服务端校验，Cookie 不向 JavaScript 暴露。"""
import os
import secrets
import hashlib

from cachetools import TTLCache
from fastapi import HTTPException, Request
from app.config import GLOBAL_CONFIG
from app.core.desktop_access import desktop_access

COOKIE_NAME = "pubg_admin_session"
SESSION_SECONDS = 8 * 3600
_sessions = TTLCache(maxsize=128, ttl=SESSION_SECONDS)
_attempts = TTLCache(maxsize=1000, ttl=60)


def admin_password():
    password = os.getenv("PUBG_ADMIN_PASSWORD") or GLOBAL_CONFIG.get("admin_password")
    if not password:
        raise HTTPException(status_code=503, detail="服务端尚未配置管理员密码")
    return str(password)


def check_origin(request):
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(status_code=403, detail="不允许跨站管理操作")


def authenticated(request):
    if local := desktop_access(request):
        return local.admin_authenticated(request)
    token = request.cookies.get(COOKIE_NAME)
    return bool(token and _sessions.get(token) == hashlib.sha256(admin_password().encode()).digest())


async def require_admin(request: Request):
    check_origin(request)
    if not authenticated(request):
        raise HTTPException(status_code=401, detail="请先验证管理员身份")


def login(request, password):
    check_origin(request)
    address = request.client.host if request.client else "unknown"
    count = _attempts.get(address, 0)
    if count >= 5:
        raise HTTPException(status_code=429, detail="验证次数过多，请一分钟后重试")
    if not secrets.compare_digest(password.encode(), admin_password().encode()):
        _attempts[address] = count + 1
        raise HTTPException(status_code=401, detail="管理员密码不正确")
    _attempts.pop(address, None)
    old_token = request.cookies.get(COOKIE_NAME)
    if old_token:
        _sessions.pop(old_token, None)
    token = secrets.token_urlsafe(32)
    _sessions[token] = hashlib.sha256(admin_password().encode()).digest()
    return token


def logout(request):
    _sessions.pop(request.cookies.get(COOKIE_NAME, ""), None)
