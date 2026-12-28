from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from src.config import TRUSTED_ORIGINS
from src.http_security import explicit_share_navigation
from src.database.database import Session
from src.users.user_manager import CurrentUser
from src.sharing import service
from src.sharing.models import ShareLifetime


FilesRouter = APIRouter(
    prefix="/sharing",
    tags=["sharing"]
)


@FilesRouter.post("/upload")
async def upload_file(
        ufiles: Annotated[
            list[UploadFile],
            File(json_schema_extra={"items": {"type": "string", "format": "binary"}}),
        ],
        user: CurrentUser,
        session: Session,
        lifetime: ShareLifetime = "24h"
):
    return await service.create_share(user, ufiles, session, lifetime)


@FilesRouter.head("/download/{id}", include_in_schema=False)
@FilesRouter.get("/download/{id}")
async def get_files(
        id: str,
        session: Session
):
    return await service.download_share(id, session)


@FilesRouter.post("/download/{id}")
async def download_once(
        id: str,
        request: Request,
        session: Session
):
    origin = request.headers.get("origin")
    expected = f"{request.url.scheme}://{request.headers.get('host')}"
    origins = TRUSTED_ORIGINS or {expected}
    fetch_site = request.headers.get("sec-fetch-site")
    if (origin is not None and origin not in origins and not (
            origin == "null" and explicit_share_navigation(request)
    )) or fetch_site in {"cross-site", "same-site"} or (
            origin is None and fetch_site != "same-origin"
    ):
        raise HTTPException(403, "Источник скачивания не подтверждён")
    if any(name in request.headers for name in (
            "range", "if-range", "if-match", "if-none-match", "if-modified-since", "if-unmodified-since"
    )):
        raise HTTPException(400, "Одноразовое скачивание поддерживается только полностью")
    return await service.claim_download(id, session)


@FilesRouter.delete("/{id}")
async def revoke(
        id: str,
        user: CurrentUser,
        session: Session
):
    return await service.revoke(user, id, session)
