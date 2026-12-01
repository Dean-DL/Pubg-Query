import asyncio
from contextlib import suppress
from datetime import datetime
from uuid import uuid4
from fastapi import APIRouter, HTTPException, Request, Depends
from app.core.auth import require_admin
from app.guilds import ACTIVE_GROUPS, public_group, task_label
from app.models.request import TaskTriggerRequest
from app.models.response import BaseResponse
from app.core.ban_check import run_ban_check, get_ban_task_status, get_ban_task_progress
from app.core.rank_check import run_rank_check, get_rank_task_status, get_rank_task_progress
from app.utils.logger import logger
from app.core.locks import TASK_RUNNING_LOCK
from app.config import API_KEYS
from app.paths import DESKTOP

router = APIRouter(prefix="/task")
_manual_task = None
_job = {}
_manual_control_lock = asyncio.Lock()

TASK_MAP = {
    f"{kind}_{group}": (f"{kind}_{group}", runner)
    for group in ACTIVE_GROUPS
    for kind, runner in (("ban", run_ban_check), ("rank", run_rank_check))
}


def _normalize_task_type(value):
    value = value.strip().lower()
    return value[:-4] + "_hwx" if value.endswith("_7xi") else value


def _select_tasks(task_type):
    # setdefault preserves running task identities and independent test runners.
    for group in ACTIVE_GROUPS:
        for kind, runner in (("ban", run_ban_check), ("rank", run_rank_check)):
            key = f"{kind}_{group}"
            TASK_MAP.setdefault(key, (key, runner))
    task_type = _normalize_task_type(task_type)
    if task_type in TASK_MAP and task_type.partition("_")[2] in ACTIVE_GROUPS:
        return [task_type]
    if task_type != "all" and (not task_type.startswith("all_") or task_type[4:] not in ACTIVE_GROUPS):
        raise HTTPException(status_code=400, detail="无效的任务类型")
    groups = tuple(ACTIVE_GROUPS) if task_type == "all" else (task_type[4:],)
    return [f"{kind}_{group}" for group in groups for kind in ("ban", "rank")]


async def _execute(selected):
    for selected_task in selected:
        key, func = TASK_MAP[selected_task]
        ok, _ = await func(key)
        if not ok:
            raise HTTPException(status_code=503, detail=f"{task_label(key)}执行失败，请查看任务状态")


async def _managed_execute(selected):
    _job["status"] = "running"
    try:
        await _execute(selected)
        _job.update(status="completed", message="检测完成，数据已更新")
    except asyncio.CancelledError:
        _job.update(status="cancelled", message="任务已取消")
        raise
    except Exception as exc:
        message = exc.detail if isinstance(exc, HTTPException) else "任务失败，请检查运行日志"
        _job.update(status="failed", message=message)
        logger.error("后台检测任务失败: %s", message)
    finally:
        _job["finished_at"] = datetime.now().isoformat(timespec="seconds")


async def shutdown_manual_task():
    global _manual_task
    async with _manual_control_lock:
        if _manual_task and not _manual_task.done():
            _manual_task.cancel()
            with suppress(asyncio.CancelledError):
                await _manual_task
            if _job.get("status") in ("queued", "running"):
                _job.update(status="cancelled", message="任务已取消")
        _manual_task = None


@router.post("/start", response_model=BaseResponse, status_code=202, dependencies=[Depends(require_admin)])
async def start_task(body: TaskTriggerRequest):
    if DESKTOP and not API_KEYS:
        raise HTTPException(503, "请在桌面启动窗口设置 PUBG API Key 后重新打开程序")
    global _manual_task
    task_type = _normalize_task_type(body.task_type)
    selected = _select_tasks(task_type)
    async with _manual_control_lock:
        if TASK_RUNNING_LOCK.locked() or (_manual_task and not _manual_task.done()):
            raise HTTPException(status_code=409, detail="已有检测任务运行中，请查看进度")
        _job.clear()
        _job.update(id=uuid4().hex, task_type=task_type.replace("_hwx", "_7xi"), status="queued", message="检测任务已提交",
                    started_at=datetime.now().isoformat(timespec="seconds"))
        _manual_task = asyncio.create_task(_managed_execute(selected))
    logger.info("提交后台检测任务: %s", task_type.replace("_hwx", "_7xi"))
    return BaseResponse(msg="检测已开始，可继续操作页面", data=dict(_job))


@router.post("/trigger", summary="手动触发检测任务", response_model=BaseResponse, dependencies=[Depends(require_admin)])
async def trigger_task(request: Request):
    try:
        body = await request.json()
    except:
        body = {}
    
    if not isinstance(body, dict) or not isinstance(body.get("task_type", ""), str):
        raise HTTPException(status_code=400, detail="task_type 必须是字符串")
    task_type = _normalize_task_type(body.get("task_type", ""))
    if not task_type:
        task_type = "all"
        
    logger.info("收到手动触发任务请求: %s", task_type.replace("_hwx", "_7xi"))
    
    selected = _select_tasks(task_type)
    
    if TASK_RUNNING_LOCK.locked() or (_manual_task and not _manual_task.done()):
        raise HTTPException(status_code=400, detail="当前有任务正在执行中，请稍后再试")

    try:
        await _execute(selected)
        return BaseResponse(msg="任务执行完成", data=None)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"手动触发任务失败: {e}")
        raise HTTPException(status_code=500, detail=f"任务执行失败: {str(e)}")


@router.post("/cancel", response_model=BaseResponse, dependencies=[Depends(require_admin)])
async def cancel_task():
    if not _manual_task or _manual_task.done():
        raise HTTPException(status_code=409, detail="当前没有可取消的手动任务")
    await shutdown_manual_task()
    return BaseResponse(msg="手动任务已取消", data=dict(_job))

@router.get("/status", summary="获取任务执行状态", response_model=BaseResponse)
async def get_task_status():
    return BaseResponse(data={"job": dict(_job), **{
        public_group(group): {
            "ban": dict(get_ban_task_status(f"ban_{group}")),
            "rank": dict(get_rank_task_status(f"rank_{group}")),
        } for group in ACTIVE_GROUPS
    }})


@router.get("/progress", summary="获取任务执行进度", response_model=BaseResponse)
async def get_task_progress():
    return BaseResponse(data={public_group(group): {
        "ban_progress": get_ban_task_progress(f"ban_{group}"),
        "rank_progress": get_rank_task_progress(f"rank_{group}"),
    } for group in ACTIVE_GROUPS})
