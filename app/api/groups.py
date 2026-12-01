"""Persistent account-group creation; names never become filesystem paths."""
import asyncio
import json
import os
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator

from app import config
from app.core.auth import require_admin
from app.guilds import GUILDS, DEFAULT_GUILDS, custom_group, name_identity, normalize_group_name, register_group
from app.models.response import BaseResponse
from app.utils.storage import atomic_write, read_json_list

router = APIRouter(prefix="/groups")
_registry_lock = asyncio.Lock()


class CreateGroupRequest(BaseModel):
    name: str
    _normalize = field_validator("name")(normalize_group_name)


def _public(guild):
    return {"key": guild["key"], "name": guild["name"]}


def _commit_group(guild):
    path = os.path.join(config.CONFIG_DIR, "groups.json")
    # Do not overwrite externally changed or damaged registry contents.
    disk = read_json_list(path)
    expected = [_public(item) for item in GUILDS[len(DEFAULT_GUILDS):]]
    if disk != expected:
        raise ValueError("分组配置已在外部修改，请重新加载服务后再创建")
    account_path = os.path.join(config.CONFIG_DIR, guild["file"])
    if os.path.exists(account_path):
        raise ValueError("分组名单文件已存在，请重试")
    atomic_write(account_path, "")
    try:
        atomic_write(path, json.dumps([*disk, _public(guild)], ensure_ascii=False, indent=2) + "\n")
    except BaseException:
        # Only our new empty, unregistered file is removed on commit failure.
        os.unlink(account_path)
        raise


def _publish(guild):
    config.ACCOUNT_LISTS[guild["storage"]] = [(guild["name"] + "全量账号", [])]
    register_group(guild)


@router.get("", response_model=BaseResponse)
async def list_groups():
    return BaseResponse(data=[_public(guild) for guild in GUILDS])


@router.post("", status_code=201, response_model=BaseResponse, dependencies=[Depends(require_admin)])
async def create_group(req: CreateGroupRequest):
    async with _registry_lock:
        if any(name_identity(guild["name"]) == name_identity(req.name) for guild in GUILDS):
            raise HTTPException(status_code=409, detail="分组名称已存在")
        guild = custom_group("g" + uuid4().hex[:16], req.name)
        write = asyncio.create_task(asyncio.to_thread(_commit_group, guild))
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError:
            await write
            _publish(guild)
            raise
        except (OSError, ValueError):
            raise HTTPException(status_code=503, detail="分组保存失败，原有分组未修改，请检查配置目录和分组文件")
        _publish(guild)
    return BaseResponse(msg="分组已创建", data=_public(guild))
