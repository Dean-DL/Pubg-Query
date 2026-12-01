import asyncio
from contextlib import suppress
from app.paths import DESKTOP
from app.config import API_KEYS, GLOBAL_CONFIG
from app.guilds import ACTIVE_GROUPS, task_label
from app.core.ban_check import run_ban_check
from app.core.rank_check import run_rank_check
from app.utils.logger import logger

# 循环控制：用于优雅停止
_stop_event = asyncio.Event()
_loop_task = None

def _round_wait_seconds():
    return max(1.0, float(GLOBAL_CONFIG.get("scheduler", {}).get("interval_hours", 2)) * 3600)


async def _full_task_round():
    """按公会先检测封禁再更新排行，复用刚获得的资料及段位缓存。"""
    logger.info("⏰ 开始执行全量检测任务")
    gap = max(0.0, float(GLOBAL_CONFIG.get("scheduler", {}).get("task_gap_seconds", 0)))
    # A stable round snapshot: groups created mid-round join the following round.
    for group in tuple(ACTIVE_GROUPS):
        for kind, runner in (("ban", run_ban_check), ("rank", run_rank_check)):
            ok, _ = await runner(f"{kind}_{group}")
            if not ok:
                logger.warning("%s 执行失败，继续处理其他任务", task_label(f"{kind}_{group}"))
        if gap:
            await asyncio.sleep(gap)
    logger.info("⏰ 全量检测任务执行完成")


async def _forever_loop():
    """跑完一轮后按 interval_hours 等待，避免持续重复扫描。"""
    while not _stop_event.is_set():
        try:
            await _full_task_round()
        except Exception as e:
            logger.exception(f"❌ 全量任务执行异常，将等待后重试: {e}")

        wait_seconds = _round_wait_seconds()
        logger.info(f"⏳ 本轮任务结束，等待 {wait_seconds} 秒后开启下一轮")
        try:
            await asyncio.wait_for(_stop_event.wait(), timeout=wait_seconds)
        except asyncio.TimeoutError:
            # 超时说明没收到停止信号，继续下一轮
            continue
        # 收到停止信号，退出循环
        break

    logger.info("🛑 永久循环已停止")


def init_scheduler():
    """初始化（兼容原接口，保留开关配置）"""
    enable_auto_task = GLOBAL_CONFIG.get("scheduler", {}).get("enable_auto_task", True)
    if not enable_auto_task:
        logger.info("自动循环任务已关闭")
        return
    logger.info(f"✅ 循环任务初始化完成，轮间等待 {_round_wait_seconds()} 秒")


def start_scheduler():
    """启动永久循环任务"""
    global _loop_task
    if DESKTOP and not API_KEYS:
        return
    if not GLOBAL_CONFIG.get("scheduler", {}).get("enable_auto_task", True):
        return
    if _loop_task and not _loop_task.done():
        logger.info("循环任务已在运行中，无需重复启动")
        return

    _stop_event.clear()
    _loop_task = asyncio.create_task(_forever_loop())
    logger.info("✅ 永久循环调度器已启动")


async def shutdown_scheduler():
    """优雅停止循环"""
    global _loop_task
    if _loop_task and not _loop_task.done():
        _stop_event.set()
        _loop_task.cancel()
        with suppress(asyncio.CancelledError):
            await _loop_task
        _loop_task = None
        logger.info("✅ 永久循环调度器已关闭")
    else:
        logger.info("调度器未运行，无需关闭")
