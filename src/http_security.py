from time import monotonic
import re

from fastapi import Request
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

from src.config import TRUSTED_ORIGINS

# Bounded in-memory throttling for the documented single-worker deployment.
# No user credentials are retained.
auth_attempts = {}
WINDOW = 60
MAX_ATTEMPTS = 30
MAX_IPS = 4096


def explicit_share_navigation(request: Request) -> bool:
    # Referrer-Policy: no-referrer causes Chromium to serialize a navigation
    # form's Origin as null. Browser-generated Fetch Metadata still establishes
    # its same-origin and user-activated nature. Do not relax other endpoints.
    return (
        request.method == "POST"
        and re.fullmatch(r"/sharing/download/[0-9a-f]{32}", request.url.path) is not None
        and request.headers.get("sec-fetch-site") == "same-origin"
        and request.headers.get("sec-fetch-mode") == "navigate"
        and request.headers.get("sec-fetch-user") == "?1"
    )


async def validate_request(request: Request):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        expected = f"{request.url.scheme}://{request.headers.get('host')}"
        origins = TRUSTED_ORIGINS or {expected}
        if (origin is not None and origin not in origins and not (
                origin == "null" and explicit_share_navigation(request)
        )) or request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
            return JSONResponse({"detail": "Недопустимый источник запроса"}, status_code=403)
        if (not origin and "access_token" in request.cookies and request.headers.get("sec-fetch-site") != "same-origin"
                and request.headers.get("x-cloud-request") != "1"):
            return JSONResponse({"detail": "Не подтверждён источник запроса"}, status_code=403)
        if request.url.path.rstrip("/") in {"/users/login", "/users/registration"}:
            now = monotonic()
            for ip, (start, _) in list(auth_attempts.items()):
                if now - start >= WINDOW:
                    auth_attempts.pop(ip, None)
            ip = request.client.host if request.client else "unknown"
            if ip not in auth_attempts and len(auth_attempts) >= MAX_IPS:
                return JSONResponse({"detail": "Слишком много попыток"}, status_code=429)
            start, count = auth_attempts.get(ip, (now, 0))
            if count >= MAX_ATTEMPTS:
                return JSONResponse({"detail": "Слишком много попыток, повторите позже"}, status_code=429,
                                    headers={"Retry-After": str(max(1, int(WINDOW - (now - start))))})
            auth_attempts[ip] = (start, count + 1)
    return None


class SecurityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        response = await validate_request(request)

        async def security_send(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                set_security_headers(headers, request.url.path)
            await send(message)
        if response is not None:
            return await response(scope, receive, security_send)
        return await self.app(scope, receive, security_send)


def set_security_headers(headers, path):
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Referrer-Policy"] = "no-referrer"
    headers["Cache-Control"] = "no-store"
    headers["X-Frame-Options"] = "DENY"
    headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if path in {"/docs", "/redoc", "/docs/oauth2-redirect"}:
        # FastAPI interactive documentation uses its distribution CDN and inline bootstrapping.
        headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    else:
        headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
