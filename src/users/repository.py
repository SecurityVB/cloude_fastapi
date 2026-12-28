from sqlalchemy import select
from src.users.schemas import User, Role

async def get_user(username, session):
    return await session.scalar(select(User).where(User.username == username))

async def quota(user_id, session):
    return (await session.execute(select(User.used_bytes, Role.limit_bytes)
        .join_from(User, Role, User.role == Role.name).where(User.id == user_id))).one()

async def lock_user(user_id, session):
    return await session.scalar(select(User).where(User.id == user_id)
        .with_for_update().execution_options(populate_existing=True))
