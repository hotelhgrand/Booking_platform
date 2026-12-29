"""Add branch cleaning_buffer_minutes for room turnaround management

Revision ID: c9f1a4b7d208
Revises: e8a3c1d9f4b2
Create Date: 2026-12-29 10:05:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "c9f1a4b7d208"
down_revision = "e8a3c1d9f4b2"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("branches", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "cleaning_buffer_minutes",
                sa.Integer(),
                server_default=sa.text("0"),
                nullable=False,
            )
        )
        batch_op.create_check_constraint(
            "ck_branches_cleaning_buffer_valid",
            "cleaning_buffer_minutes >= 0 AND cleaning_buffer_minutes <= 1440",
        )


def downgrade():
    with op.batch_alter_table("branches", schema=None) as batch_op:
        batch_op.drop_constraint("ck_branches_cleaning_buffer_valid", type_="check")
        batch_op.drop_column("cleaning_buffer_minutes")
