from fastapi import FastAPI, Request
from contextlib import asynccontextmanager, suppress
import asyncio
import os
import logging
from src.sharing.service import purge_expired
from src.database.database import engine
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from src.config import MAX_UPLOAD_REQUEST_BYTES, BASE_DIR
from src.upload_limit import UploadSizeLimit
from src.sharing.router import FilesRouter
from src.users.router import UsersRouter
from src.catalogs.router import CatalogsRouter

async def cleanup_loop():
    while True:
        try:
            await purge_expired()
        except Exception:
            logging.getLogger(__name__).exception("Failed to purge expired shares")
        await asyncio.sleep(60)

@asynccontextmanager
async def lifespan(app):
    os.umask(0o077)
    task = asyncio.create_task(cleanup_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await engine.dispose()

app = FastAPI(lifespan=lifespan)
app.add_middleware(UploadSizeLimit, max_bytes=MAX_UPLOAD_REQUEST_BYTES)

@app.middleware("http")
async def enforce_same_origin(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        expected = f"{request.url.scheme}://{request.headers.get('host')}"
        if (origin is not None and origin != expected) or request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
            return JSONResponse({"detail": "Недопустимый источник запроса"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response

@app.get("/health", include_in_schema=False)
async def health():
    return {"status": "ok"}

app.include_router(FilesRouter)
app.include_router(UsersRouter)
app.include_router(CatalogsRouter)
static = BASE_DIR / "static"
if static.is_dir():
    app.mount("/static", StaticFiles(directory=static), name="static")
    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(static / "index.html")
