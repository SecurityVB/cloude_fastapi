from sqlalchemy import select
from src.catalogs.schemas import File

async def owner_files(user, session):
    return list(await session.scalars(select(File).where(File.owner == user.id)))

async def by_id(user, file_id, session):
    return await session.scalar(select(File).where(File.owner == user.id, File.id == file_id))

def add_file(file, session):
    session.add(file)

async def delete_file(file, session):
    await session.delete(file)
