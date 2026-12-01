"""游戏 ID 配置管理：校验、原子写入、热更新与缓存同步。"""
import asyncio
import os
from typing import Annotated, List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.config import CONFIG_DIR, ACCOUNT_LISTS
from app.guilds import GROUP_FILE_MAP, GUILD_NAMES, storage_group, public_group
from app.core.auth import require_admin
from app.models.response import BaseResponse
from app.utils.cache import ban_result_cache, rank_result_cache, last_rank_cache
from app.utils.logger import logger
from app.utils.storage import atomic_write

router = APIRouter(prefix="/accounts")
GROUP_LISTS = ACCOUNT_LISTS
_GROUP_LOCKS = {group: asyncio.Lock() for group in GROUP_FILE_MAP}


def _active_group(group: str):
    try:
        group = storage_group(group)
        if group not in _GROUP_LOCKS:
            _GROUP_LOCKS[group] = asyncio.Lock()
        return group
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


ActiveGroup = Annotated[str, Depends(_active_group)]


def normalize_account(value):
    value = value.strip()
    if not value or len(value) > 64 or any(char.isspace() or char in ',#/\\\x00' for char in value):
        raise ValueError("游戏 ID 不能为空、超过64个字符或包含空白、逗号、#、斜杠")
    return value


class AddAccountRequest(BaseModel):
    account: str
    _normalize = field_validator("account")(normalize_account)


class BatchDeleteRequest(BaseModel):
    accounts: List[str] = Field(..., min_length=1, max_length=1000)

    @field_validator("accounts")
    @classmethod
    def normalize(cls, values):
        return list(dict.fromkeys(normalize_account(value) for value in values))


class RenameAccountRequest(BaseModel):
    new_account: str
    _normalize = field_validator("new_account")(normalize_account)


class ImportPreviewRequest(BaseModel):
    content: str = Field(..., max_length=1_100_000)
    filename: str = Field(..., min_length=1, max_length=255)


def parse_roster(content, limit=1000):
    lines = content.lstrip("\ufeff").splitlines()
    if len(lines) > 10000:
        raise HTTPException(status_code=400, detail="文件行数过多，一次最多10000行")
    names, invalid, seen, duplicates, ignored = [], [], set(), 0, 0
    for index, line in enumerate(lines, 1):
        value = line.strip()
        if not value or value.startswith("#"):
            ignored += 1
            continue
        try:
            name = normalize_account(value)
        except ValueError as exc:
            invalid.append({"line": index, "value": value[:80], "reason": str(exc)})
            continue
        if name in seen:
            duplicates += 1
        else:
            seen.add(name)
            names.append(name)
    if len(names) > limit:
        raise HTTPException(status_code=400, detail=f"一次最多导入{limit}个不同账号，请拆分文件")
    return names, invalid, duplicates, ignored, len(lines)


@router.post("/{group}/import-preview", response_model=BaseResponse, dependencies=[Depends(require_admin)])
async def preview_import(group: ActiveGroup, req: ImportPreviewRequest):
    path = _get_file_path(group)
    if not req.filename.lower().endswith(".txt"):
        raise HTTPException(status_code=400, detail="请选择 TXT 格式的账号名单")
    names, invalid, duplicates, ignored, total_lines = parse_roster(req.content)
    async with _GROUP_LOCKS[group]:
        existing = set(await asyncio.to_thread(_read_accounts, path))
    return BaseResponse(data={"group": public_group(group), "filename": req.filename, "accounts": names,
        "new_accounts": [name for name in names if name not in existing],
        "existing_accounts": [name for name in names if name in existing],
        "duplicate_count": duplicates, "ignored_count": ignored,
        "invalid_lines": invalid, "total_lines": total_lines})


def _get_file_path(group):
    if group not in GROUP_FILE_MAP:
        raise HTTPException(status_code=400, detail="无效的账号分组")
    return os.path.join(CONFIG_DIR, GROUP_FILE_MAP[group])


def _read_accounts(file_path):
    if not os.path.exists(file_path):
        return []
    with open(file_path, encoding="utf-8-sig") as stream:
        return list(dict.fromkeys(line.strip() for line in stream if line.strip() and not line.lstrip().startswith("#")))


def _write_accounts(file_path, accounts):
    """磁盘写入成功后才更新内存；失败时保留原文件和原内存。"""
    _atomic_write_only(file_path, accounts)
    group = next(key for key, filename in GROUP_FILE_MAP.items() if filename == os.path.basename(file_path))
    _sync_memory(group, accounts)


def _sync_memory(group, accounts):
    groups = GROUP_LISTS[group]
    label = groups[0][0] if groups else "分组全量账号"
    groups[:] = [(label, list(accounts))]
    allowed = set(accounts)
    bans = ban_result_cache.get(f"ban_check_result_{group}")
    if bans is not None:
        for result in bans:
            rows = [row for row in result["account_list"] if row["account_name"] in allowed]
            result.update(account_list=rows, total_count=len(rows),
                          normal_count=sum(row["status"] == "✅ 正常" for row in rows),
                          temp_ban_count=sum(row["status"] == "⚠️ 临时封禁" for row in rows),
                          perm_ban_count=sum(row["status"] == "❌ 永久封禁" for row in rows))
    ranks = rank_result_cache.get(f"rank_check_result_{group}")
    if ranks:
        rows = [row for row in ranks.get("rank_list", []) if row["account_name"] in allowed]
        for index, row in enumerate(rows, 1):
            row["rank"] = index
        ranks.update(rank_list=rows, total_count=len(rows))
    baseline = last_rank_cache.get(f"last_rank_result_{group}")
    if baseline:
        baseline["first_rank_map"] = {name: points for name, points in baseline.get("first_rank_map", {}).items() if name in allowed}


async def _save(group, accounts):
    # 文件写入在工作线程完成；内存更新仍在事件循环内执行。
    # _write_accounts 保留同步入口，供独立工具使用。
    path = _get_file_path(group)
    write = asyncio.create_task(asyncio.to_thread(_atomic_write_only, path, accounts))
    try:
        await asyncio.shield(write)
    except asyncio.CancelledError:
        await write
        _sync_memory(group, accounts)
        raise
    _sync_memory(group, accounts)


def _atomic_write_only(path, accounts):
    atomic_write(path, "\n".join(accounts) + ("\n" if accounts else ""))


def _result(accounts, **extra):
    return {"accounts": accounts, "count": len(accounts), **extra}


@router.get("/{group}", response_model=BaseResponse)
async def get_accounts(group: ActiveGroup):
    path = _get_file_path(group)
    async with _GROUP_LOCKS[group]:
        accounts = await asyncio.to_thread(_read_accounts, path)
        _sync_memory(group, accounts)
    return BaseResponse(data={"group": public_group(group), **_result(accounts)})


@router.post("/{group}/add", response_model=BaseResponse, dependencies=[Depends(require_admin)])
async def add_account(group: ActiveGroup, req: AddAccountRequest):
    path = _get_file_path(group)
    async with _GROUP_LOCKS[group]:
        accounts = await asyncio.to_thread(_read_accounts, path)
        if req.account in accounts:
            raise HTTPException(status_code=409, detail="该游戏 ID 已存在")
        accounts.append(req.account)
        await _save(group, accounts)
    logger.info("[%s] 新增游戏 ID: %s", GUILD_NAMES[group], req.account)
    return BaseResponse(msg="已添加并立即生效", data=_result(accounts))


@router.post("/{group}/batch-add", response_model=BaseResponse, dependencies=[Depends(require_admin)])
async def batch_add_accounts(group: ActiveGroup, req: BatchDeleteRequest):
    path = _get_file_path(group)
    async with _GROUP_LOCKS[group]:
        accounts = await asyncio.to_thread(_read_accounts, path)
        existing = set(accounts)
        added = [name for name in req.accounts if name not in existing]
        existed = [name for name in req.accounts if name in existing]
        accounts.extend(added)
        await _save(group, accounts)
    logger.info("[%s] 批量新增游戏 ID: %d 个，重复 %d 个", GUILD_NAMES[group], len(added), len(existed))
    return BaseResponse(msg=f"已新增 {len(added)} 个，跳过重复 {len(existed)} 个", data=_result(accounts, added=added, existed=existed))


@router.delete("/{group}/{account}", response_model=BaseResponse, dependencies=[Depends(require_admin)])
async def delete_account(group: ActiveGroup, account: str):
    path = _get_file_path(group)
    async with _GROUP_LOCKS[group]:
        accounts = await asyncio.to_thread(_read_accounts, path)
        if account not in accounts:
            raise HTTPException(status_code=404, detail="游戏 ID 不存在")
        accounts.remove(account)
        await _save(group, accounts)
    logger.info("[%s] 删除游戏 ID: %s", GUILD_NAMES[group], account)
    return BaseResponse(msg="已删除并立即生效", data=_result(accounts))


@router.post("/{group}/batch-delete", response_model=BaseResponse, dependencies=[Depends(require_admin)])
async def batch_delete_accounts(group: ActiveGroup, req: BatchDeleteRequest):
    path = _get_file_path(group)
    async with _GROUP_LOCKS[group]:
        accounts = await asyncio.to_thread(_read_accounts, path)
        existing, removed = set(accounts), set(req.accounts)
        deleted = [name for name in req.accounts if name in existing]
        not_found = [name for name in req.accounts if name not in existing]
        accounts = [name for name in accounts if name not in removed]
        await _save(group, accounts)
    logger.info("[%s] 批量删除游戏 ID: %d 个", GUILD_NAMES[group], len(deleted))
    return BaseResponse(msg=f"已删除 {len(deleted)} 个", data=_result(accounts, deleted=deleted, not_found=not_found))


@router.put("/{group}/{account}", response_model=BaseResponse, dependencies=[Depends(require_admin)])
async def rename_account(group: ActiveGroup, account: str, req: RenameAccountRequest):
    path = _get_file_path(group)
    async with _GROUP_LOCKS[group]:
        accounts = await asyncio.to_thread(_read_accounts, path)
        if account not in accounts:
            raise HTTPException(status_code=404, detail="原游戏 ID 不存在")
        if req.new_account != account and req.new_account in accounts:
            raise HTTPException(status_code=409, detail="新游戏 ID 已存在")
        accounts[accounts.index(account)] = req.new_account
        await _save(group, accounts)
    logger.info("[%s] 修改游戏 ID: %s → %s", GUILD_NAMES[group], account, req.new_account)
    return BaseResponse(msg="已修改并立即生效", data=_result(accounts))
