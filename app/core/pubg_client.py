import aiohttp
import asyncio
from datetime import datetime, timedelta
from typing import Dict, List, Tuple, Optional, Union
from collections import Counter
from contextlib import AsyncExitStack
from urllib.parse import urlsplit
import random

from app.config import (
    API_KEYS, GLOBAL_CONFIG, BAN_STATUS_MAP,
    RANK_TIER_MAP, MATCH_MODE_CN_MAP
)
from app.utils.cache import (
    season_cache, clan_cache, player_base_cache, player_id_cache,
    ranked_cache, survival_cache, match_cache, resource_lock,
)
from app.utils.limiter import get_key_limiter, KeyUnavailableError
from app.utils.logger import logger

# 固定配置
PLATFORM = "steam"
BASE_URL = f"https://api.pubg.com/shards/{PLATFORM}"
API_TIMEOUT = GLOBAL_CONFIG.get("detection", {}).get("api_timeout", 15)
BAN_CHECK_TIMES = max(1, min(5, int(GLOBAL_CONFIG.get("detection", {}).get("ban_check_times", 3))))
BATCH_SIZE = max(1, min(10, int(GLOBAL_CONFIG.get("detection", {}).get("batch_size", 10))))
_match_semaphore = asyncio.Semaphore(8)
_pool_offset = 0

class PubgApiClient:
    def __init__(self, api_key: str, session: aiohttp.ClientSession):
        self.api_key = api_key
        self.session = session
        self.rate_limiter = get_key_limiter(api_key, GLOBAL_CONFIG.get("detection", {}))
        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/vnd.api+json"
        }
        # 把状态映射绑定到实例上，方便接口调用
        self.BAN_STATUS_MAP = BAN_STATUS_MAP

    async def _safe_request(self, url: str, params: Optional[Dict] = None) -> Tuple[bool, Union[Dict, str]]:
        """统一传输入口；按 Key 共享配额，重试也必须重新申请配额。"""
        parsed = urlsplit(url)
        # 只对白名单中的比赛详情请求免认证，防止 Key 被发往任意 URL。
        if parsed.scheme != "https" or parsed.netloc != "api.pubg.com":
            return False, "不支持的 API 地址"
        is_match = parsed.path.startswith(f"/shards/{PLATFORM}/matches/")
        last_error = "请求失败"
        for attempt in range(2):
            try:
                gate = _match_semaphore if is_match else self.rate_limiter.request_lock
                async with gate:
                    if not is_match:
                        await self.rate_limiter.acquire()
                    async with self.session.get(
                        url, params=params,
                        headers={"Accept": "application/vnd.api+json"} if is_match else self.headers,
                        timeout=API_TIMEOUT, allow_redirects=False,
                    ) as resp:
                        if not is_match:
                            self.rate_limiter.observe(resp.status, resp.headers)
                        last_error = f"PUBG API HTTP {resp.status}"
                        if resp.status == 200:
                            return True, await resp.json()
                        if resp.status == 429:
                            logger.warning("PUBG API 返回 429，已启用共享冷却")
                            # 不受 Key 配额约束的接口仍可能被上游临时限制。
                            if is_match:
                                return False, last_error
                        elif resp.status < 500:
                            return False, last_error
                # 在响应连接与 Key 锁释放后退避，避免占用连接池。
            except KeyUnavailableError as exc:
                return False, str(exc)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
                # 不将包含 URL/请求信息的异常对象输出到 API 响应或日志。
                last_error = f"请求异常: {type(exc).__name__}"
            if attempt == 0:
                await asyncio.sleep(1.0 + random.uniform(0.0, 0.5))
        return False, last_error

    async def _cached_request(self, url, cache, key, params=None):
        cached = cache.get(key)
        if cached is not None:
            return True, cached
        async with resource_lock((url, key)):
            cached = cache.get(key)
            if cached is not None:
                return True, cached
            ok, data = await self._safe_request(url, params)
            if ok:
                cache.set(key, data)
            return ok, data

    @staticmethod
    def _cache_player(player):
        player_base_cache.set(player["attributes"]["name"], player)
        player_id_cache.set(player["id"], player)

    async def get_current_season_id(self) -> str:
        """获取当前赛季ID，带缓存"""
        cached = season_cache.get("current_season")
        if cached:
            return cached
        ok, data = await self._cached_request(f"{BASE_URL}/seasons", season_cache, "seasons")
        if not ok:
            raise Exception(f"获取赛季失败: {data}")
        season = next(s for s in data["data"] if s["attributes"]["isCurrentSeason"])
        season_id = season["id"]
        season_cache.set("current_season", season_id)
        return season_id

    async def get_player_base_info(self, player_name: str) -> Tuple[bool, Union[Dict, str]]:
        """获取玩家基础信息，合并同一玩家的并发查询。"""
        cached = player_base_cache.get(player_name)
        if cached:
            return True, cached
        async with resource_lock(("player", player_name)):
            cached = player_base_cache.get(player_name)
            if cached is not None:
                return True, cached
            ok, data = await self._safe_request(
                f"{BASE_URL}/players", {"filter[playerNames]": player_name})
            if not ok:
                return False, "账号不存在" if data == "PUBG API HTTP 404" else data
            if not data.get("data"):
                return False, "账号不存在"
            player_data = data["data"][0]
            self._cache_player(player_data)
            return True, player_data

    async def get_batch_player_base_info(self, player_names: List[str]) -> Tuple[bool, Union[Dict, str]]:
        """批量获取玩家基础信息，用于封禁检测"""
        names = list(dict.fromkeys(player_names))
        if not 1 <= len(names) <= 10:
            return False, "批量查询必须包含1至10个不同账号"
        ok, data = await self._safe_request(f"{BASE_URL}/players", {"filter[playerNames]": ",".join(names)})
        if ok:
            for player in data.get("data", []):
                self._cache_player(player)
        return ok, data

    async def get_clan_name(self, clan_id: str) -> str:
        """获取公会名称，带缓存"""
        if not clan_id or clan_id.strip() == "":
            return "无公会"
        cached = clan_cache.get(clan_id)
        if cached:
            return cached
        ok, data = await self._cached_request(f"{BASE_URL}/clans/{clan_id}", clan_cache, ("raw", clan_id))
        if not ok:
            return "获取失败"
        try:
            name = data["data"]["attributes"].get("clanTag", "无名称")
            clan_cache.set(clan_id, name)
            return name
        except:
            return "解析失败"

    async def get_player_survival_level(self, aid: str) -> str:
        """获取并缓存生存等级。"""
        ok, data = await self._cached_request(f"{BASE_URL}/players/{aid}/survival_mastery", survival_cache, aid)
        if not ok:
            return "未获取"
        try:
            attrs = data["data"]["attributes"]
            t, lvl = attrs.get("tier"), attrs.get("level")
            return f"{t}段 {lvl}级" if isinstance(t, (int, float)) and isinstance(lvl, (int, float)) else "未获取"
        except:
            return "未获取"

    async def get_player_ranked_info(self, account_id: str) -> Tuple[str, str]:
        """按玩家和赛季缓存段位及分数。"""
        if not account_id:
            return "未获取", "0"
        try:
            season_id = await self.get_current_season_id()
        except Exception:
            return "未获取", "0"
        url = f"{BASE_URL}/players/{account_id}/seasons/{season_id}/ranked"
        success, data = await self._cached_request(url, ranked_cache, (account_id, season_id))
        if not success:
            return "未获取", "0"
        try:
            modes = data["data"]["attributes"]["rankedGameModeStats"]
            if not modes:
                return "无排位数据", "0"
            first_mode = next(iter(modes))
            mode_data = modes[first_mode]
            tier = mode_data["currentTier"]
            tier_str = f"{RANK_TIER_MAP.get(tier['tier'], tier['tier'])} {tier['subTier']}"
            current_rp = mode_data.get("currentRankPoint", 0)
            point_str = str(int(current_rp)) if isinstance(current_rp, (int, float)) else "0"
            return tier_str, point_str
        except Exception as e:
            logger.error(f"解析段位失败: {e}")
            return "解析失败", "0"

    async def get_player_latest_match_info(self, account_id: str, player_data: Optional[Dict] = None) -> str:
        """复用玩家比赛列表和比赛详情缓存。"""
        if not account_id:
            return "无数据"
        player_data = player_data if player_data is not None else player_id_cache.get(account_id)
        if player_data is None:
            url = f"{BASE_URL}/players/{account_id}"
            success, data = await self._cached_request(url, player_id_cache, ("raw", account_id))
            if not success:
                return "无数据"
            player_data = data["data"]
            self._cache_player(player_data)
        try:
            matches = player_data["relationships"].get("matches", {}).get("data", [])
            first_match_id = matches[0].get("id") if matches else None
            if not first_match_id:
                return "无比赛记录"
        except:
            return "无比赛记录"

        match_url = f"{BASE_URL}/matches/{first_match_id}"
        success_match, data_match = await self._cached_request(match_url, match_cache, first_match_id)
        if not success_match:
            return "查询失败"
        try:
            utc_time = data_match["data"]["attributes"]["createdAt"]
            duration = data_match["data"]["attributes"]["duration"]
            game_mode = data_match["data"]["attributes"]["gameMode"]
            mode_cn = MATCH_MODE_CN_MAP.get(game_mode, game_mode)

            dt_utc = datetime.fromisoformat(utc_time.replace("Z", ""))

            # 安全转换 duration 为秒数，若失败则默认为 0 秒
            try:
                seconds = int(float(duration))
            except (TypeError, ValueError):
                seconds = 0

            dt_cn = dt_utc + timedelta(hours=8, seconds=seconds)
            time_str = dt_cn.strftime("%Y-%m-%d %H:%M")

            return f"{mode_cn} {time_str}"
        except:
            return "获取时间失败"

    async def get_player_latest_match_details(self, account_id: str, player_data: Dict) -> Dict:
        """Compact match metrics; reuse the same cached match as the legacy summary."""
        summary = await self.get_player_latest_match_info(account_id, player_data)
        result = {"summary": summary}
        matches = player_data.get("relationships", {}).get("matches", {}).get("data", [])
        if not matches or summary in ("无数据", "无比赛记录", "查询失败", "获取时间失败"):
            return result
        match_id = matches[0].get("id")
        ok, data = await self._cached_request(f"{BASE_URL}/matches/{match_id}", match_cache, match_id)
        if not ok:
            return result
        attrs = data.get("data", {}).get("attributes", {})
        result.update(map=str(attrs.get("mapName", ""))[:80], mode=str(attrs.get("gameMode", ""))[:80])
        stats = next((item.get("attributes", {}).get("stats", {}) for item in data.get("included", [])
                      if item.get("type") == "participant" and item.get("attributes", {}).get("stats", {}).get("playerId") == account_id), {})
        import math
        for source, target in (("kills", "kills"), ("damageDealt", "damage"), ("winPlace", "place")):
            value = stats.get(source)
            if isinstance(value, (int, float)) and math.isfinite(value):
                result[target] = round(value, 1)
        return result

    async def get_batch_ban_status(self, player_names: List[str]) -> Dict[str, str]:
        """每票都请求新数据；绝对多数已确定时提前结束。"""
        vote_box = {name: [] for name in player_names}
        final_data_cache = {}

        for _ in range(BAN_CHECK_TIMES):
            ok, data = await self.get_batch_player_base_info(player_names)
            if not ok or not data.get("data"):
                continue
            for player_obj in data["data"]:
                name = player_obj["attributes"]["name"]
                ban = player_obj["attributes"].get("banType")
                if ban and name in vote_box:
                    vote_box[name].append(ban)
                final_data_cache[name] = player_obj

            # 已取得绝对多数时，后续投票无法改变结果。
            majority = BAN_CHECK_TIMES // 2 + 1
            if all(votes and Counter(votes).most_common(1)[0][1] >= majority
                   for votes in vote_box.values()):
                break

        results = {}
        for name in player_names:
            votes = vote_box.get(name, [])
            if not votes:
                results[name] = "❓ 检测失败"
                continue
            final_type, _ = Counter(votes).most_common(1)[0]
            results[name] = BAN_STATUS_MAP.get(final_type, "❓ 状态未知")
            # 存入全局缓存
            if name in final_data_cache:
                self._cache_player(final_data_cache[name])
        return results

# 全局客户端池创建函数
async def create_client_pool(session: aiohttp.ClientSession) -> List[PubgApiClient]:
    """创建API客户端池"""
    global _pool_offset
    keys = list(dict.fromkeys(API_KEYS))
    if not keys:
        raise ValueError("没有可用的 API Key，请检查 config/api_keys.txt")
    clients = [PubgApiClient(key, session) for key in keys]
    clients = [client for client in clients if not client.rate_limiter.disabled]
    if not clients:
        raise ValueError("所有 API Key 均不可用，请检查权限并重启服务")
    # 不同查询轮换起点，避免所有单账号查询都集中到第一个 Key。
    offset = _pool_offset % len(clients)
    _pool_offset += 1
    return clients[offset:] + clients[:offset]


async def prefetch_players(clients, player_names):
    """批量补齐资料并返回本轮快照，避免长任务中途 TTL 过期后逐人补查。"""
    players, failures, missing = {}, {}, []
    for name in dict.fromkeys(player_names):
        cached = player_base_cache.get(name)
        if cached is None:
            missing.append(name)
        else:
            players[name] = cached
    semaphore = asyncio.Semaphore(len(clients))

    async def fetch(index, names):
        async with semaphore:
            # 与单人查询共用玩家锁，固定加锁顺序避免批次重叠时死锁。
            async with AsyncExitStack() as stack:
                for name in sorted(names):
                    await stack.enter_async_context(resource_lock(("player", name)))
                pending = []
                for name in names:
                    cached = player_base_cache.get(name)
                    if cached is not None:
                        players[name] = cached
                    else:
                        pending.append(name)
                if not pending:
                    return
                ok, data = await clients[index % len(clients)].get_batch_player_base_info(pending)
                if ok:
                    for player in data.get("data", []):
                        players[player["attributes"]["name"]] = player
                for name in pending:
                    if name not in players:
                        failures[name] = "账号不存在" if ok or data == "PUBG API HTTP 404" else str(data)

    batches = [missing[i:i + BATCH_SIZE] for i in range(0, len(missing), BATCH_SIZE)]
    await asyncio.gather(*(fetch(i, names) for i, names in enumerate(batches)))
    return players, failures
