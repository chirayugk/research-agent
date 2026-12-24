"""Google sign-in, lifetime credits, payments (replaces the daily quota)

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users") as b:
        b.alter_column("password_hash", existing_type=sa.String(255), nullable=True)
        b.add_column(sa.Column("google_sub", sa.String(255), nullable=True))
        b.add_column(sa.Column("credits", sa.Integer, nullable=False, server_default="0"))
        b.drop_column("daily_run_quota")
    op.create_index("ix_users_google_sub", "users", ["google_sub"], unique=True)

    with op.batch_alter_table("runs") as b:
        b.add_column(sa.Column("charged", sa.Boolean, nullable=False, server_default=sa.false()))

    # Existing accounts that never ran a brief still get their one free brief.
    op.execute(
        "UPDATE users SET credits = 1 WHERE role = 'user' "
        "AND NOT EXISTS (SELECT 1 FROM runs WHERE runs.user_id = users.id)"
    )

    op.create_table(
        "payments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("provider", sa.String(16), nullable=False, server_default="razorpay"),
        sa.Column("provider_ref", sa.String(255), nullable=False, unique=True),
        sa.Column("amount_minor", sa.Integer, nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("credits", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_payments_user_id", "payments", ["user_id"])


def downgrade() -> None:
    op.drop_table("payments")
    with op.batch_alter_table("runs") as b:
        b.drop_column("charged")
    op.drop_index("ix_users_google_sub", table_name="users")
    with op.batch_alter_table("users") as b:
        b.add_column(sa.Column("daily_run_quota", sa.Integer))
        b.drop_column("credits")
        b.drop_column("google_sub")
        # Google-only users have no password; give them an unusable hash before NOT NULL.
        b.alter_column("password_hash", existing_type=sa.String(255), nullable=True)
    op.execute("UPDATE users SET password_hash = '!' WHERE password_hash IS NULL")
    with op.batch_alter_table("users") as b:
        b.alter_column("password_hash", existing_type=sa.String(255), nullable=False)
