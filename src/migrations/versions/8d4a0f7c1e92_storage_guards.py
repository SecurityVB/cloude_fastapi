"""Seed default quota and add storage integrity guards."""
from alembic import op
from sqlalchemy import text
from src.config import DEFAULT_QUOTA_BYTES

revision = "8d4a0f7c1e92"
down_revision = "a29f3cc940ed"
branch_labels = None
depends_on = None

def upgrade():
    op.get_bind().execute(text("INSERT INTO roles(name, limit_bytes) VALUES ('default', :limit) ON CONFLICT(name) DO NOTHING"),
                          {"limit": DEFAULT_QUOTA_BYTES})
    op.create_check_constraint("ck_roles_limit_nonnegative", "roles", "limit_bytes >= 0")
    op.create_check_constraint("ck_users_used_nonnegative", "users", "used_bytes >= 0")
    op.create_check_constraint("ck_files_size_nonnegative", "files", "size_bytes >= 0")
    op.create_unique_constraint("uq_files_owner_path_name", "files", ["owner", "path", "filename"])

def downgrade():
    op.drop_constraint("uq_files_owner_path_name", "files", type_="unique")
    op.drop_constraint("ck_files_size_nonnegative", "files", type_="check")
    op.drop_constraint("ck_users_used_nonnegative", "users", type_="check")
    op.drop_constraint("ck_roles_limit_nonnegative", "roles", type_="check")
