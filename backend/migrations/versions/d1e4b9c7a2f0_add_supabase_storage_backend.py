"""Allow supabase storage_backend on hotel_media_assets and add Storage RLS policies

Revision ID: d1e4b9c7a2f0
Revises: c9e2f4a8b1d0
Create Date: 2026-12-28 00:25:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "d1e4b9c7a2f0"
down_revision = "c9e2f4a8b1d0"
branch_labels = None
depends_on = None

_PUBLIC_MEDIA_POLICY = "hhg_hotel_media_public_read"
_PRIVATE_RECEIPT_POLICY = "hhg_expense_receipts_owner_read"

_PG_CREATE_STORAGE_POLICIES_SQL = f"""
DO $$
BEGIN
    IF to_regclass('storage.objects') IS NOT NULL THEN
        DROP POLICY IF EXISTS {_PUBLIC_MEDIA_POLICY} ON storage.objects;
        CREATE POLICY {_PUBLIC_MEDIA_POLICY}
            ON storage.objects
            FOR SELECT
            TO public
            USING (bucket_id = 'hotel-media');

        DROP POLICY IF EXISTS {_PRIVATE_RECEIPT_POLICY} ON storage.objects;
        CREATE POLICY {_PRIVATE_RECEIPT_POLICY}
            ON storage.objects
            FOR SELECT
            TO authenticated
            USING (bucket_id = 'expense-receipts' AND public.hhg_is_active_owner());
    END IF;
END
$$;
"""

_PG_DROP_STORAGE_POLICIES_SQL = f"""
DO $$
BEGIN
    IF to_regclass('storage.objects') IS NOT NULL THEN
        DROP POLICY IF EXISTS {_PRIVATE_RECEIPT_POLICY} ON storage.objects;
        DROP POLICY IF EXISTS {_PUBLIC_MEDIA_POLICY} ON storage.objects;
    END IF;
END
$$;
"""


def upgrade():
    with op.batch_alter_table("hotel_media_assets", schema=None) as batch_op:
        batch_op.drop_constraint(
            "ck_hotel_media_assets_storage_backend_valid",
            type_="check",
        )
        batch_op.create_check_constraint(
            "ck_hotel_media_assets_storage_backend_valid",
            "storage_backend IN ('supabase', 'cloudinary', 'local')",
        )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text(_PG_CREATE_STORAGE_POLICIES_SQL))


def downgrade():
    bind = op.get_bind()
    supabase_count = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM hotel_media_assets WHERE storage_backend = 'supabase'"
        )
    ).scalar()
    if int(supabase_count or 0) > 0:
        raise RuntimeError(
            "Cannot downgrade migration d1e4b9c7a2f0: "
            f"{supabase_count} hotel_media_assets row(s) use storage_backend = 'supabase'."
        )

    if bind.dialect.name == "postgresql":
        op.execute(sa.text(_PG_DROP_STORAGE_POLICIES_SQL))

    with op.batch_alter_table("hotel_media_assets", schema=None) as batch_op:
        batch_op.drop_constraint(
            "ck_hotel_media_assets_storage_backend_valid",
            type_="check",
        )
        batch_op.create_check_constraint(
            "ck_hotel_media_assets_storage_backend_valid",
            "storage_backend IN ('cloudinary', 'local')",
        )
