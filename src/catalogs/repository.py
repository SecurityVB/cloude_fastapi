from sqlalchemy import select
from src.catalogs.schemas import File

async def owner_files(user, session):
    return list(await session.scalars(select(File).where(File.owner == user.id)))

async def by_id(user, file_id, session):
    return await session.scalar(select(File).where(File.owner == user.id, File.id == file_id))
