import logging
import shutil
from pathlib import Path
from tempfile import mkdtemp
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse

from src.catalogs.config import UCATALOGS_DIR
from src.catalogs.models import CatalogItem
from src.catalogs.schemas import File
from src.catalogs.repository import owner_files, by_id, add_file, delete_file
from src.catalogs.utils import (
    user_root, catalog_path, ensure_dir, display_path, folder_key, validate_name, file_path,
)
from src.users.repository import quota, lock_user, global_storage_usage
from src.users.schemas import User
from src.config import GLOBAL_STORAGE_LIMIT_BYTES, MIN_DISK_FREE_BYTES

OK = {"status": "200"}


def conflict() -> HTTPException:
    return HTTPException(409, "Файл или каталог с таким именем уже существует")


async def get_quota(user: User, session: AsyncSession) -> dict:
    used, limit = await quota(user.id, session)
    return {"available_bytes": max(0, limit - used), "used_bytes": used, "limit_bytes": limit}


async def content(
        user: User,
        path: str,
        session: AsyncSession
) -> dict:
    user = await lock_user(user.id, session)
    root = user_root(user)
    directory = ensure_dir(catalog_path(user, path))
    items = []
    for item in directory.iterdir():
        if item.is_dir() and not item.is_symlink():
            items.append(CatalogItem(name=item.name, type="directory", path=display_path(root, item)))
    for file in await owner_files(user, session):
        if file.path == folder_key(directory):
            file_path(user, file)
            items.append(CatalogItem(name=file.filename, type="file", path=display_path(root, directory / file.filename),
                                     id=file.id, size_bytes=file.size_bytes))
    items.sort(key=lambda i: (i.type != "directory", i.name.casefold()))
    return {**OK, "files": [i.name for i in items], "items": [i.model_dump() for i in items]}


def assert_name_free(
        directory: Path,
        name: str,
        rows: list[File],
        ignore: int | None = None
) -> None:
    if any(entry.name.casefold() == name.casefold() for entry in directory.iterdir()):
        raise conflict()
    if any(row.id != ignore and row.path == folder_key(directory) and row.filename.casefold() == name.casefold()
           for row in rows):
        raise conflict()


async def mkdir(
        user: User,
        path: str,
        session: AsyncSession
) -> dict:
    user = await lock_user(user.id, session)
    target = catalog_path(user, path)
    if target == user_root(user):
        raise conflict()
    ensure_dir(target.parent)
    assert_name_free(target.parent, target.name, await owner_files(user, session))
    if sum(1 for _ in user_root(user).rglob("*")) >= 10000:
        raise HTTPException(413, "Превышено количество объектов")
    target.mkdir(mode=0o700)
    try:
        await session.commit()
    except BaseException:
        target.rmdir()
        raise
    return OK


async def upload(
        user: User,
        ufiles: list[UploadFile],
        path: str,
        session: AsyncSession
) -> dict:
    global_used = await global_storage_usage(session)
    user = await lock_user(user.id, session)
    directory = ensure_dir(catalog_path(user, path))
    rows = await owner_files(user, session)
    names = set()
    total = 0
    if len(rows) + len(ufiles) > 10000 or len(ufiles) > 100:
        raise HTTPException(413, "Превышено количество файлов")
    if not ufiles:
        raise HTTPException(400, "Нет файлов")
    for ufile in ufiles:
        name = validate_name(ufile.filename)
        if name.casefold() in names:
            raise conflict()
        names.add(name.casefold())
        assert_name_free(directory, name, rows)
        catalog_path(user, display_path(user_root(user), directory / name))
        if ufile.size is None or ufile.size < 0:
            raise HTTPException(400, "Не удалось определить размер файла")
        total += ufile.size
    used, limit = await quota(user.id, session)
    if total > GLOBAL_STORAGE_LIMIT_BYTES - global_used or shutil.disk_usage(directory).free < MIN_DISK_FREE_BYTES + total:
        raise HTTPException(507, "Хранилище заполнено")
    if total > limit - used:
        raise HTTPException(413, "Недостаточно места для загрузки")
    created = []
    try:
        for ufile in ufiles:
            destination = directory / uuid4().hex
            with destination.open("xb") as out:
                destination.chmod(0o600)
                created.append(destination)
                size = 0
                while chunk := await ufile.read(1024 * 1024):
                    size += len(chunk)
                    if size > ufile.size:
                        raise HTTPException(400, "Размер файла изменился")
                    await run_in_threadpool(out.write, chunk)
                if size != ufile.size:
                    raise HTTPException(400, "Размер файла изменился")
            add_file(File(
                filename=ufile.filename,
                server_filename=destination.name,
                path=folder_key(directory),
                size_bytes=size,
                owner=user.id
            ), session)
        user.used_bytes += total
        await session.commit()
    except BaseException:
        await session.rollback()
        for destination in created:
            destination.unlink(missing_ok=True)
        raise
    finally:
        for ufile in ufiles:
            await ufile.close()
    return OK


async def resolve_target(
        user: User,
        path: str,
        file_id: int | None,
        session: AsyncSession,
        rows: list[File]
) -> tuple[Path, File | None]:
    target = catalog_path(user, path)
    if file_id is not None:
        row = await by_id(user, file_id, session)
        if not row or target != user_root(user).joinpath(*Path(row.path).parts[1:], row.filename):
            raise HTTPException(404, "Файл не найден")
        return file_path(user, row), row
    if target.is_dir():
        return target, None
    matches = [r for r in rows if r.path == folder_key(target.parent) and r.filename == target.name]
    if len(matches) > 1:
        raise conflict()
    if not matches:
        raise HTTPException(404, "Файл или каталог не найден")
    return file_path(user, matches[0]), matches[0]


def dir_rows(source: Path, rows: list[File]) -> list[File]:
    key = folder_key(source)
    return [r for r in rows if r.path == key or r.path.startswith(key + "/")]


def check_tree(source: Path, user: User, rows: list[File]) -> None:
    expected = {file_path(user, row) for row in rows}
    actual = set()
    for entry in source.rglob("*"):
        if entry.is_symlink():
            raise HTTPException(409, "Недопустимое содержимое каталога")
        if entry.is_file():
            actual.add(entry)
    if actual != expected:
        raise HTTPException(409, "Содержимое каталога не совпадает с базой")


async def delete(
        user: User,
        path: str,
        file_id: int | None,
        session: AsyncSession
) -> dict:
    user = await lock_user(user.id, session)
    rows = await owner_files(user, session)
    source, file = await resolve_target(user, path, file_id, session, rows)
    root = user_root(user)
    if source == root:
        raise HTTPException(400, "Нельзя удалить корневой каталог")
    affected = [file] if file else dir_rows(source, rows)
    if not file:
        check_tree(source, user, affected)
    targets = list(root.iterdir()) if source == root else [source]
    staging = Path(mkdtemp(prefix=".deleting-", dir=UCATALOGS_DIR))
    moved = []
    try:
        for target in targets:
            staged = staging / target.name
            target.rename(staged)
            moved.append((target, staged))
        for row in affected:
            await delete_file(row, session)
        user.used_bytes -= sum(r.size_bytes for r in affected)
        await session.commit()
    except BaseException:
        await session.rollback()
        for original, staged in reversed(moved):
            staged.rename(original)
        staging.rmdir()
        raise
    try:
        await run_in_threadpool(shutil.rmtree, staging)
    except OSError:
        logging.getLogger(__name__).exception("Could not remove committed deletion staging directory")
    return {**OK, "deleted_count": len(affected)}


async def relocate(
        user: User,
        path: str,
        destination: str | None,
        name: str | None,
        file_id: int | None,
        session: AsyncSession
) -> dict:
    user = await lock_user(user.id, session)
    rows = await owner_files(user, session)
    source, file = await resolve_target(user, path, file_id, session, rows)
    if source == user_root(user):
        raise HTTPException(400, "Нельзя перемещать корневой каталог")
    logical_name = file.filename if file else source.name
    new_name = validate_name(name) if name is not None else logical_name
    parent = ensure_dir(catalog_path(user, destination)) if destination is not None else source.parent
    if source.parent == parent and new_name == logical_name:
        return OK
    if not file and parent.is_relative_to(source):
        raise HTTPException(400, "Нельзя переместить каталог внутрь самого себя")
    # Case-only renames are rejected on case-insensitive disks.
    assert_name_free(parent, new_name, rows, file.id if file else None)
    if len(folder_key(parent / new_name).encode("utf-8")) > 550 or len((parent / new_name).relative_to(user_root(user)).parts) > 32:
        raise HTTPException(400, "Слишком длинный путь")
    physical_target = parent / (file.server_filename if file else new_name)
    if source != physical_target and (physical_target.exists() or physical_target.is_symlink()):
        raise conflict()
    affected = [] if file else dir_rows(source, rows)
    if not file:
        check_tree(source, user, affected)
        old_key, new_key = folder_key(source), folder_key(physical_target)
        if any(len((new_key + row.path[len(old_key):] + "/" + row.filename).encode("utf-8")) > 550 for row in affected) or any(
            len((physical_target / entry.relative_to(source)).relative_to(user_root(user)).as_posix().encode("utf-8")) > 517
            or len((physical_target / entry.relative_to(source)).relative_to(user_root(user)).parts) > 32
            for entry in source.rglob("*") if entry.is_dir()):
            raise HTTPException(400, "Слишком длинный путь")
    moved = False
    try:
        if source != physical_target:
            source.rename(physical_target)
            moved = True
        if file:
            file.filename = new_name
            file.path = folder_key(parent)
        else:
            for row in affected:
                row.path = new_key + row.path[len(old_key):]
        await session.commit()
    except BaseException:
        await session.rollback()
        if moved:
            physical_target.rename(source)
        raise
    return OK


async def download(
        user: User,
        file_id: int,
        session: AsyncSession
) -> FileResponse:
    user = await lock_user(user.id, session)
    row = await by_id(user, file_id, session)
    if not row:
        raise HTTPException(404, "Файл не найден")
    # FileResponse opens on ASGI send; user row lock is held until response ends.
    return FileResponse(file_path(user, row), filename=row.filename, media_type="application/octet-stream")
