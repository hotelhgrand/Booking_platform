"""Add composite indexes on bookings for admin dashboard queries

Revision ID: d4e8f2a1b9c3
Revises: c9f1a4b7d208
Create Date: 2026-12-31 06:35:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "d4e8f2a1b9c3"
down_revision = "c9f1a4b7d208"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    dialect = bind.dialect.name
    if dialect == "postgresql":
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_bookings_branch_checkin_id "
            "ON bookings (branch_id, check_in_at DESC, id DESC)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_bookings_checkin_id "
            "ON bookings (check_in_at DESC, id DESC)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_bookings_branch_status_checkin "
            "ON bookings (branch_id, status, check_in_at, id)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_bookings_branch_checkout_id "
            "ON bookings (branch_id, check_out_at, id)"
        )
    else:
        op.create_index(
            "ix_bookings_branch_checkin_id",
            "bookings",
            ["branch_id", sa.text("check_in_at DESC"), sa.text("id DESC")],
            if_not_exists=True,
        )
        op.create_index(
            "ix_bookings_checkin_id",
            "bookings",
            [sa.text("check_in_at DESC"), sa.text("id DESC")],
            if_not_exists=True,
        )
        op.create_index(
            "ix_bookings_branch_status_checkin",
            "bookings",
            ["branch_id", "status", "check_in_at", "id"],
            if_not_exists=True,
        )
        op.create_index(
            "ix_bookings_branch_checkout_id",
            "bookings",
            ["branch_id", "check_out_at", "id"],
            if_not_exists=True,
        )


def downgrade():
    bind = op.get_bind()
    dialect = bind.dialect.name
    if dialect == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_bookings_branch_checkout_id")
        op.execute("DROP INDEX IF EXISTS ix_bookings_branch_status_checkin")
        op.execute("DROP INDEX IF EXISTS ix_bookings_checkin_id")
        op.execute("DROP INDEX IF EXISTS ix_bookings_branch_checkin_id")
    else:
        op.drop_index("ix_bookings_branch_checkout_id", table_name="bookings")
        op.drop_index("ix_bookings_branch_status_checkin", table_name="bookings")
        op.drop_index("ix_bookings_checkin_id", table_name="bookings")
        op.drop_index("ix_bookings_branch_checkin_id", table_name="bookings")
