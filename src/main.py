from fastapi import FastAPI
from contextlib import asynccontextmanager, suppress
import asyncio
import os
import logging
from src.sharing.service import purge_expired, recover_pending_shares
from src.database.database import engine
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from src.storage_check import verify_storage, verify_storage_roots
from src.http_security import SecurityMiddleware
from src.config import MAX_UPLOAD_REQUEST_BYTES, BASE_DIR, ENABLE_DOCS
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
    verify_storage_roots()
    await recover_pending_shares()
    await verify_storage()
    task = asyncio.create_task(cleanup_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await engine.dispose()

app = FastAPI(lifespan=lifespan, docs_url="/docs" if ENABLE_DOCS else None,
              redoc_url="/redoc" if ENABLE_DOCS else None, openapi_url="/openapi.json" if ENABLE_DOCS else None)
app.add_middleware(UploadSizeLimit, max_bytes=MAX_UPLOAD_REQUEST_BYTES)

app.add_middleware(SecurityMiddleware)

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
