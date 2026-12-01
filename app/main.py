from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from contextlib import asynccontextmanager
from app.api import api_router
from app.config import load_config
from app.core.scheduler import init_scheduler, start_scheduler, shutdown_scheduler
from app.core.http import start_http_session, close_http_session
from app.api.task import shutdown_manual_task
from app.core.results_store import restore_results
from app.api.ledger import initialize_ledger, start_expiry_loop, stop_expiry_loop, start_ledger_sync, stop_ledger_sync
from app.ledger.middleware import PrivateLedgerHeaders
from app.utils.logger import logger
from app.paths import RESOURCE_ROOT
from app.core.desktop_access import desktop_access

STATIC_DIR = RESOURCE_ROOT / "static"

# 应用生命周期管理
@asynccontextmanager
async def lifespan(app: FastAPI):
    # 应用启动时执行
    logger.info("🚀 PUBG 分组数据中心启动中...")
    # 重新加载配置
    load_config()
    local = getattr(app.state, "desktop_access", None)
    if not local:
        await restore_results()
    await initialize_ledger(local)
    await start_http_session()
    try:
        if not local:
            init_scheduler()
            start_scheduler()
        if not local:
            start_expiry_loop()
        start_ledger_sync()
        logger.info("✅ 系统启动完成")
        yield
    finally:
        logger.info("🛑 系统关闭中...")
        await shutdown_scheduler()
        await stop_expiry_loop()
        await stop_ledger_sync()
        await shutdown_manual_task()
        await close_http_session()
        logger.info("✅ 系统已关闭")

# 创建FastAPI应用
app = FastAPI(
    title="PUBG 账号工作台",
    description="批量封禁检测、段位排行与独立用户账号台账",
    version="2.10.0",
    lifespan=lifespan
)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(PrivateLedgerHeaders)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/api/ledger/"):
        # Validation errors can include the entire submitted credential object.
        return JSONResponse(status_code=422, content={"detail": "输入字段不完整或格式不正确，请检查长度、时间及必填项"})
    return await request_validation_exception_handler(request, exc)

# 全局异常处理
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    if request.url.path.startswith("/api/ledger/"):
        logger.error("账号台账请求异常，请检查数据库和运行环境；未记录请求内容")
    else:
        logger.error(f"全局异常: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"code": 500, "msg": "服务器内部错误，请查看运行日志", "data": None}
    )

# 注册API路由
app.include_router(api_router)

# 健康检查接口
@app.get("/health", summary="健康检查", tags=["系统"])
async def health_check():
    return {"code": 200, "msg": "success", "data": "服务运行正常"}


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/batch.html", methods=["GET", "HEAD"], include_in_schema=False)
async def workbench_entry(request: Request):
    if desktop_access(request):
        return RedirectResponse("/ledger.html")
    page = "batch.html" if request.url.path == "/batch.html" else "index.html"
    return FileResponse(STATIC_DIR / page)


# 静态文件兜底必须在其他路由之后，否则会拦截 /health。
if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
else:
    logger.warning("前端静态文件目录不存在，仅提供API服务")
