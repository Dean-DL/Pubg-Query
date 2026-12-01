"""持久化最后一次检测和当天排行基准；请求缓存、配额和会话仍只在内存。"""
import asyncio
import json
import os
import sqlite3
import time
from contextlib import closing

from app.config import BASE_DIR
from app.guilds import ACTIVE_GROUPS
from app.utils.cache import ban_result_cache, rank_result_cache, last_rank_cache
from app.utils.logger import logger

_enabled = False
_path = os.path.join(BASE_DIR, "data", "results.sqlite3")
_caches = {"ban_check_result_": (ban_result_cache, 86400),
           "rank_check_result_": (rank_result_cache, 86400),
           "last_rank_result_": (last_rank_cache, 7 * 86400)}


def _connect():
    os.makedirs(os.path.dirname(_path), exist_ok=True)
    connection = sqlite3.connect(_path, timeout=5)
    try:
        connection.execute("CREATE TABLE IF NOT EXISTS results (key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated REAL NOT NULL)")
    except sqlite3.Error:
        connection.close()
        raise
    return connection


def _load():
    with closing(_connect()) as connection, connection:
        connection.execute("DELETE FROM results WHERE updated < ?", (time.time() - 7 * 86400,))
        return connection.execute("SELECT key, payload, updated FROM results").fetchall()


async def restore_results():
    global _enabled
    try:
        rows = await asyncio.to_thread(_load)
        restored = 0
        for key, payload, updated in rows:
            for prefix, (cache, ttl) in _caches.items():
                if key.startswith(prefix) and key[len(prefix):] in ACTIVE_GROUPS and time.time() - updated < ttl:
                    try:
                        value = json.loads(payload)
                        if (prefix == "ban_check_result_" and not isinstance(value, list)) or (prefix != "ban_check_result_" and not isinstance(value, dict)):
                            continue
                        cache.set(key, value)
                        restored += 1
                    except (ValueError, TypeError):
                        logger.warning("跳过无法解析的持久化检测结果")
        _enabled = True
        logger.info("已恢复 %d 项检测结果及排行基准", restored)
    except (OSError, sqlite3.Error):
        _enabled = False
        logger.error("检测结果存储不可用，本次使用内存缓存，原文件未覆盖")


def _save(rows):
    with closing(_connect()) as connection, connection:
        connection.executemany("INSERT OR REPLACE INTO results (key, payload, updated) VALUES (?, ?, ?)", rows)


async def persist_results(items):
    if not _enabled:
        return
    rows = [(key, json.dumps(value, ensure_ascii=False), time.time()) for key, value in items.items()]
    try:
        await asyncio.to_thread(_save, rows)
    except (OSError, sqlite3.Error):
        logger.error("检测结果持久化失败，内存中的最新结果仍然可用")
