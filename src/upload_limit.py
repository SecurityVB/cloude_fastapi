import asyncio
from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse
from src.users.jwt import verify_jwt

class UploadSizeLimit:
    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes
        self.semaphore = asyncio.Semaphore(4)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
            return await self.app(scope, receive, send)
        upload = scope["path"].rstrip("/") in {"/catalogs/upload", "/sharing/upload"}
        maximum = self.max_bytes if upload else 65536
        detail = "Превышен лимит размера запроса"
        if upload:
            try:
                verify_jwt(Request(scope).cookies.get("access_token", ""))
            except ValueError:
                return await JSONResponse({"detail":"Не авторизован"}, status_code=401)(scope, receive, send)
        length = Headers(scope=scope).get("content-length")
        if length and length.isdigit() and int(length) > maximum:
            return await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > maximum:
                raise HTTPException(413, detail)
            return message

        if upload:
            async with self.semaphore:
                await self.app(scope, limited_receive, send)
        else:
            await self.app(scope, limited_receive, send)
