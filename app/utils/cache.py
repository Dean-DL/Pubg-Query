from cachetools import TTLCache
import asyncio
from weakref import WeakValueDictionary

class SimpleCache:
    """给 TTLCache 加一个简单的包装，支持 .set() 和 .get() 方法"""
    def __init__(self, maxsize, ttl):
        self._cache = TTLCache(maxsize=maxsize, ttl=ttl)
    
    def set(self, key, value):
        self._cache[key] = value
    
    def get(self, key, default=None):
        return self._cache.get(key, default)

    def clear(self):
        self._cache.clear()

# 全局缓存配置，统一管理
season_cache = SimpleCache(maxsize=10, ttl=3600*24)  # 赛季缓存24小时
clan_cache = SimpleCache(maxsize=1000, ttl=3600*12)   # 公会缓存12小时
player_base_cache = SimpleCache(maxsize=5000, ttl=120) # 封禁和比赛列表属于动态数据
player_id_cache = SimpleCache(maxsize=5000, ttl=120)
ranked_cache = SimpleCache(maxsize=5000, ttl=300)
survival_cache = SimpleCache(maxsize=5000, ttl=1800)
match_cache = SimpleCache(maxsize=2000, ttl=3600*24)
# Each registered group owns one entry. Do not evict other groups at group 11;
# roster size is already administrator-controlled and TTL still reclaims old data.
ban_result_cache = SimpleCache(maxsize=float("inf"), ttl=3600*24)
rank_result_cache = SimpleCache(maxsize=float("inf"), ttl=3600*24)
last_rank_cache = SimpleCache(maxsize=float("inf"), ttl=3600*24*7)

# 相同资源的并发请求共用一个锁；无人使用时自动释放，避免锁表持续增长。
_resource_locks = WeakValueDictionary()


def resource_lock(key):
    lock = _resource_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _resource_locks[key] = lock
    return lock
