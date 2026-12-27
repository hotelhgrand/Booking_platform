"""Drop obsolete cloudinary_settings table and finalize Supabase/local media storage check

Revision ID: e8a3c1d9f4b2
Revises: d1e4b9c7a2f0
Create Date: 2026-12-28 00:40:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "e8a3c1d9f4b2"
down_revision = "d1e4b9c7a2f0"
branch_labels = None
depends_on = None

_OLD_SETTINGS_POLICY = "hhg_cloudinary_settings_owner_only"


def upgrade():
    bind = op.get_bind()

    # Clear Cloudinary references on migrated Supabase assets while preserving rows cleanly.
    bind.execute(
        sa.text(
            "UPDATE hotel_media_assets "
            "SET public_id = NULL "
            "WHERE storage_backend = 'supabase' AND public_id IS NOT NULL"
        )
    )
    # Preserve historical inactive records (e.g., id=15) without inventing replacement files.
    bind.execute(
        sa.text(
            "UPDATE hotel_media_assets "
            "SET storage_backend = 'local', public_id = NULL, storage_key = NULL, secure_url = NULL "
            "WHERE storage_backend = 'cloudinary' AND is_active IS FALSE"
        )
    )

    remaining_active = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM hotel_media_assets "
            "WHERE storage_backend = 'cloudinary' AND is_active IS TRUE"
        )
    ).scalar()
    if int(remaining_active or 0) > 0:
        raise RuntimeError(
            "Cannot finalize storage migration e8a3c1d9f4b2: "
            f"{remaining_active} active hotel_media_assets row(s) still reference 'cloudinary'."
        )

    with op.batch_alter_table("hotel_media_assets", schema=None) as batch_op:
        batch_op.drop_constraint(
            "ck_hotel_media_assets_storage_backend_valid",
            type_="check",
        )
        batch_op.create_check_constraint(
            "ck_hotel_media_assets_storage_backend_valid",
            "storage_backend IN ('supabase', 'local')",
        )

    if bind.dialect.name == "postgresql":
        op.execute(
            sa.text(
                f"DROP POLICY IF EXISTS {_OLD_SETTINGS_POLICY} ON public.cloudinary_settings"
            )
        )
    op.drop_table("cloudinary_settings")


def downgrade():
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
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("ALTER TABLE public.cloudinary_settings ENABLE ROW LEVEL SECURITY"))
        op.execute(
            sa.text(
                f"CREATE POLICY {_OLD_SETTINGS_POLICY} ON public.cloudinary_settings "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())"
            )
        )

    with op.batch_alter_table("hotel_media_assets", schema=None) as batch_op:
        batch_op.drop_constraint(
            "ck_hotel_media_assets_storage_backend_valid",
            type_="check",
        )
        batch_op.create_check_constraint(
            "ck_hotel_media_assets_storage_backend_valid",
            "storage_backend IN ('supabase', 'cloudinary', 'local')",
        )
