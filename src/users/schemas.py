from sqlalchemy import BigInteger, String, ForeignKey, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.database.database import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("used_bytes >= 0", name="ck_users_used_nonnegative"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(
        String(30), unique=True
    )
    email: Mapped[str] = mapped_column(
        String(255), unique=True
    )
    password: Mapped[str] = mapped_column(
        String(255)
    )
    directory: Mapped[str] = mapped_column(
        String(255), unique=True
    )
    used_bytes: Mapped[int] = mapped_column(BigInteger, server_default="0")
    role: Mapped[str] = mapped_column(
        ForeignKey("roles.name"), default="default"
    )


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (CheckConstraint("limit_bytes >= 0", name="ck_roles_limit_nonnegative"),)

    name: Mapped[str] = mapped_column(String(20), primary_key=True)
    limit_bytes: Mapped[int] = mapped_column(BigInteger)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)
