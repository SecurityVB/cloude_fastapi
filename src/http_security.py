from time import monotonic
from fastapi import Request
from starlette.responses import JSONResponse

from src.config import TRUSTED_ORIGINS

# Bounded in-memory throttling for the documented single-worker deployment.
# No user credentials are retained.
auth_attempts = {}
WINDOW = 60
MAX_ATTEMPTS = 30
MAX_IPS = 4096


async def enforce_same_origin(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        expected = f"{request.url.scheme}://{request.headers.get('host')}"
        origins = TRUSTED_ORIGINS or {expected}
        if (origin is not None and origin not in origins) or request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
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
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.url.path in {"/docs", "/redoc", "/docs/oauth2-redirect"}:
        # FastAPI interactive documentation uses its distribution CDN and inline bootstrapping.
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    else:
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    return response
