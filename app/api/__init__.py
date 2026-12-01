from fastapi import APIRouter, Depends, HTTPException, Request
from app.api.clan import router as clan_router
from app.api.task import router as task_router
from app.api.auth import router as auth_router
from app.api.account_management import router as account_router   
from app.api.system import router as system_router
from app.api.groups import router as groups_router
from app.api.ledger import router as ledger_router
from app.core.desktop_access import desktop_access


async def server_only(request: Request):
    if desktop_access(request):
        raise HTTPException(404, "请使用账号工作台")

# 总路由
api_router = APIRouter(prefix="/api")

# 注册子路由
api_router.include_router(clan_router, tags=["公会数据"], dependencies=[Depends(server_only)])
api_router.include_router(task_router, tags=["任务管理"], dependencies=[Depends(server_only)])
api_router.include_router(auth_router, tags=["管理验证"])
api_router.include_router(account_router, tags=["账号管理"], dependencies=[Depends(server_only)])
api_router.include_router(system_router, tags=["系统管理"])
api_router.include_router(groups_router, tags=["账号分组"], dependencies=[Depends(server_only)])
api_router.include_router(ledger_router, tags=["私有账号台账"])
