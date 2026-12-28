from typing import Annotated

from fastapi import APIRouter, UploadFile, File

from src.database.database import Session
from src.users.user_manager import CurrentUser
from src.catalogs import service


CatalogsRouter = APIRouter(
    prefix="/catalogs",
    tags=["catalogs"]
)


@CatalogsRouter.get("/quota")
async def get_quota(
        user: CurrentUser,
        session: Session
):
    return await service.get_quota(user, session)


@CatalogsRouter.post("/upload")
async def upload_files(
        ufiles: Annotated[
            list[UploadFile],
            File(json_schema_extra={"items": {"type": "string", "format": "binary"}}),
        ],
        path: str,
        user: CurrentUser,
        session: Session
):
    return await service.upload(user, ufiles, path, session)


@CatalogsRouter.post("/get")
async def get_content(
        path: str,
        user: CurrentUser,
        session: Session
):
    return await service.content(user, path, session)


@CatalogsRouter.post("/mkdir")
async def create_folder(
        path: str,
        user: CurrentUser,
        session: Session
):
    return await service.mkdir(user, path, session)


@CatalogsRouter.head("/download", include_in_schema=False)
@CatalogsRouter.get("/download")
async def download_file(
        file_id: int,
        user: CurrentUser,
        session: Session
):
    return await service.download(user, file_id, session)

# Movement of files (and directories).


@CatalogsRouter.post("/move")
async def move_content(
        path: str,
        destination: str,
        user: CurrentUser,
        session: Session,
        file_id: int | None = None
):
    return await service.relocate(user, path, destination, None, file_id, session)


@CatalogsRouter.post("/rename")
async def rename_content(
        path: str,
        name: str,
        user: CurrentUser,
        session: Session,
        file_id: int | None = None
):
    return await service.relocate(user, path, None, name, file_id, session)


@CatalogsRouter.post("/delete")
async def delete_content(
        path: str,
        user: CurrentUser,
        session: Session,
        file_id: int | None = None
):
    return await service.delete(user, path, file_id, session)
