import os
import psutil
import time
import asyncio
from functools import lru_cache
from collections import deque
from fastapi import APIRouter, Query, Depends
from app.models.response import BaseResponse
from app.config import API_KEYS, ACCOUNT_LISTS, BASE_DIR, GLOBAL_CONFIG
from app.paths import RESOURCE_ROOT
from app.guilds import ACTIVE_GROUPS
from app.core.auth import require_admin
from app.core.ban_check import get_ban_task_status, get_cached_ban_result
from app.core.rank_check import get_rank_task_status, get_cached_rank_result
from app.utils.logger import logger
from app.utils.limiter import get_rate_limit_status
from app.utils.storage import read_json_list

router = APIRouter(prefix="/system")

# 应用启动时间
START_TIME = time.time()

@router.get("/status", summary="获取系统状态", response_model=BaseResponse)
async def get_system_status():
    # CPU使用率
    cpu_usage = psutil.cpu_percent(interval=None)
    # 内存使用率
    memory = psutil.virtual_memory()
    memory_usage = memory.percent
    # 磁盘使用率
    disk = psutil.disk_usage('/')
    disk_usage = disk.percent
    # API Key数量
    api_keys_count = len(API_KEYS)
    # 总账号数
    total_accounts = sum(len(set(name for _, names in groups for name in names))
                         for groups in ACCOUNT_LISTS.values())
    # 最后任务执行时间
    last_task_times = []
    for task_key in [f"{kind}_{group}" for group in ACTIVE_GROUPS for kind in ("ban", "rank")]:
        if task_key.startswith("ban_"):
            status = get_ban_task_status(task_key)
        else:
            status = get_rank_task_status(task_key)
        if status.get("last_run_time"):
            last_task_times.append(status["last_run_time"])
    for group in ACTIVE_GROUPS:
        last_task_times.extend(result["update_time"] for result in get_cached_ban_result(f"ban_{group}") if result.get("update_time"))
        ranked = get_cached_rank_result(f"rank_{group}")
        if ranked.get("update_time"):
            last_task_times.append(ranked["update_time"])
    last_task_time = max(last_task_times) if last_task_times else "从未执行"
    # 运行时间
    uptime_seconds = time.time() - START_TIME
    days = int(uptime_seconds // 86400)
    hours = int((uptime_seconds % 86400) // 3600)
    minutes = int((uptime_seconds % 3600) // 60)
    uptime = f"{days}天{hours}小时{minutes}分钟" if days > 0 else f"{hours}小时{minutes}分钟"
    
    return BaseResponse(data={
        "cpu_usage": cpu_usage,
        "memory_usage": memory_usage,
        "disk_usage": disk_usage,
        "api_keys_count": api_keys_count,
        "total_accounts": total_accounts,
        "last_task_time": last_task_time,
        "uptime": uptime,
        "api_rate_limits": get_rate_limit_status(),
        "version": "2.6.0",
        "auto_task_enabled": GLOBAL_CONFIG.get("scheduler", {}).get("enable_auto_task", True),
        "interval_hours": GLOBAL_CONFIG.get("scheduler", {}).get("interval_hours", 2),
    })

@router.get("/logs", summary="获取最新日志", response_model=BaseResponse, dependencies=[Depends(require_admin)])
async def get_latest_logs(lines: int = Query(100, ge=1, le=1000)):
    return await asyncio.to_thread(_read_latest_logs, lines)


def _read_latest_logs(lines):
    log_dir = os.path.join(BASE_DIR, "logs")
    log_files = [f for f in os.listdir(log_dir) if f.startswith("app_") and f.endswith(".log")]
    if not log_files:
        return BaseResponse(data={"file": "", "lines": []})
    # 取最新的日志文件
    latest_log = sorted(log_files)[-1]
    log_path = os.path.join(log_dir, latest_log)
    try:
        with open(log_path, 'r', encoding='utf-8') as f:
            latest_lines = list(deque(f, maxlen=lines))
            return BaseResponse(data={"file": latest_log, "lines": latest_lines})
    except Exception as e:
        logger.error(f"读取日志失败: {e}")
        return BaseResponse(code=500, msg="读取日志失败", data=[])


@lru_cache(maxsize=1)
def _read_changes(path, modified_ns):
    return read_json_list(path)


@router.get("/changelog", response_model=BaseResponse)
async def get_changelog():
    path = RESOURCE_ROOT / "CHANGELOG.json"
    def read():
        return _read_changes(path, os.stat(path).st_mtime_ns)
    try:
        return BaseResponse(data=await asyncio.to_thread(read))
    except (OSError, ValueError):
        return BaseResponse(code=503, msg="更新记录暂时不可用", data=[])
