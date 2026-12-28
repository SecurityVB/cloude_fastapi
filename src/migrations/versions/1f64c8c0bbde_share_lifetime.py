"""Add optional short-lived and one-time sharing without changing existing links."""
from alembic import op
import sqlalchemy as sa


revision = "1f64c8c0bbde"
down_revision = "347ab95d02ee"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("shares", sa.Column("lifetime", sa.String(4), nullable=False, server_default="24h"))
    op.add_column("shares", sa.Column("claim_id", sa.String(64), nullable=True))
    op.add_column("shares", sa.Column("claimed_at", sa.BigInteger(), nullable=True))
    op.add_column("shares", sa.Column("pending_delete", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_check_constraint("ck_shares_lifetime", "shares", "lifetime IN ('10m', '1h', '5h', '24h', 'once')")
    op.create_check_constraint("ck_shares_claim", "shares",
                               "(claim_id IS NULL AND claimed_at IS NULL) OR (lifetime = 'once' AND claim_id IS NOT NULL AND claimed_at IS NOT NULL)")


def downgrade() -> None:
    # Do not silently turn an outstanding one-time capability into a reusable link.
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT count(*) FROM shares WHERE lifetime = 'once' OR pending_delete")):
        raise RuntimeError("Revoke one-time and pending shares before downgrading")
    op.drop_constraint("ck_shares_claim", "shares", type_="check")
    op.drop_constraint("ck_shares_lifetime", "shares", type_="check")
    op.drop_column("shares", "pending_delete")
    op.drop_column("shares", "claimed_at")
    op.drop_column("shares", "claim_id")
    op.drop_column("shares", "lifetime")
