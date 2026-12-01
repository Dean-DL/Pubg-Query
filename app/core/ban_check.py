import asyncio
from datetime import datetime
from typing import List, Dict, Tuple
from app.config import ACCOUNT_LISTS
from app.guilds import ACTIVE_GROUPS, task_label
from app.core.pubg_client import create_client_pool, BATCH_SIZE
from app.core.http import http_session
from app.core.player_service import get_player_details
from app.utils.cache import ban_result_cache, player_base_cache
from app.utils.logger import logger
from app.core.locks import TASK_RUNNING_LOCK
from app.core.results_store import persist_results

def _new_task_info(group):
    return {
        "lock": asyncio.Lock(),
        "status": {"last_run_time": "", "last_run_status": "未执行", "is_running": False},
        "progress": 0,
        "progress_lock": asyncio.Lock(),
        "cache_key": f"ban_check_result_{group}",
        "account_groups": ACCOUNT_LISTS[group],
    }


_TASK_INFO = {f"ban_{group}": _new_task_info(group) for group in ACTIVE_GROUPS}


def _task_info(task_key):
    group = task_key.removeprefix("ban_")
    if task_key != f"ban_{group}" or group not in ACTIVE_GROUPS:
        raise KeyError(task_key)
    if task_key not in _TASK_INFO:
        _TASK_INFO[task_key] = _new_task_info(group)
    return _TASK_INFO[task_key]

async def run_ban_check(task_key="ban_hwx") -> Tuple[bool, List[Dict]]:
    info = _task_info(task_key)
    async with TASK_RUNNING_LOCK:
        async with info["lock"]:
            account_groups = [(group, list(accounts)) for group, accounts in info["account_groups"]]
            info["progress"] = 0
            info["status"]["is_running"] = True
            info["status"]["last_run_status"] = "运行中"
            start_time = datetime.now()
            logger.info(f"🔄 开始执行{task_label(task_key)}封禁检测")
            all_group_results = []
            try:
                all_accounts = list(dict.fromkeys(acc for _, accounts in account_groups for acc in accounts))
                total = len(all_accounts)
                if total == 0:
                    logger.warning(f"没有待检测的账号 ({task_label(task_key)})")
                    info["status"]["last_run_status"] = "无账号"
                    info["status"]["is_running"] = False
                    info["progress"] = 100
                    ban_result_cache.set(info["cache_key"], [])
                    return True, []
                async with http_session() as session:
                    clients = await create_client_pool(session)
                    n_clients = len(clients)
                    batches = [all_accounts[i:i + BATCH_SIZE] for i in range(0, total, BATCH_SIZE)]
                    total_batches = len(batches)
                    semaphore = asyncio.Semaphore(n_clients)
                    completed_batches = 0
                    logger.info(f"拆分批次完成，共 {total_batches} 个批次，总账号数 {total}")

                    async def process_batch(batch_idx, batch_names):
                        nonlocal completed_batches
                        async with semaphore:
                            client_batch = clients[batch_idx % n_clients]
                            logger.info(f"处理批次 {batch_idx+1}/{total_batches}，账号数: {len(batch_names)}")
                            ban_results = await client_batch.get_batch_ban_status(batch_names)

                            async def process_single_account(name):
                                try:
                                    status = ban_results.get(name, "❓ 检测失败")
                                    data = player_base_cache.get(name)
                                    success = data is not None
                                    clan_name = "无"
                                    survival_level = "未获取"
                                    rank_tier = "未获取"
                                    latest_match = "无数据"
                                    if success:
                                        details = await get_player_details(clients, batch_idx, data)
                                        clan_name = details["clan_name"]
                                        survival_level = details["survival_level"]
                                        rank_tier = details["rank_tier"]
                                        latest_match = details["latest_match"]
                                    return {
                                        "account_name": name,
                                        "status": status,
                                        "clan_name": clan_name,
                                        "survival_level": survival_level,
                                        "rank_tier": rank_tier,
                                        "latest_match": latest_match
                                    }
                                except Exception as e:
                                    logger.error(f"账号 {name} 处理失败: {e}")
                                    return {
                                        "account_name": name,
                                        "status": "处理失败",
                                        "clan_name": "无",
                                        "survival_level": "未获取",
                                        "rank_tier": "未获取",
                                        "latest_match": "无数据"
                                    }

                            batch_tasks = [process_single_account(name) for name in batch_names]
                            batch_result = await asyncio.gather(*batch_tasks)
                            async with info["progress_lock"]:
                                completed_batches += 1
                                info["progress"] = int(completed_batches / total_batches * 100)
                                logger.info(f"批次 {batch_idx+1}/{total_batches} 处理完成，当前进度: {info['progress']}%")
                            return batch_result

                    batch_tasks = [process_batch(i, batch) for i, batch in enumerate(batches)]
                    batch_results_list = await asyncio.gather(*batch_tasks)
                all_results = []
                for batch_res in batch_results_list:
                    all_results.extend(batch_res)

                for group_name, accounts in account_groups:
                    account_set = set(accounts)
                    group_accounts = [item for item in all_results if item["account_name"] in account_set]
                    total_count = len(group_accounts)
                    normal_count = sum(1 for item in group_accounts if "✅ 正常" in item["status"])
                    temp_ban_count = sum(1 for item in group_accounts if "⚠️ 临时封禁" in item["status"])
                    perm_ban_count = sum(1 for item in group_accounts if "❌ 永久封禁" in item["status"])
                    group_result = {
                        "group_name": group_name,
                        "account_list": group_accounts,
                        "total_count": total_count,
                        "normal_count": normal_count,
                        "temp_ban_count": temp_ban_count,
                        "perm_ban_count": perm_ban_count,
                        "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    }
                    all_group_results.append(group_result)

                ban_result_cache.set(info["cache_key"], all_group_results)
                await persist_results({info["cache_key"]: all_group_results})
                info["status"]["last_run_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                info["status"]["last_run_status"] = "执行成功"
                total_time = (datetime.now() - start_time).total_seconds()
                logger.info(f"✅ {task_label(task_key)}封禁检测完成，总耗时: {total_time:.1f} 秒")
                info["progress"] = 100
                return True, all_group_results
            except asyncio.CancelledError:
                info["status"]["last_run_status"] = "已取消"
                info["progress"] = 0
                raise
            except Exception as e:
                logger.error(f"❌ {task_label(task_key)}封禁检测执行失败: {e}")
                info["status"]["last_run_status"] = f"执行失败: {str(e)[:100]}"
                info["progress"] = 0
                if all_group_results:
                    ban_result_cache.set(info["cache_key"], all_group_results)
                return False, all_group_results
            finally:
                info["status"]["is_running"] = False

def get_ban_task_status(task_key="ban_hwx") -> Dict:
    return _task_info(task_key)["status"]

def get_cached_ban_result(task_key="ban_hwx") -> List[Dict]:
    info = _task_info(task_key)
    cache_key = info["cache_key"]
    cached = ban_result_cache.get(cache_key)
    allowed = {account for _, accounts in info["account_groups"] for account in accounts}
    results = []
    for result in cached or []:
        rows = [row for row in result["account_list"] if row["account_name"] in allowed]
        results.append({**result, "account_list": rows, "total_count": len(rows),
            "normal_count": sum(row["status"] == "✅ 正常" for row in rows),
            "temp_ban_count": sum(row["status"] == "⚠️ 临时封禁" for row in rows),
            "perm_ban_count": sum(row["status"] == "❌ 永久封禁" for row in rows)})
    return results

def get_ban_task_progress(task_key="ban_hwx") -> int:
    return _task_info(task_key)["progress"]
