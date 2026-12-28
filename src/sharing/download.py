import asyncio
import os
from contextlib import suppress
from pathlib import Path
from typing import Awaitable, Callable

from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse
from starlette.types import Scope, Receive, Send


class OneTimeDownload(FileResponse):
    """Send every byte via ASGI rather than a pathsend or Range response.

    The server can attest its completed stream, not the recipient's disk write.
    If the final send is ambiguous the capability is invalidated fail-closed.
    """

    def __init__(
            self,
            path: Path,
            filename: str,
            size_bytes: int,
            finalize: Callable[[bool], Awaitable[None]],
            start: Callable[[], bool]
    ):
        super().__init__(path, filename=filename, media_type="application/octet-stream")
        self.headers["content-length"] = str(size_bytes)
        self.headers["accept-ranges"] = "none"
        self.size_bytes = size_bytes
        self.finalize = finalize
        self.start = start

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self.start():
            from starlette.responses import JSONResponse
            return await JSONResponse({"detail": "Ссылка не найдена или истекла"}, status_code=404)(scope, receive, send)
        disconnected = asyncio.Event()
        final_attempted = False
        completed = False

        async def watch_disconnect() -> None:
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    disconnected.set()
                    return

        watcher = asyncio.create_task(watch_disconnect())
        try:
            with self.path.open("rb") as file:
                if os.fstat(file.fileno()).st_size != self.size_bytes:
                    raise OSError("Share content disagrees with advertised size")
                await send({"type": "http.response.start", "status": 200, "headers": self.raw_headers})
                remaining = self.size_bytes
                while remaining:
                    if disconnected.is_set():
                        return
                    chunk = await run_in_threadpool(file.read, min(self.chunk_size, remaining))
                    if not chunk:
                        raise OSError("Share content ended before advertised size")
                    remaining -= len(chunk)
                    if disconnected.is_set():
                        return
                    final_attempted = remaining == 0
                    await send({"type": "http.response.body", "body": chunk, "more_body": not final_attempted})
                if self.size_bytes == 0:
                    if disconnected.is_set():
                        return
                    final_attempted = True
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
                completed = True
        finally:
            watcher.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await watcher
            # A cancellation during or after the final send is ambiguous. A durable
            # claim is never made reusable in that case, even if cleanup is interrupted.
            task = asyncio.create_task(self.finalize(completed or final_attempted))
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise
