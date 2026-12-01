from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse


class PrivateLedgerHeaders:
    """Pure ASGI: do not alter task cancellation for existing batch endpoints."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/ledger"):
            return await self.app(scope, receive, send)
        limit = 7_200_000
        headers = dict(scope.get("headers", []))
        try:
            length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            return await JSONResponse({"detail": "请求长度无效"}, 400, headers={"Cache-Control": "no-store"})(scope, receive, send)
        if length > limit:
            return await JSONResponse({"detail": "上传文件过大"}, 413, headers={"Cache-Control": "no-store"})(scope, receive, send)
        size = 0

        async def bounded_receive():
            nonlocal size
            message = await receive()
            if message["type"] == "http.request":
                size += len(message.get("body", b""))
                if size > limit:
                    raise HTTPException(413, "上传文件过大")
            return message

        async def private_send(message):
            if message["type"] == "http.response.start":
                message["headers"] = [(key, value) for key, value in message.get("headers", []) if key.lower() not in (b"cache-control", b"pragma")]
                message["headers"] += [(b"cache-control", b"no-store"), (b"pragma", b"no-cache"), (b"x-content-type-options", b"nosniff")]
            await send(message)

        await self.app(scope, bounded_receive, private_send)
