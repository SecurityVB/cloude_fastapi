from typing import Annotated

from fastapi import Depends, Request, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from src.users.jwt import verify_jwt
from src.database.database import get_session
from src.users.schemas import User
from src.users.repository import session_by_token, user_by_id
from src.users.service import token_hash
import time


async def get_current_user(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> User:

    access_token = request.cookies.get("access_token")
    if access_token is None:
        raise HTTPException(401, "Не авторизован")

    try:
        payload = verify_jwt(access_token)
        user_id = int(payload["sub"])
        if not 0 < user_id <= 2147483647:
            raise ValueError("Invalid user ID")
    except (ValueError, TypeError, KeyError, OverflowError):
        raise HTTPException(401, "Недействительный токен")

    auth_session = await session_by_token(token_hash(payload["jti"]), session)
    if auth_session is None or auth_session.user_id != user_id or auth_session.expires_at <= time.time():
        raise HTTPException(401, "Сеанс завершён")
    user = await user_by_id(user_id, session)

    if user is None:
        raise HTTPException(401, "Пользователь не найден")

    return user

CurrentUser = Annotated[User, Depends(get_current_user)]