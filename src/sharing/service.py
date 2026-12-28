import shutil
import hashlib
import secrets
import time
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse

from src.catalogs.utils import validate_name
from src.database.database import SesMaker
from src.sharing.schemas import Share
from src.sharing.repository import owner_shares, expired_owners, by_token, add_share, delete_share
from src.sharing.config import UFILES_DIR
from src.users.repository import quota, lock_user, global_storage_usage
from src.users.schemas import User
from src.config import GLOBAL_STORAGE_LIMIT_BYTES, MIN_DISK_FREE_BYTES

TTL = 86400
MAX_SHARES = 30


def digest(token: str) -> str:
    if len(token) != 32 or any(c not in "0123456789abcdef" for c in token):
        raise HTTPException(404, "Ссылка не найдена")
    return hashlib.sha256(token.encode()).hexdigest()


def storage_file(key: str) -> Path:
    return UFILES_DIR / key


async def purge_expired() -> None:
    now = int(time.time())
    async with SesMaker() as session:
        owners = await expired_owners(session, now)
    for owner in owners:
        async with SesMaker() as session:
            user = await lock_user(owner, session)
            if not user:
                continue
            rows = [r for r in await owner_shares(owner, session) if r.expires_at <= now]
            for row in rows:
                user.used_bytes -= row.size_bytes
                await delete_share(row, session)
            await session.commit()
            for row in rows:
                storage_file(row.token_hash).unlink(missing_ok=True)


def write_uploads(
        ufiles: list[UploadFile],
        destination: Path
) -> None:
    if len(ufiles) == 1:
        with destination.open("xb") as out:
            while chunk := ufiles[0].file.read(1024 * 1024):
                out.write(chunk)
    else:
        with ZipFile(destination, "x", ZIP_DEFLATED) as archive:
            for ufile in ufiles:
                with archive.open(ufile.filename, "w") as out:
                    while chunk := ufile.file.read(1024 * 1024):
                        out.write(chunk)


async def create_share(
        user: User,
        ufiles: list[UploadFile],
        session: AsyncSession
) -> dict:
    global_used = await global_storage_usage(session)
    user = await lock_user(user.id, session)
    shares = await owner_shares(user.id, session)
    if not ufiles or len(ufiles) > 100 or len(shares) >= MAX_SHARES:
        raise HTTPException(413, "Превышен лимит общих файлов")
    names = set()
    total = 0
    for ufile in ufiles:
        name = validate_name(ufile.filename)
        if name.casefold() in names:
            raise HTTPException(409, "Повторяющиеся имена файлов")
        names.add(name.casefold())
        if ufile.size is None:
            raise HTTPException(400, "Неизвестный размер файла")
        total += ufile.size
    used, limit = await quota(user.id, session)
    if total > limit - used:
        raise HTTPException(413, "Недостаточно места")
    token = secrets.token_hex(16)
    key = digest(token)
    UFILES_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest = storage_file(key)
    if total > GLOBAL_STORAGE_LIMIT_BYTES - global_used or shutil.disk_usage(UFILES_DIR).free < MIN_DISK_FREE_BYTES + total:
        raise HTTPException(507, "Хранилище заполнено")
    try:
        await run_in_threadpool(write_uploads, ufiles, dest)
        dest.chmod(0o600)
        size = dest.stat().st_size
        if size > GLOBAL_STORAGE_LIMIT_BYTES - global_used:
            raise HTTPException(507, "Хранилище заполнено")
        if size > limit - used:
            raise HTTPException(413, "Недостаточно места")
        filename = ufiles[0].filename if len(ufiles) == 1 else "files.zip"
        expires_at = int(time.time()) + TTL
        add_share(Share(token_hash=key, owner=user.id, filename=filename, size_bytes=size, expires_at=expires_at), session)
        user.used_bytes += size
        await session.commit()
    except BaseException:
        await session.rollback()
        dest.unlink(missing_ok=True)
        raise
    finally:
        for ufile in ufiles:
            await ufile.close()
    return {"status": "200", "id": token, "expires_at": expires_at}


async def download_share(
        token: str,
        session: AsyncSession
) -> FileResponse:
    row = await by_token(digest(token), session)
    if not row or row.expires_at <= time.time():
        raise HTTPException(404, "Ссылка не найдена или истекла")
    await lock_user(row.owner, session)
    row = await by_token(digest(token), session)
    if not row:
        raise HTTPException(404, "Ссылка не найдена или истекла")
    path = storage_file(row.token_hash)
    if row.expires_at <= time.time() or not path.is_file() or path.is_symlink():
        raise HTTPException(404, "Ссылка не найдена или истекла")
    return FileResponse(path, filename=row.filename, media_type="application/octet-stream")


async def revoke(
        user: User,
        token: str,
        session: AsyncSession
) -> dict:
    user = await lock_user(user.id, session)
    row = await by_token(digest(token), session)
    if not row or row.owner != user.id:
        raise HTTPException(404, "Ссылка не найдена")
    user.used_bytes -= row.size_bytes
    await delete_share(row, session)
    await session.commit()
    storage_file(row.token_hash).unlink(missing_ok=True)
    return {"status": "200"}
