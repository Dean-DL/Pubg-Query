from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from app.core import auth
from app.core.desktop_access import desktop_access
from app.models.response import BaseResponse

router = APIRouter(prefix="/auth")


class LoginRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


class DesktopGrant(BaseModel):
    grant: str = Field(min_length=43, max_length=43)


@router.get("/session", response_model=BaseResponse)
async def get_session(request: Request):
    return BaseResponse(data={"authenticated": auth.authenticated(request), "desktop": bool(desktop_access(request))})


@router.post("/desktop-grant", include_in_schema=False)
async def exchange_grant(body: DesktopGrant, request: Request, response: Response):
    local = desktop_access(request)
    if not local:
        raise HTTPException(404)
    local.exchange(request, response, body.grant)
    response.headers["Cache-Control"] = "no-store"
    return BaseResponse()


@router.post("/login", response_model=BaseResponse)
async def login(request: Request, response: Response, body: LoginRequest):
    if desktop_access(request):
        raise HTTPException(404)
    token = auth.login(request, body.password)
    response.set_cookie(auth.COOKIE_NAME, token, max_age=auth.SESSION_SECONDS,
                        httponly=True, secure=request.url.scheme == "https", samesite="strict", path="/api")
    return BaseResponse(msg="管理员验证成功", data={"authenticated": True})


@router.post("/logout", response_model=BaseResponse)
async def logout(request: Request, response: Response):
    if desktop_access(request):
        raise HTTPException(404)
    auth.check_origin(request)
    auth.logout(request)
    response.delete_cookie(auth.COOKIE_NAME, path="/api")
    return BaseResponse(msg="已退出管理")
