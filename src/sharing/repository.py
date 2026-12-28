from sqlalchemy import select
from src.sharing.schemas import Share

async def owner_shares(user_id, session):
    return list(await session.scalars(select(Share).where(Share.owner == user_id)))

async def expired_owners(session, now):
    return list(await session.scalars(select(Share.owner).where(Share.expires_at <= now).distinct()))
