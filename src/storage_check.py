"""Refuse to start when database metadata and local storage disagree.

Never delete or reconstruct a user's data on startup. A failed check means
the operator must inspect the database and storage backup together.
"""
from sqlalchemy import select

from src.config import BASE_DIR
from src.catalogs.config import UCATALOGS_DIR
from src.sharing.config import UFILES_DIR
from src.catalogs.schemas import File
from src.users.schemas import User
from src.sharing.schemas import Share
from src.catalogs.utils import file_path, user_root
from src.database.database import SesMaker


def verify_storage_roots() -> None:
    static = (BASE_DIR / "static").resolve()
    for a, b in ((UCATALOGS_DIR, UFILES_DIR), (UCATALOGS_DIR, static), (UFILES_DIR, static)):
        if a.is_relative_to(b) or b.is_relative_to(a):
            raise RuntimeError("Storage roots must not overlap one another or static/")
    for directory in (UCATALOGS_DIR, UFILES_DIR):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)


async def verify_storage():
    verify_storage_roots()
    async with SesMaker() as session:
        users = list(await session.scalars(select(User)))
        files = list(await session.scalars(select(File)))
        shares = list(await session.scalars(select(Share)))
        for user in users:
            try:
                root = user_root(user)
                expected = {file_path(user, row): row.size_bytes for row in files if row.owner == user.id}
                actual = set()
                for entry in root.rglob("*"):
                    if entry.is_symlink():
                        raise ValueError("Symlink in storage")
                    if entry.is_file():
                        actual.add(entry)
                if actual != set(expected) or any(entry.stat().st_size != expected[entry] for entry in actual):
                    raise ValueError("Unexpected or missing catalog file")
                if user.used_bytes != sum(expected.values()) + sum(s.size_bytes for s in shares if s.owner == user.id):
                    raise ValueError("Storage usage mismatch")
            except Exception as exc:
                raise RuntimeError("Catalog metadata and files disagree; inspect backups before restart") from exc
        expected_roots = {user.directory for user in users}
        if {entry.name for entry in UCATALOGS_DIR.iterdir()} != expected_roots:
            raise RuntimeError("Untracked catalog data/staging detected; inspect before restart")
        expected_shares = {s.token_hash: s.size_bytes for s in shares}
        for entry in UFILES_DIR.iterdir():
            if entry.is_symlink() or not entry.is_file() or entry.name not in expected_shares or entry.stat().st_size != expected_shares[entry.name]:
                raise RuntimeError("Untracked or inconsistent share data; inspect before restart")
        if {entry.name for entry in UFILES_DIR.iterdir()} != set(expected_shares):
            raise RuntimeError("Missing share data; inspect before restart")
