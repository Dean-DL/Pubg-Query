"""应用生命周期内复用连接池；独立调用核心函数时也可正常使用。"""
from contextlib import asynccontextmanager
import aiohttp

_session = None


def _create_session():
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=50, limit_per_host=20),
                                 timeout=aiohttp.ClientTimeout(total=15))


async def start_http_session():
    global _session
    if _session is None or _session.closed:
        _session = _create_session()


async def close_http_session():
    global _session
    if _session is not None:
        await _session.close()
        _session = None


@asynccontextmanager
async def http_session():
    if _session is not None and not _session.closed:
        yield _session
    else:
        async with _create_session() as session:
            yield session
