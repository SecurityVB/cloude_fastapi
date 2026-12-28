from sqlalchemy import select
from src.sharing.schemas import Share

async def owner_shares(user_id, session):
    return list(await session.scalars(select(Share).where(Share.owner == user_id)))

async def expired_owners(session, now):
    return list(await session.scalars(select(Share.owner).where(Share.expires_at <= now).distinct()))

async def by_token(token_hash, session):
    return await session.scalar(select(Share).where(Share.token_hash == token_hash).execution_options(populate_existing=True))

def add_share(share, session):
    session.add(share)

async def delete_share(share, session):
    await session.delete(share)
