"""Cached guild overview and detail. Reading this API never calls PUBG."""
from fastapi import APIRouter, HTTPException
from app.config import ACCOUNT_LISTS
from app.guilds import GUILDS, GUILD_NAMES, storage_group, status_category
from app.models.response import BaseResponse
from app.core.ban_check import get_cached_ban_result
from app.core.rank_check import get_cached_rank_result

router = APIRouter(prefix="/clan")
COUNT_FIELDS = {"normal": "normal_count", "temp": "temp_ban_count",
                "perm": "perm_ban_count", "unknown": "unknown_count"}


def guild_overview(guild):
    group = guild["storage"]
    names = list(dict.fromkeys(name for _, accounts in ACCOUNT_LISTS[group] for name in accounts))
    results = get_cached_ban_result(f"ban_{group}")
    records = {row["account_name"]: row for result in results for row in result.get("account_list", [])}
    counts = dict.fromkeys(COUNT_FIELDS.values(), 0)
    for name in names:
        category = status_category(records.get(name, {}).get("status"))
        counts[COUNT_FIELDS[category]] += 1
    times = [result["update_time"] for result in results if result.get("update_time")]
    return {"key": guild["key"], "name": guild["name"], "total_count": len(names),
            **counts, "updated_at": max(times) if times else None,
            "has_results": any(name in records for name in names)}


@router.get("/overview", summary="账号分组与封禁状态统计", response_model=BaseResponse)
async def get_guild_overview():
    guilds = [guild_overview(guild) for guild in GUILDS]
    totals = {field: sum(guild[field] for guild in guilds)
              for field in ("total_count", *COUNT_FIELDS.values())}
    return BaseResponse(data={"guilds": guilds, "totals": totals})


def _resolve(group):
    try:
        return storage_group(group)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="分组不存在") from exc


def _public_bans(group):
    # Keep persisted records intact while showing the current public guild name.
    return [{**result, "group_name": GUILD_NAMES[group]}
            for result in get_cached_ban_result(f"ban_{group}")]


@router.get("/ban-list", include_in_schema=False, response_model=BaseResponse)
async def get_clan_ban_list():
    return BaseResponse(data=_public_bans("hwx"))


@router.get("/rank-list", include_in_schema=False, response_model=BaseResponse)
async def get_clan_rank_list():
    return BaseResponse(data=get_cached_rank_result("rank_hwx"))


@router.get("/ban-list-{group}", summary="获取已登记分组的封禁检测结果", response_model=BaseResponse)
async def get_guild_bans(group: str):
    return BaseResponse(data=_public_bans(_resolve(group)))


@router.get("/rank-list-{group}", summary="获取已登记分组的段位排行", response_model=BaseResponse)
async def get_guild_ranks(group: str):
    return BaseResponse(data=get_cached_rank_result(f"rank_{_resolve(group)}"))
