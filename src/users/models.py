from typing import Annotated
from pydantic import BaseModel, EmailStr, StringConstraints

Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]


class UserIn(BaseModel):
    username: Username
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class UserCreate(UserIn):
    password: Password
    email: EmailStr
