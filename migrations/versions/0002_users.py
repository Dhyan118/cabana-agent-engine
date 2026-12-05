"""users table for email + password sign-in; audit actor holds an email

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04 14:50:00
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.alter_column("audit_log", "actor", type_=sa.String(length=254), existing_type=sa.String(length=50))


def downgrade() -> None:
    op.alter_column("audit_log", "actor", type_=sa.String(length=50), existing_type=sa.String(length=254))
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
