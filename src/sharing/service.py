import shutil
import hashlib
import secrets
import time
import html
import logging
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, HTMLResponse, Response

from src.catalogs.utils import validate_name
from src.database.database import SesMaker
from src.sharing.schemas import Share
from src.sharing.models import ShareLifetime
from src.sharing.download import OneTimeDownload
from src.sharing.repository import owner_shares, expired_owners, by_token, add_share, delete_share
from src.sharing.config import UFILES_DIR
from src.users.repository import quota, lock_user, global_storage_usage
from src.users.schemas import User
from src.config import GLOBAL_STORAGE_LIMIT_BYTES, MIN_DISK_FREE_BYTES

LIFETIMES = {"10m": 600, "1h": 3600, "5h": 18000, "24h": 86400, "once": 10800}
# The service is deployed with exactly one worker. A process death leaves a
# durable claim, which is intentionally consumed during startup recovery.
ACTIVE_CLAIMS: dict[str, float | None] = {}
CLAIM_START_TIMEOUT = 60


def active_claim(claim_id: str | None) -> bool:
    if not claim_id or claim_id not in ACTIVE_CLAIMS:
        return False
    deadline = ACTIVE_CLAIMS[claim_id]
    if deadline is not None and time.monotonic() > deadline:
        ACTIVE_CLAIMS.pop(claim_id, None)
        return False
    return True
MAX_SHARES = 30


def digest(token: str) -> str:
    if len(token) != 32 or any(c not in "0123456789abcdef" for c in token):
        raise HTTPException(404, "Ссылка не найдена")
    return hashlib.sha256(token.encode()).hexdigest()


def storage_file(key: str) -> Path:
    return UFILES_DIR / key


async def remove_pending_share(key: str, owner: int) -> None:
    """A committed tombstone permits recovering an interrupted unlink/DB commit."""
    async with SesMaker() as session:
        user = await lock_user(owner, session)
        row = await by_token(key, session)
        if not user or not row or row.owner != owner or not row.pending_delete:
            return

        path = storage_file(key)
        if len(key) != 64 or any(c not in "0123456789abcdef" for c in key) or path.is_symlink():
            raise RuntimeError("Invalid pending share path")
        if path.exists() and (not path.is_file() or path.stat().st_size != row.size_bytes):
            raise RuntimeError("Pending share content disagrees with metadata")
        path.unlink(missing_ok=True)
        user.used_bytes -= row.size_bytes
        await delete_share(row, session)
        await session.commit()


async def collect_shares(recover: bool = False) -> None:
    now = int(time.time())
    async with SesMaker() as session:
        owners = await expired_owners(session, now)

    for owner in owners:
        async with SesMaker() as session:
            user = await lock_user(owner, session)
            if not user:
                continue
            keys = []
            for row in await owner_shares(owner, session):
                if active_claim(row.claim_id):
                    continue
                # Startup cannot know whether an interrupted process sent the last byte.
                if row.pending_delete or row.expires_at <= now or row.claim_id:
                    if recover and not (row.pending_delete or row.claim_id):
                        continue
                    row.pending_delete = True
                    keys.append(row.token_hash)
            await session.commit()
        for key in keys:
            await remove_pending_share(key, owner)


async def purge_expired() -> None:
    await collect_shares()


async def recover_pending_shares() -> None:
    await collect_shares(recover=True)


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
        session: AsyncSession,
        lifetime: ShareLifetime = "24h"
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
        expires_at = int(time.time()) + LIFETIMES[lifetime]
        add_share(Share(token_hash=key, owner=user.id, filename=filename, size_bytes=size, expires_at=expires_at, lifetime=lifetime), session)
        user.used_bytes += size
        await session.commit()
    except BaseException:
        await session.rollback()
        dest.unlink(missing_ok=True)
        raise
    finally:
        for ufile in ufiles:
            await ufile.close()
    return {"status": "200", "id": token, "expires_at": expires_at, "lifetime": lifetime,
            "one_time": lifetime == "once"}


def live_share(row: Share | None) -> Share:
    if not row or row.pending_delete or row.expires_at <= time.time():
        raise HTTPException(404, "Ссылка не найдена или истекла")
    return row


def share_path(row: Share) -> Path:
    path = storage_file(row.token_hash)
    if not path.is_file() or path.is_symlink() or path.stat().st_size != row.size_bytes:
        raise HTTPException(404, "Ссылка не найдена или истекла")
    return path


def landing_page(token: str, row: Share) -> HTMLResponse:
    filename = html.escape(row.filename, quote=True)
    expiry = datetime.fromtimestamp(row.expires_at, tz=timezone.utc)
    expiry_text = expiry.strftime("%d.%m.%Y %H:%M UTC")
    return HTMLResponse(f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Одноразовая ссылка | облако.</title><link rel="stylesheet" href="/static/share-download.css"></head>
<body><main><p class="brand">облако<span>.</span></p><h1>Одноразовая ссылка</h1>
<p class="filename">{filename}</p><p>Файл доступен для одного завершённого скачивания.
Просмотр страницы не расходует ссылку. Ссылка действует до <time datetime="{expiry.isoformat()}">{expiry_text}</time>. После передачи файла сервер удалит эту копию.</p>
<form method="post" action="/sharing/download/{token}"><button type="submit">Скачать файл</button></form>
</main></body></html>""")


async def download_share(
        token: str,
        session: AsyncSession
) -> Response:
    row = live_share(await by_token(digest(token), session))
    await lock_user(row.owner, session)
    row = live_share(await by_token(digest(token), session))
    path = share_path(row)
    if row.lifetime == "once":
        if row.claim_id:
            raise HTTPException(409, "Скачивание уже начато")
        return landing_page(token, row)
    return FileResponse(path, filename=row.filename, media_type="application/octet-stream")


async def finish_download(key: str, owner: int, claim_id: str, consume: bool) -> None:
    try:
        async with SesMaker() as session:
            await lock_user(owner, session)
            row = await by_token(key, session)
            if not row or row.owner != owner or row.claim_id != claim_id:
                return
            if consume or row.expires_at <= time.time():
                row.pending_delete = True
            else:
                row.claim_id = None
                row.claimed_at = None
            await session.commit()
            if row.pending_delete:
                await remove_pending_share(key, owner)
    except Exception:
        # Keep the durable state fail-closed; periodic cleanup retries it.
        logging.getLogger(__name__).exception("One-time share finalization failed")
    finally:
        ACTIVE_CLAIMS.pop(claim_id, None)


async def claim_download(token: str, session: AsyncSession) -> OneTimeDownload:
    key = digest(token)
    row = live_share(await by_token(key, session))
    await lock_user(row.owner, session)
    row = live_share(await by_token(key, session))
    if row.lifetime != "once":
        raise HTTPException(400, "Эта ссылка не одноразовая")
    if row.claim_id:
        raise HTTPException(409, "Скачивание уже начато")

    path = share_path(row)
    owner, filename, size_bytes = row.owner, row.filename, row.size_bytes
    claim_id = secrets.token_hex(32)
    row.claim_id = claim_id
    row.claimed_at = int(time.time())
    ACTIVE_CLAIMS[claim_id] = time.monotonic() + CLAIM_START_TIMEOUT
    try:
        await session.commit()
    except BaseException:
        ACTIVE_CLAIMS.pop(claim_id, None)
        raise

    async def finalize(consume: bool) -> None:
        await finish_download(key, owner, claim_id, consume)

    def start() -> bool:
        if not active_claim(claim_id):
            return False
        ACTIVE_CLAIMS[claim_id] = None
        return True

    return OneTimeDownload(path, filename, size_bytes, finalize, start)


async def revoke(
        user: User,
        token: str,
        session: AsyncSession
) -> dict:
    user = await lock_user(user.id, session)
    row = await by_token(digest(token), session)
    if not row or row.owner != user.id:
        raise HTTPException(404, "Ссылка не найдена")
    if active_claim(row.claim_id):
        raise HTTPException(409, "Скачивание уже начато")
    row.pending_delete = True
    owner, key = row.owner, row.token_hash
    await session.commit()
    await remove_pending_share(key, owner)
    return {"status": "200"}
