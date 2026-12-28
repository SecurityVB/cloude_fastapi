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
        if request.url.path.rstrip("/") in {"/users/login", "/users/registration"}:
            now = monotonic()
            for ip, (start, _) in list(auth_attempts.items()):
                if now-start >= WINDOW:
                    auth_attempts.pop(ip, None)
            ip = request.client.host if request.client else "unknown"
            if ip not in auth_attempts and len(auth_attempts) >= MAX_IPS:
                return JSONResponse({"detail":"Слишком много попыток"}, status_code=429)
            start, count = auth_attempts.get(ip, (now, 0))
            if count >= MAX_ATTEMPTS:
                return JSONResponse({"detail":"Слишком много попыток, повторите позже"}, status_code=429,
                                    headers={"Retry-After":str(max(1, int(WINDOW-(now-start))))})
            auth_attempts[ip] = (start, count+1)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response
