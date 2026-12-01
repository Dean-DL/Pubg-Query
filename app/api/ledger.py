"""Private ledger sessions. The batch-detection admin cookie grants no ledger access."""
import asyncio
import base64
import binascii
import os
import secrets
from contextlib import suppress
from pathlib import Path

import yaml
from cachetools import TTLCache
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app import config
from app.core.auth import check_origin, require_admin as require_batch_admin
from app.core.desktop_access import desktop_access
from app.guilds import GUILDS, storage_group
from app.api.account_management import parse_roster
from app.models.response import BaseResponse
from app.ledger.store import LedgerStore, SESSION_SECONDS
from app.ledger.schemas import AccountMetadata, AccountStatusInput, StatusOptionsInput, Credentials, PasswordChange, RecordInput, BanInput, VersionInput, ImportInput, ImportConfirm, ExportInput, SearchInput, SyncInput, ManualStatusInput, RosterImport
from app.ledger.sync import LedgerSyncService
from app.ledger.rules import STATUS_OPTIONS, DAY_OPTIONS, STATUS_LABELS
from app.ledger.excel import read_workbook, build_export
from app.utils.logger import logger

router = APIRouter(prefix="/ledger")
COOKIE = "pubg_ledger_session"
_store = None
_expiry_task = None
_attempts = TTLCache(maxsize=10000, ttl=60)
_registrations = TTLCache(maxsize=10000, ttl=3600)
_sync_service = None


def sync_service():
    global _sync_service
    store = get_store()
    if _sync_service is None or _sync_service.store is not store:
        _sync_service = LedgerSyncService(store)
    return _sync_service


def start_ledger_sync():
    if _store:
        sync_service().start()


async def stop_ledger_sync():
    global _sync_service
    if _sync_service:
        await _sync_service.stop()
        _sync_service = None


async def initialize_ledger(local=None):
    global _store
    if local:
        store = LedgerStore(Path(config.BASE_DIR) / "data/ledger.sqlite3", Path(config.CONFIG_DIR) / "ledger.key",
                            manual_expiry=False)
        ready = await asyncio.to_thread(store.initialize)
        if not ready:
            name = "本机台账"
            users = await asyncio.to_thread(store.users)
            if any(user["username"] == name for user in users):
                name += "-" + secrets.token_hex(3)
            await asyncio.to_thread(store.initialize, name, secrets.token_urlsafe(32))
        local.owner = await asyncio.to_thread(store.desktop_owner)
        _store = store
        return
    settings_path = Path(config.CONFIG_DIR) / "ledger.yaml"
    settings = {}
    if settings_path.exists():
        settings = yaml.safe_load(settings_path.read_text(encoding="utf-8-sig")) or {}
        if not isinstance(settings, dict):
            raise ValueError("台账配置必须是对象")
    username = os.getenv("LEDGER_SUPERADMIN_USERNAME") or settings.get("superadmin_username")
    password = os.getenv("LEDGER_SUPERADMIN_PASSWORD") or settings.get("superadmin_password")
    if password is not None and not isinstance(password, str):
        raise ValueError("台账初始密码必须是字符串，请使用引号保留前导零，或运行交互初始化脚本")
    path = os.getenv("LEDGER_DB_PATH") or str(Path(config.BASE_DIR) / "data/ledger.sqlite3")
    key_path = os.getenv("LEDGER_KEY_PATH") or str(Path(config.CONFIG_DIR) / "ledger.key")
    if not Path(path).exists() and not (username and password):
        logger.warning("账号台账尚未初始化，请配置超级管理员后重启")
        _store = None
        return
    store = LedgerStore(path, key_path)
    ready = await asyncio.to_thread(store.initialize, str(username) if username else None, str(password) if password else None)
    _store = store if ready else None


async def _expiry_loop():
    while True:
        await asyncio.sleep(30)
        if _store:
            try:
                await asyncio.to_thread(_store.expire)
            except Exception:
                logger.error("台账到期状态更新失败，请检查数据库；未记录账号凭据")


def start_expiry_loop():
    global _expiry_task
    if _store and (_expiry_task is None or _expiry_task.done()):
        _expiry_task = asyncio.create_task(_expiry_loop())


async def stop_expiry_loop():
    global _expiry_task
    if _expiry_task:
        _expiry_task.cancel()
        with suppress(asyncio.CancelledError):
            await _expiry_task
        _expiry_task = None


def get_store():
    if _store is None:
        raise HTTPException(503, "账号台账尚未初始化，请按部署说明配置超级管理员")
    return _store


async def call(function, *args, **kwargs):
    try:
        return await asyncio.to_thread(function, *args, **kwargs)
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(400, "输入字段、日期或文件格式无效，请检查后重试")


async def current_user(request: Request):
    if local := desktop_access(request):
        return local.ledger_user(request)
    return await call(_store.session, request.cookies.get(COOKIE)) if _store else None


async def require_user(request: Request):
    check_origin(request)
    get_store()
    user = await current_user(request)
    if user is None:
        raise HTTPException(401, "请先登录账号台账")
    return user


async def require_admin(user=Depends(require_user)):
    """Superadmin operations belong to the independent ledger identity system."""
    if not user["is_super"]:
        raise HTTPException(403, "仅超级管理员可查看全部用户")
    return user


def _cookie(request, response, token):
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https", path="/api/ledger")


def _rate_limit(request, username, registration=False):
    address = request.client.host if request.client else "unknown"
    bucket = _registrations if registration else _attempts
    keys = [address] if registration else [address, (address, username.casefold())]
    limits = [5] if registration else [20, 5]
    for key, limit in zip(keys, limits):
        if bucket.get(key, 0) >= limit:
            raise HTTPException(429, "操作过于频繁，请稍后再试")
    for key in keys:
        bucket[key] = bucket.get(key, 0) + 1
    return keys


@router.get("/session", response_model=BaseResponse)
async def session(request: Request):
    user = await current_user(request)
    return BaseResponse(data={"ready": _store is not None, "user": user, "statuses": STATUS_OPTIONS,
                              "status_labels": STATUS_LABELS, "day_options": DAY_OPTIONS,
                              "desktop": bool(desktop_access(request))})


@router.post("/register", response_model=BaseResponse)
async def register(body: Credentials, request: Request, response: Response):
    if desktop_access(request):
        raise HTTPException(404)
    check_origin(request)
    store = get_store()
    _rate_limit(request, body.username, True)
    user, token = await call(store.register, body.username, body.password)
    _cookie(request, response, token)
    return BaseResponse(msg="注册成功", data={"user": user})


@router.post("/login", response_model=BaseResponse)
async def login(body: Credentials, request: Request, response: Response):
    if desktop_access(request):
        raise HTTPException(404)
    check_origin(request)
    store = get_store()
    keys = _rate_limit(request, body.username)
    user, token = await call(store.login, body.username, body.password)
    for key in keys:
        _attempts.pop(key, None)
    old = request.cookies.get(COOKIE)
    if old:
        await call(store.logout, old)
    _cookie(request, response, token)
    return BaseResponse(msg="登录成功", data={"user": user})


@router.post("/logout", response_model=BaseResponse)
async def logout(request: Request, response: Response):
    if desktop_access(request):
        raise HTTPException(404)
    check_origin(request)
    if _store:
        await call(_store.logout, request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/api/ledger")
    return BaseResponse(msg="已退出账号台账")


@router.post("/password", response_model=BaseResponse)
async def change_password(body: PasswordChange, request: Request, response: Response, user=Depends(require_user)):
    if desktop_access(request):
        raise HTTPException(404)
    await call(get_store().change_password, user, body.current_password, body.new_password)
    response.delete_cookie(COOKIE, path="/api/ledger")
    return BaseResponse(msg="密码已修改，请重新登录；原有登录会话均已失效")


@router.get("/users", response_model=BaseResponse)
async def users(user=Depends(require_admin)):
    return BaseResponse(data=await call(get_store().users))


@router.get("/records", response_model=BaseResponse)
async def records(request: Request, page: int = Query(1, ge=1), category: str = Query("", max_length=48),
                  status: str = Query("", max_length=20),
                  official_status: str = Query("", max_length=20),
                  management_status: str = Query("", max_length=48),
                  owner_id: int = Query(None, ge=1), trash: bool = False, user=Depends(require_user)):
    data = await call(get_store().list_records, user, page=page, category=category,
                      status="" if desktop_access(request) else status, official_status=official_status,
                      management_status=management_status.strip(), desktop=bool(desktop_access(request)),
                      owner_id=owner_id, trash=trash)
    data['sync'] = sync_service().status(user)
    return BaseResponse(data=data)


@router.post("/search", response_model=BaseResponse)
async def search(body: SearchInput, request: Request, user=Depends(require_user)):
    # Search text may be a login name: keep it out of URLs/access logs.
    query = body.model_dump()
    desktop = bool(desktop_access(request))
    if desktop:
        query["status"] = ""
    data = await call(get_store().list_records, user, **query, desktop=desktop)
    data['sync'] = sync_service().status(user)
    return BaseResponse(data=data)


@router.post("/records", response_model=BaseResponse)
async def create_record(body: RecordInput, request: Request, user=Depends(require_user)):
    desktop = bool(desktop_access(request))
    record = record_input(body, desktop)
    data = await call(get_store().create_record, user, record, desktop=desktop)
    await sync_service().notify(user,data['id'])
    return BaseResponse(msg="账号已保存", data=data)


@router.put("/records/{record_id}", response_model=BaseResponse)
async def update_record(record_id: int, body: RecordInput, request: Request, user=Depends(require_user)):
    desktop = bool(desktop_access(request))
    data = await call(get_store().update_record, user, record_id, record_input(body, desktop, editing=True), desktop=desktop)
    if 'game_id' in body.model_fields_set:
        await sync_service().notify(user,record_id)
    return BaseResponse(msg="账号已更新", data=data)


def record_input(body, desktop, editing=False):
    data = body.model_dump(exclude_unset=editing)
    if desktop:
        official_only = {"rank", "level", "source_status", "ban_start", "ban_days"}
        if official_only & body.model_fields_set:
            raise HTTPException(400, "封禁、段位和等级只能通过官方检测更新")
        for field in official_only:
            data.pop(field, None)
        if not editing:
            data["source_status"] = ""
    return data


@router.put("/account-status-options", response_model=BaseResponse)
async def save_status_options(body: StatusOptionsInput, request: Request, user=Depends(require_user)):
    if not desktop_access(request):
        raise HTTPException(404)
    labels = await call(get_store().save_status_options, user, **body.model_dump())
    return BaseResponse(msg="账号状态选项已保存", data=labels)


@router.patch("/records/{record_id}/account-status", response_model=BaseResponse)
async def update_account_status(record_id: int, body: AccountStatusInput, request: Request, user=Depends(require_user)):
    if not desktop_access(request):
        raise HTTPException(404)
    data = await call(get_store().update_account_status, user, record_id, **body.model_dump())
    return BaseResponse(msg="账号状态已保存", data=data)


@router.post("/records/{record_id}/ban", response_model=BaseResponse)
async def record_ban(record_id: int, body: BanInput, request: Request, user=Depends(require_user)):
    if desktop_access(request):
        raise HTTPException(404, "桌面版封禁状态由官方检测更新")
    return BaseResponse(msg="封禁记录已保存", data=await call(get_store().record_ban, user, record_id, body.start_at, body.days, body.version))


@router.patch("/records/{record_id}/metadata", response_model=BaseResponse)
async def update_metadata(record_id: int, body: AccountMetadata, request: Request, user=Depends(require_user)):
    if desktop_access(request):
        raise HTTPException(404)
    data = await call(get_store().update_metadata, user, record_id, **body.model_dump())
    return BaseResponse(msg="资产备注与自定义状态已更新", data=data)


@router.patch("/records/{record_id}/manual-status", response_model=BaseResponse)
async def update_manual_status(record_id: int, body: ManualStatusInput, request: Request, user=Depends(require_user)):
    if desktop_access(request):
        raise HTTPException(404, "桌面版封禁状态由官方检测更新")
    data = await call(get_store().update_manual_status, user, record_id, **body.model_dump())
    return BaseResponse(msg="手动状态已保存" if body.source_status else "手动状态已清除", data=data)


@router.post("/records/{record_id}/trash", response_model=BaseResponse)
async def trash_record(record_id: int, body: VersionInput, user=Depends(require_user)):
    await call(get_store().trash_record, user, record_id, body.version)
    return BaseResponse(msg="已移入回收站，可随时恢复")


@router.post("/records/{record_id}/restore", response_model=BaseResponse)
async def restore_record(record_id: int, body: VersionInput, user=Depends(require_user)):
    await call(get_store().trash_record, user, record_id, body.version, restore=True)
    await sync_service().notify(user,record_id)
    return BaseResponse(msg="账号已恢复")


@router.get("/records/{record_id}", response_model=BaseResponse)
async def get_record(record_id: int, user=Depends(require_user)):
    return BaseResponse(data=await call(get_store().get_record, user, record_id))


@router.get("/records/{record_id}/history", response_model=BaseResponse)
async def history(record_id: int, user=Depends(require_user)):
    return BaseResponse(data=await call(get_store().history, user, record_id))


@router.get("/template")
async def template(request: Request, user=Depends(require_user)):
    content = await call(build_export, [], 0, desktop=bool(desktop_access(request)), template=True)
    return workbook_response(content, "account-template.xlsx")


@router.post("/import-preview", response_model=BaseResponse)
async def preview(body: ImportInput, request: Request, user=Depends(require_user)):
    if not body.filename.lower().endswith(".xlsx"):
        raise HTTPException(400, "请选择.xlsx文件，旧版.xls请先另存为.xlsx")
    try:
        content = base64.b64decode(body.content, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(400, "文件编码无效")
    desktop = bool(desktop_access(request))
    records, errors = await call(read_workbook, content, body.category, desktop)
    return BaseResponse(data=await call(get_store().save_preview, user, records, errors, 0, desktop=desktop))


@router.post("/import-confirm", response_model=BaseResponse)
async def confirm(body: ImportConfirm, request: Request, user=Depends(require_user)):
    result = await call(get_store().confirm_preview, user, body.preview_id, body.skip_invalid,
                        desktop=bool(desktop_access(request)))
    await sync_service().notify(user)
    return BaseResponse(msg=f"已导入 {result['added']} 个账号，跳过已存在 {result['skipped']} 个", data=result)


@router.get("/legacy-groups", response_model=BaseResponse, dependencies=[Depends(require_batch_admin)])
async def legacy_groups(request: Request, user=Depends(require_user)):
    if not desktop_access(request):
        raise HTTPException(404)
    result = []
    for guild in GUILDS:
        count = sum(len(names) for _, names in config.ACCOUNT_LISTS.get(guild["storage"], ()))
        if count:
            result.append({"key": guild["key"], "name": guild["name"], "count": count})
    return BaseResponse(data=result)


@router.post("/roster-preview", response_model=BaseResponse)
async def roster_preview(body: RosterImport, request: Request, user=Depends(require_user)):
    content = body.content
    sheet = "TXT 或粘贴名单"
    if body.group:
        if not desktop_access(request):
            raise HTTPException(404)
        await require_batch_admin(request)
        group = await call(storage_group, body.group)
        guild = next(guild for guild in GUILDS if guild["storage"] == group)
        path = Path(config.CONFIG_DIR) / guild["file"]
        if path.stat().st_size > 1_100_000:
            raise HTTPException(400, "旧分组名单过大，请拆分成 TXT 后导入")
        content = await asyncio.to_thread(path.read_text, encoding="utf-8-sig")
        sheet = guild["name"]
    names, invalid, duplicates, _, _ = parse_roster(content, limit=5000)
    records = [{"game_id": name, "category": body.category, "source_status": ""} for name in names]
    errors = [{"row": item["line"], "reason": item["reason"], "sheet": sheet} for item in invalid]
    return BaseResponse(data=await call(get_store().save_preview, user, records, errors, duplicates, distinct_game_ids=True))


@router.post("/export")
async def export(body: ExportInput, request: Request, user=Depends(require_user)):
    store = get_store()
    desktop = bool(desktop_access(request))
    filters = body.model_dump()
    if desktop:
        filters["status"] = ""
    rows = await call(store.export_rows, user, **filters)
    content = await call(build_export, rows, store.clock(), desktop=desktop)
    return workbook_response(content, "account-ledger.xlsx")


def workbook_response(content, filename):
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{filename}"'})


@router.post('/sync', response_model=BaseResponse, status_code=202)
async def start_official_sync(body: SyncInput, user=Depends(require_user)):
    return BaseResponse(msg='官网同步已加入共享队列', data=await sync_service().trigger(user, body.record_id, body.category.strip()))


@router.get('/sync-status', response_model=BaseResponse)
async def official_sync_status(user=Depends(require_user)):
    return BaseResponse(data=sync_service().status(user))


@router.post('/sync-cancel', response_model=BaseResponse)
async def cancel_official_sync(user=Depends(require_user)):
    await sync_service().cancel(user)
    return BaseResponse(msg='本人同步任务已取消')
