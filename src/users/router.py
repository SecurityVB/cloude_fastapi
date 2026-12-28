from fastapi import APIRouter, Request, Response
from sqlalchemy import delete
from src.users.schemas import AuthSession
from src.users.jwt import verify_jwt
from src.users.service import token_hash
from src.database.database import Session
from src.users.models import UserCreate, UserIn
from src.users.user_manager import CurrentUser
from src.users.service import register, authenticate, profile
from src.config import COOKIE_SECURE

UsersRouter = APIRouter(prefix="/users", tags=["users"])

@UsersRouter.post("/registration", status_code=201)
async def registration(data: UserCreate, response: Response, session: Session):
    return await register(data, response, session)

@UsersRouter.get("/login")
async def login_info():
    return {"detail":"Для входа отправьте username и password в JSON на POST /users/login"}

@UsersRouter.post("/login")
async def login(data: UserIn, response: Response, session: Session):
    return await authenticate(data, response, session)

@UsersRouter.get("/me")
async def me(user: CurrentUser, session: Session):
    return await profile(user, session)

@UsersRouter.post("/logout")
async def logout(request: Request, response: Response, session: Session):
    try:
        payload = verify_jwt(request.cookies.get("access_token", ""))
        await session.execute(delete(AuthSession).where(AuthSession.token_hash == token_hash(payload["jti"])))
        await session.commit()
    except ValueError:
        pass
    response.delete_cookie("access_token", path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    return {"status": "200"}
