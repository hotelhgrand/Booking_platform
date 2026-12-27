"""add promotional_offers table for home marquee announcements

Revision ID: f7a2c8d14b90
Revises: e6f4a9c21b08
Create Date: 2026-12-27 06:35:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "f7a2c8d14b90"
down_revision = "e6f4a9c21b08"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "promotional_offers",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(length=140), nullable=False),
        sa.Column("marquee_text", sa.String(length=300), nullable=False),
        sa.Column("badge_text", sa.String(length=40), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=True),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("weekdays", sa.JSON(), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("updated_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="ck_promotional_offers_date_window",
        ),
        sa.ForeignKeyConstraint(["branch_id"], ["branches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_promotional_offers_branch_id",
        "promotional_offers",
        ["branch_id"],
        unique=False,
    )
    op.create_index(
        "ix_promotional_offers_branch_active",
        "promotional_offers",
        ["branch_id", "is_active"],
        unique=False,
    )
    op.create_index(
        "ix_promotional_offers_dates",
        "promotional_offers",
        ["start_date", "end_date"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_promotional_offers_dates", table_name="promotional_offers")
    op.drop_index("ix_promotional_offers_branch_active", table_name="promotional_offers")
    op.drop_index("ix_promotional_offers_branch_id", table_name="promotional_offers")
    op.drop_table("promotional_offers")
