from sqlalchemy import BigInteger, Boolean, ForeignKey, String, CheckConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from src.database.database import Base


class Share(Base):
    __tablename__ = "shares"
    __table_args__ = (
        CheckConstraint("size_bytes >= 0", name="ck_shares_size_nonnegative"),
        CheckConstraint("lifetime IN ('10m', '1h', '5h', '24h', 'once')", name="ck_shares_lifetime"),
        CheckConstraint(
            "(claim_id IS NULL AND claimed_at IS NULL) OR (lifetime = 'once' AND claim_id IS NOT NULL AND claimed_at IS NOT NULL)",
            name="ck_shares_claim"
        ),
    )
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)

    lifetime: Mapped[str] = mapped_column(String(4), server_default="24h")
    claim_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    pending_delete: Mapped[bool] = mapped_column(Boolean, server_default=false())
