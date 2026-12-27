"""Add cloudinary_settings table with Owner-only RLS referencing Supabase Vault

Revision ID: c9e2f4a8b1d0
Revises: a8c4e9b21d30
Create Date: 2026-12-27 23:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "c9e2f4a8b1d0"
down_revision = "a8c4e9b21d30"
branch_labels = None
depends_on = None

_POLICY_NAME = "hhg_cloudinary_settings_owner_only"


def upgrade():
    op.create_table(
        "cloudinary_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("cloud_name", sa.String(length=120), nullable=False),
        sa.Column("api_key", sa.String(length=120), nullable=False),
        sa.Column("vault_secret_id", sa.String(length=36), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_test_status",
            sa.String(length=20),
            nullable=False,
            server_default="untested",
        ),
        sa.Column("last_test_error", sa.String(length=300), nullable=True),
        sa.Column("updated_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "last_test_status IN ('untested', 'verified', 'failed')",
            name="ck_cloudinary_settings_test_status_valid",
        ),
        sa.CheckConstraint(
            "TRIM(cloud_name) <> ''",
            name="ck_cloudinary_settings_cloud_name_nonempty",
        ),
        sa.CheckConstraint(
            "TRIM(api_key) <> ''",
            name="ck_cloudinary_settings_api_key_nonempty",
        ),
        sa.CheckConstraint(
            "TRIM(vault_secret_id) <> ''",
            name="ck_cloudinary_settings_vault_secret_id_nonempty",
        ),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute(sa.text("ALTER TABLE public.cloudinary_settings ENABLE ROW LEVEL SECURITY"))
    op.execute(
        sa.text(f"DROP POLICY IF EXISTS {_POLICY_NAME} ON public.cloudinary_settings")
    )
    op.execute(
        sa.text(
            f"CREATE POLICY {_POLICY_NAME} ON public.cloudinary_settings "
            "FOR ALL USING (public.hhg_is_active_owner()) "
            "WITH CHECK (public.hhg_is_active_owner())"
        )
    )


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            sa.text(f"DROP POLICY IF EXISTS {_POLICY_NAME} ON public.cloudinary_settings")
        )
    op.drop_table("cloudinary_settings")
