from sqlalchemy import select, delete, func, text
from src.users.schemas import User, Role, AuthSession

async def get_user(username, session):
    return await session.scalar(select(User).where(User.username == username))

async def quota(user_id, session):
    return (await session.execute(select(User.used_bytes, Role.limit_bytes)
        .join_from(User, Role, User.role == Role.name).where(User.id == user_id))).one()

async def lock_user(user_id, session):
    return await session.scalar(select(User).where(User.id == user_id)
        .with_for_update().execution_options(populate_existing=True))

async def add_auth_session(token, user_id, expires_at, now, session):
    await session.execute(delete(AuthSession).where(AuthSession.expires_at <= now))
    existing = list(await session.scalars(select(AuthSession).where(AuthSession.user_id == user_id)
                    .order_by(AuthSession.expires_at.desc(), AuthSession.token_hash)))
    for row in existing[9:]:
        await session.delete(row)
    session.add(AuthSession(token_hash=token, user_id=user_id, expires_at=expires_at))

async def revoke_session(token, session):
    await session.execute(delete(AuthSession).where(AuthSession.token_hash == token))

async def session_by_token(token, session):
    return await session.get(AuthSession, token)

async def user_by_id(user_id, session):
    return await session.get(User, user_id)

def add_user(user, session):
    session.add(user)

async def global_storage_usage(session):
    # Serialize global capacity reservations across database connections/workers.
    await session.execute(text("SELECT pg_advisory_xact_lock(908413214)"))
    return await session.scalar(select(func.coalesce(func.sum(User.used_bytes), 0)))
