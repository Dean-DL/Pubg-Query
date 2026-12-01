import asyncio
from datetime import datetime
from typing import Dict, Tuple

from app.config import ACCOUNT_LISTS
from app.guilds import ACTIVE_GROUPS, task_label
from app.core.pubg_client import create_client_pool, prefetch_players
from app.core.http import http_session
from app.utils.cache import rank_result_cache, last_rank_cache
from app.utils.logger import logger
from app.core.locks import TASK_RUNNING_LOCK
from app.core.results_store import persist_results

def _new_task_info(group):
    return {
        "lock": asyncio.Lock(),
        "status": {"last_run_time": "", "last_run_status": "未执行", "is_running": False},
        "progress": 0,
        "cache_key": f"rank_check_result_{group}",
        "last_cache_key": f"last_rank_result_{group}",
        "account_groups": ACCOUNT_LISTS[group],
    }


_RANK_TASK_INFO = {f"rank_{group}": _new_task_info(group) for group in ACTIVE_GROUPS}


def _task_info(task_key):
    group = task_key.removeprefix("rank_")
    if task_key != f"rank_{group}" or group not in ACTIVE_GROUPS:
        raise KeyError(task_key)
    if task_key not in _RANK_TASK_INFO:
        _RANK_TASK_INFO[task_key] = _new_task_info(group)
    return _RANK_TASK_INFO[task_key]

async def run_rank_check(task_key="rank_hwx") -> Tuple[bool, Dict]:
    info = _task_info(task_key)

    async with TASK_RUNNING_LOCK:
        async with info["lock"]:
            account_groups = [(group, list(accounts)) for group, accounts in info["account_groups"]]
            info["progress"] = 0
            info["status"]["is_running"] = True
            info["status"]["last_run_status"] = "运行中"
            start_time = datetime.now()
            logger.info(f"🔄 开始执行{task_label(task_key)}段位排行检测")

            try:
                # 读取当天的首次基准数据
                cached_data = last_rank_cache.get(info["last_cache_key"]) or {}
                today_str = datetime.now().strftime("%Y-%m-%d")
                saved_date = cached_data.get("date", "")
                # 如果缓存日期不是今天，或者没有缓存数据，则以本次作为当天基准
                if saved_date != today_str:
                    logger.info(f"📌 {task_label(task_key)} 当天首次执行，建立基准")
                    first_rank_map = {}  # 无历史，所有账号变化为0
                    is_first_today = True
                else:
                    first_rank_map = cached_data.get("first_rank_map", {})
                    is_first_today = False

                all_accounts = list(dict.fromkeys(acc for _, accounts in account_groups for acc in accounts))
                total = len(all_accounts)
                if total == 0:
                    logger.warning(f"没有待检测的账号 ({task_label(task_key)})")
                    info["status"]["last_run_status"] = "无账号"
                    info["status"]["is_running"] = False
                    info["progress"] = 100
                    rank_result_cache.set(info["cache_key"], {})
                    return True, {}

                async with http_session() as session:
                    clients = await create_client_pool(session)
                    players, failures = await prefetch_players(clients, all_accounts)
                    await clients[0].get_current_season_id()
                    logger.info("✅ 赛季ID已缓存")
                    semaphore = asyncio.Semaphore(len(clients))
                    completed_accounts = 0

                    async def process_account(idx, account):
                        nonlocal completed_accounts
                        async with semaphore:
                            client = clients[idx % len(clients)]
                            if account in failures:
                                success, data = False, failures[account]
                            else:
                                success, data = True, players[account]
                            if not success:
                                res = {
                                    "account_name": account,
                                    "rank_tier": str(data),
                                    "rank_point": "0",
                                    "rank_change": 0
                                }
                            else:
                                account_id = data["id"]
                                tier_str, point_str = await client.get_player_ranked_info(account_id)
                                logger.info(f"[{idx+1}/{total}] {account} 完成 | 段位: {tier_str} | 分数: {point_str}")
                                # 计算变化值：如果是当天首次执行，变化为0；否则与当天基准比较
                                if is_first_today or account not in first_rank_map or tier_str in ("未获取", "解析失败"):
                                    rank_change = 0
                                else:
                                    last_point = first_rank_map.get(account, "0")
                                    current_point = point_str if point_str.isdigit() else "0"
                                    rank_change = int(current_point) - int(last_point)
                                res = {
                                    "account_name": account,
                                    "rank_tier": tier_str,
                                    "rank_point": point_str,
                                    "rank_change": rank_change
                                }
                            completed_accounts += 1
                            info["progress"] = int(completed_accounts / total * 100)
                            return res

                    tasks = [process_account(i, acc) for i, acc in enumerate(all_accounts)]
                    results_list = await asyncio.gather(*tasks)

                sorted_list = sorted(
                    results_list,
                    key=lambda x: int(x["rank_point"]) if x["rank_point"].isdigit() else 0,
                    reverse=True
                )
                for idx, item in enumerate(sorted_list, 1):
                    item["rank"] = idx

                final_result = {
                    "rank_list": sorted_list,
                    "total_count": len(sorted_list),
                    "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                }

                # 保存当前结果到显示缓存
                rank_result_cache.set(info["cache_key"], final_result)

                # 更新当天基准数据
                # 如果是当天首次，则用本次结果建立基准
                if is_first_today:
                    today_first_map = {}
                    for item in sorted_list:
                        if item["rank_tier"] in ("未获取", "解析失败") or item["account_name"] in failures:
                            continue
                        try:
                            today_first_map[item["account_name"]] = int(item["rank_point"])
                        except (ValueError, KeyError):
                            today_first_map[item["account_name"]] = 0
                    last_rank_cache.set(info["last_cache_key"], {
                        "date": today_str,
                        "first_rank_map": today_first_map
                    })
                else:
                    # 首次查询失败或新加入的账号，在首次成功取得段位时建立基准。
                    for item in sorted_list:
                        name = item["account_name"]
                        if name not in first_rank_map and name not in failures and item["rank_tier"] not in ("未获取", "解析失败"):
                            first_rank_map[name] = int(item["rank_point"])

                info["status"]["last_run_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                await persist_results({info["cache_key"]: final_result,
                    info["last_cache_key"]: last_rank_cache.get(info["last_cache_key"]) or {}})
                info["status"]["last_run_status"] = "执行成功"
                total_time = (datetime.now() - start_time).total_seconds()
                logger.info(f"✅ {task_label(task_key)}段位排行检测完成，总耗时: {total_time:.1f} 秒")
                info["progress"] = 100
                return True, final_result

            except asyncio.CancelledError:
                info["status"]["last_run_status"] = "已取消"
                info["progress"] = 0
                raise
            except Exception as e:
                logger.error(f"❌ {task_label(task_key)}段位排行检测执行失败: {e}")
                info["status"]["last_run_status"] = f"执行失败: {str(e)[:100]}"
                info["progress"] = 0
                return False, {}
            finally:
                info["status"]["is_running"] = False


def get_rank_task_status(task_key="rank_hwx") -> Dict:
    return _task_info(task_key)["status"]

def get_cached_rank_result(task_key="rank_hwx") -> Dict:
    info = _task_info(task_key)
    cache_key = info["cache_key"]
    cached = rank_result_cache.get(cache_key)
    if not cached:
        return {}
    allowed = {account for _, accounts in info["account_groups"] for account in accounts}
    rows = [dict(row) for row in cached.get("rank_list", []) if row["account_name"] in allowed]
    for index, row in enumerate(rows, 1):
        row["rank"] = index
    return {**cached, "rank_list": rows, "total_count": len(rows)}

def get_rank_task_progress(task_key="rank_hwx") -> int:
    return _task_info(task_key)["progress"]
