from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.catalogs.schemas import File
from src.users.schemas import User


async def owner_files(user: User, session: AsyncSession) -> list[File]:
    return list(await session.scalars(select(File).where(File.owner == user.id)))


async def by_id(
        user: User,
        file_id: int,
        session: AsyncSession
) -> File | None:
    return await session.scalar(select(File).where(File.owner == user.id, File.id == file_id))


def add_file(file: File, session: AsyncSession) -> None:
    session.add(file)


async def delete_file(file: File, session: AsyncSession) -> None:
    await session.delete(file)
