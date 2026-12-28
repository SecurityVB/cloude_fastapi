from typing import Annotated

from fastapi import APIRouter, File, UploadFile

from src.database.database import Session
from src.users.user_manager import CurrentUser
from src.sharing import service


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
        session: Session
):
    return await service.create_share(user, ufiles, session)


@FilesRouter.get("/download/{id}")
async def get_files(
        id: str,
        session: Session
):
    return await service.download_share(id, session)


@FilesRouter.delete("/{id}")
async def revoke(
        id: str,
        user: CurrentUser,
        session: Session
):
    return await service.revoke(user, id, session)
