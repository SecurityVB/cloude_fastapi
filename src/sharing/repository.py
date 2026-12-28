from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession

from src.sharing.schemas import Share


async def owner_shares(user_id: int, session: AsyncSession) -> list[Share]:
    return list(await session.scalars(select(Share).where(Share.owner == user_id)))


async def expired_owners(session: AsyncSession, now: int) -> list[int]:
    return list(await session.scalars(select(Share.owner).where(or_(
        Share.expires_at <= now, Share.pending_delete.is_(True), Share.claim_id.is_not(None)
    )).distinct()))


async def by_token(token_hash: str, session: AsyncSession) -> Share | None:
    return await session.scalar(select(Share).where(Share.token_hash == token_hash).execution_options(populate_existing=True))


def add_share(share: Share, session: AsyncSession) -> None:
    session.add(share)


async def delete_share(share: Share, session: AsyncSession) -> None:
    await session.delete(share)
