import hashlib
import hmac
import re
import secrets
import time
from fastapi import HTTPException, Response
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool
from src.config import COOKIE_SECURE
from src.catalogs.utils import create_directory
from src.users.jwt import TOKEN_LIFETIME, create_jwt, verify_jwt
from src.users.repository import get_user, quota, add_auth_session, revoke_session, lock_user, add_user
from src.users.schemas import User
import shutil

ITERATIONS = 600_000

def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest}"

def verify_password(password, stored):
    if re.fullmatch(r"[a-f0-9]{64}", stored):
        return hmac.compare_digest(hashlib.sha256(password.encode()).hexdigest(), stored)
    try:
        algorithm, rounds, salt, digest = stored.split("$")
        if algorithm != "pbkdf2_sha256" or int(rounds) != ITERATIONS:
            return False
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS).hex()
        return hmac.compare_digest(candidate, digest)
    except (ValueError, TypeError):
        return False

def token_hash(jti):
    return hashlib.sha256(jti.encode()).hexdigest()

async def set_auth_cookie(response: Response, user_id: int, session):
    now = int(time.time())
    await lock_user(user_id, session)
    jti = secrets.token_hex(32)
    await add_auth_session(token_hash(jti), user_id, now+TOKEN_LIFETIME, now, session)
    await session.commit()
    response.set_cookie("access_token", create_jwt(user_id, jti), max_age=TOKEN_LIFETIME,
        httponly=True, secure=COOKIE_SECURE, samesite="lax", path="/")

async def register(data, response, session):
    if len(str(data.email)) > 255:
        raise HTTPException(422, "Email слишком длинный")
    password = await run_in_threadpool(hash_password, data.password)
    directory = create_directory()
    user = User(username=data.username, email=data.email, password=password, directory=directory.name)
    add_user(user, session)
    try:
        await session.commit()
    except BaseException as exc:
        await session.rollback()
        shutil.rmtree(directory)
        if isinstance(exc, IntegrityError):
            raise HTTPException(409, "Имя пользователя или email уже заняты") from exc
        raise
    await set_auth_cookie(response, user.id, session)
    return {"status": "200"}

async def authenticate(data, response, session):
    user = await get_user(data.username, session)
    # Use the same expensive check even for an unknown account.
    dummy = "pbkdf2_sha256$600000$00000000000000000000000000000000$" + "0" * 64
    valid = await run_in_threadpool(verify_password, data.password, user.password if user else dummy)
    if not user or not valid:
        raise HTTPException(401, "Неверный логин или пароль")
    if len(user.password) == 64:
        user.password = await run_in_threadpool(hash_password, data.password)
        await session.commit()
    await set_auth_cookie(response, user.id, session)
    return {"status": "200"}

async def profile(user, session):
    used, limit = await quota(user.id, session)
    return {"username": user.username, "email": user.email, "used_bytes": used, "limit_bytes": limit}

async def logout(token, response, session):
    try:
        payload = verify_jwt(token)
        await revoke_session(token_hash(payload["jti"]), session)
        await session.commit()
    except ValueError:
        pass
    response.delete_cookie("access_token", path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    return {"status": "200"}
