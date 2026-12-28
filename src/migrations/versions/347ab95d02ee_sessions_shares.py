"""Revocable authentication sessions and time-limited sharing."""
from alembic import op
import sqlalchemy as sa

revision = "347ab95d02ee"
down_revision = "8d4a0f7c1e92"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("auth_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.BigInteger, nullable=False))
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])
    op.create_index("ix_auth_sessions_expires_at", "auth_sessions", ["expires_at"])
    op.create_table("shares",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("owner", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("expires_at", sa.BigInteger, nullable=False),
        sa.CheckConstraint("size_bytes >= 0", name="ck_shares_size_nonnegative"))
    op.create_index("ix_shares_owner", "shares", ["owner"])
    op.create_index("ix_shares_expires_at", "shares", ["expires_at"])

def downgrade():
    op.drop_table("shares")
    op.drop_table("auth_sessions")
