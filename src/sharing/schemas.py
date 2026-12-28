from sqlalchemy import BigInteger, ForeignKey, String, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.database.database import Base


class Share(Base):
    __tablename__ = "shares"
    __table_args__ = (CheckConstraint("size_bytes >= 0", name="ck_shares_size_nonnegative"),)
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)
