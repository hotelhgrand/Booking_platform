"""Add users.supabase_user_id mapping and PostgreSQL Row Level Security policies

Revision ID: a8c4e9b21d30
Revises: f7a2c8d14b90
Create Date: 2026-12-27 12:40:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "a8c4e9b21d30"
down_revision = "f7a2c8d14b90"
branch_labels = None
depends_on = None


_PG_HELPER_FUNCTIONS_SQL = """
CREATE OR REPLACE FUNCTION public.hhg_request_sub()
RETURNS text
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    raw_sub text;
    raw_claims text;
    parsed_sub text;
BEGIN
    raw_sub := NULLIF(BTRIM(current_setting('request.jwt.claim.sub', true)), '');
    IF raw_sub IS NOT NULL THEN
        RETURN raw_sub;
    END IF;

    raw_claims := NULLIF(BTRIM(current_setting('request.jwt.claims', true)), '');
    IF raw_claims IS NOT NULL THEN
        BEGIN
            parsed_sub := NULLIF(BTRIM(raw_claims::jsonb ->> 'sub'), '');
            RETURN parsed_sub;
        EXCEPTION WHEN others THEN
            RETURN NULL;
        END;
    END IF;

    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION public.hhg_current_user_row(
    OUT out_user_id integer,
    OUT out_role text,
    OUT out_branch_id integer
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT u.id, u.role, u.branch_id
    FROM public.users u
    WHERE u.supabase_user_id = public.hhg_request_sub()
      AND u.is_active IS TRUE
    LIMIT 1;
$$;

CREATE OR REPLACE FUNCTION public.hhg_current_user_id()
RETURNS integer
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT out_user_id FROM public.hhg_current_user_row();
$$;

CREATE OR REPLACE FUNCTION public.hhg_is_active_owner()
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT COALESCE((SELECT out_role = 'owner' FROM public.hhg_current_user_row()), FALSE);
$$;

CREATE OR REPLACE FUNCTION public.hhg_current_staff_branch_id()
RETURNS integer
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT CASE
        WHEN out_role = 'branch_manager' THEN out_branch_id
        ELSE NULL
    END
    FROM public.hhg_current_user_row();
$$;
"""

_PG_BACKFILL_SUPABASE_IDS_SQL = """
DO $$
BEGIN
    IF to_regclass('auth.users') IS NOT NULL THEN
        UPDATE public.users u
        SET supabase_user_id = matched.auth_id
        FROM (
            SELECT
                pu.id AS public_user_id,
                (array_agg(au.id::text ORDER BY au.created_at ASC, au.id ASC))[1] AS auth_id,
                COUNT(DISTINCT au.id) AS match_count
            FROM public.users pu
            JOIN auth.users au
              ON LOWER(BTRIM(pu.email)) = LOWER(BTRIM(au.email))
             AND au.deleted_at IS NULL
            WHERE pu.supabase_user_id IS NULL
            GROUP BY pu.id
        ) matched
        WHERE u.id = matched.public_user_id
          AND matched.match_count = 1
          AND NOT EXISTS (
              SELECT 1
              FROM public.users existing_u
              WHERE existing_u.supabase_user_id = matched.auth_id
                AND existing_u.id <> u.id
          );
    END IF;
END
$$;
"""

_RLS_TABLES_AND_POLICIES: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "branches",
        (
            (
                "hhg_branches_select_active_or_owner",
                "CREATE POLICY hhg_branches_select_active_or_owner ON public.branches "
                "FOR SELECT USING (is_active IS TRUE OR public.hhg_is_active_owner() "
                "OR id = public.hhg_current_staff_branch_id())",
            ),
            (
                "hhg_branches_owner_write",
                "CREATE POLICY hhg_branches_owner_write ON public.branches "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "room_categories",
        (
            (
                "hhg_room_categories_select_public",
                "CREATE POLICY hhg_room_categories_select_public ON public.room_categories "
                "FOR SELECT USING (TRUE)",
            ),
            (
                "hhg_room_categories_staff_write",
                "CREATE POLICY hhg_room_categories_staff_write ON public.room_categories "
                "FOR ALL USING (public.hhg_is_active_owner() OR branch_id = public.hhg_current_staff_branch_id()) "
                "WITH CHECK (public.hhg_is_active_owner() OR branch_id = public.hhg_current_staff_branch_id())",
            ),
        ),
    ),
    (
        "promotional_offers",
        (
            (
                "hhg_promotional_offers_select_public_or_staff",
                "CREATE POLICY hhg_promotional_offers_select_public_or_staff ON public.promotional_offers "
                "FOR SELECT USING (is_active IS TRUE OR public.hhg_is_active_owner() "
                "OR (branch_id IS NOT NULL AND branch_id = public.hhg_current_staff_branch_id()))",
            ),
            (
                "hhg_promotional_offers_staff_write",
                "CREATE POLICY hhg_promotional_offers_staff_write ON public.promotional_offers "
                "FOR ALL USING (public.hhg_is_active_owner() "
                "OR (branch_id IS NOT NULL AND branch_id = public.hhg_current_staff_branch_id())) "
                "WITH CHECK (public.hhg_is_active_owner() "
                "OR (branch_id IS NOT NULL AND branch_id = public.hhg_current_staff_branch_id()))",
            ),
        ),
    ),
    (
        "hotel_media_assets",
        (
            (
                "hhg_hotel_media_select_public",
                "CREATE POLICY hhg_hotel_media_select_public ON public.hotel_media_assets "
                "FOR SELECT USING (TRUE)",
            ),
            (
                "hhg_hotel_media_staff_write",
                "CREATE POLICY hhg_hotel_media_staff_write ON public.hotel_media_assets "
                "FOR ALL USING (public.hhg_is_active_owner() "
                "OR (branch_id IS NOT NULL AND branch_id = public.hhg_current_staff_branch_id())) "
                "WITH CHECK (public.hhg_is_active_owner() "
                "OR (branch_id IS NOT NULL AND branch_id = public.hhg_current_staff_branch_id()))",
            ),
        ),
    ),
    (
        "users",
        (
            (
                "hhg_users_select_self_or_owner",
                "CREATE POLICY hhg_users_select_self_or_owner ON public.users "
                "FOR SELECT USING ("
                "public.hhg_is_active_owner() "
                "OR (supabase_user_id IS NOT NULL AND supabase_user_id = public.hhg_request_sub())"
                ")",
            ),
            (
                "hhg_users_owner_modify",
                "CREATE POLICY hhg_users_owner_modify ON public.users "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "rooms",
        (
            (
                "hhg_rooms_staff_scoped",
                "CREATE POLICY hhg_rooms_staff_scoped ON public.rooms "
                "FOR ALL USING (public.hhg_is_active_owner() OR branch_id = public.hhg_current_staff_branch_id()) "
                "WITH CHECK (public.hhg_is_active_owner() OR branch_id = public.hhg_current_staff_branch_id())",
            ),
        ),
    ),
    (
        "bookings",
        (
            (
                "hhg_bookings_select_scoped",
                "CREATE POLICY hhg_bookings_select_scoped ON public.bookings "
                "FOR SELECT USING ("
                "public.hhg_is_active_owner() "
                "OR branch_id = public.hhg_current_staff_branch_id() "
                "OR (user_id IS NOT NULL AND user_id = public.hhg_current_user_id())"
                ")",
            ),
            (
                "hhg_bookings_staff_write",
                "CREATE POLICY hhg_bookings_staff_write ON public.bookings "
                "FOR ALL USING (public.hhg_is_active_owner() OR branch_id = public.hhg_current_staff_branch_id()) "
                "WITH CHECK (public.hhg_is_active_owner() OR branch_id = public.hhg_current_staff_branch_id())",
            ),
        ),
    ),
    (
        "payments",
        (
            (
                "hhg_payments_select_scoped",
                "CREATE POLICY hhg_payments_select_scoped ON public.payments "
                "FOR SELECT USING ("
                "public.hhg_is_active_owner() "
                "OR (user_id IS NOT NULL AND user_id = public.hhg_current_user_id()) "
                "OR EXISTS ("
                "SELECT 1 FROM public.bookings b "
                "WHERE b.id = payments.booking_id "
                "AND b.branch_id = public.hhg_current_staff_branch_id()"
                ")"
                ")",
            ),
            (
                "hhg_payments_staff_write",
                "CREATE POLICY hhg_payments_staff_write ON public.payments "
                "FOR ALL USING ("
                "public.hhg_is_active_owner() "
                "OR EXISTS ("
                "SELECT 1 FROM public.bookings b "
                "WHERE b.id = payments.booking_id "
                "AND b.branch_id = public.hhg_current_staff_branch_id()"
                ")"
                ") "
                "WITH CHECK ("
                "public.hhg_is_active_owner() "
                "OR EXISTS ("
                "SELECT 1 FROM public.bookings b "
                "WHERE b.id = payments.booking_id "
                "AND b.branch_id = public.hhg_current_staff_branch_id()"
                ")"
                ")",
            ),
        ),
    ),
    (
        "dashboard_notifications",
        (
            (
                "hhg_notifications_staff_scoped",
                "CREATE POLICY hhg_notifications_staff_scoped ON public.dashboard_notifications "
                "FOR ALL USING (public.hhg_is_active_owner() OR branch_id = public.hhg_current_staff_branch_id()) "
                "WITH CHECK (public.hhg_is_active_owner() OR branch_id = public.hhg_current_staff_branch_id())",
            ),
        ),
    ),
    (
        "customer_feedbacks",
        (
            (
                "hhg_feedbacks_owner_or_own",
                "CREATE POLICY hhg_feedbacks_owner_or_own ON public.customer_feedbacks "
                "FOR SELECT USING ("
                "public.hhg_is_active_owner() "
                "OR EXISTS ("
                "SELECT 1 FROM public.bookings b "
                "WHERE b.id = customer_feedbacks.booking_id "
                "AND b.user_id = public.hhg_current_user_id()"
                ")"
                ")",
            ),
            (
                "hhg_feedbacks_owner_write",
                "CREATE POLICY hhg_feedbacks_owner_write ON public.customer_feedbacks "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "branch_pricing_rules",
        (
            (
                "hhg_pricing_rules_staff_select",
                "CREATE POLICY hhg_pricing_rules_staff_select ON public.branch_pricing_rules "
                "FOR SELECT USING (public.hhg_is_active_owner() OR branch_id = public.hhg_current_staff_branch_id())",
            ),
            (
                "hhg_pricing_rules_owner_write",
                "CREATE POLICY hhg_pricing_rules_owner_write ON public.branch_pricing_rules "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "expenses",
        (
            (
                "hhg_expenses_owner_only",
                "CREATE POLICY hhg_expenses_owner_only ON public.expenses "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "branch_staff",
        (
            (
                "hhg_branch_staff_owner_only",
                "CREATE POLICY hhg_branch_staff_owner_only ON public.branch_staff "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "staff_attendance",
        (
            (
                "hhg_staff_attendance_owner_only",
                "CREATE POLICY hhg_staff_attendance_owner_only ON public.staff_attendance "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "staff_salary_payments",
        (
            (
                "hhg_staff_salary_owner_only",
                "CREATE POLICY hhg_staff_salary_owner_only ON public.staff_salary_payments "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "admin_audit_logs",
        (
            (
                "hhg_admin_audit_owner_only",
                "CREATE POLICY hhg_admin_audit_owner_only ON public.admin_audit_logs "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "owner_invitations",
        (
            (
                "hhg_owner_invitations_owner_only",
                "CREATE POLICY hhg_owner_invitations_owner_only ON public.owner_invitations "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "smtp_settings",
        (
            (
                "hhg_smtp_settings_owner_only",
                "CREATE POLICY hhg_smtp_settings_owner_only ON public.smtp_settings "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "pricing_audit_logs",
        (
            (
                "hhg_pricing_audit_owner_only",
                "CREATE POLICY hhg_pricing_audit_owner_only ON public.pricing_audit_logs "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "booking_idempotency_records",
        (
            (
                "hhg_idempotency_owner_only",
                "CREATE POLICY hhg_idempotency_owner_only ON public.booking_idempotency_records "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "payment_attempts",
        (
            (
                "hhg_payment_attempts_owner_only",
                "CREATE POLICY hhg_payment_attempts_owner_only ON public.payment_attempts "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "payment_webhook_events",
        (
            (
                "hhg_payment_webhooks_owner_only",
                "CREATE POLICY hhg_payment_webhooks_owner_only ON public.payment_webhook_events "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "token_blocklist",
        (
            (
                "hhg_token_blocklist_owner_only",
                "CREATE POLICY hhg_token_blocklist_owner_only ON public.token_blocklist "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
    (
        "alembic_version",
        (
            (
                "hhg_alembic_version_owner_only",
                "CREATE POLICY hhg_alembic_version_owner_only ON public.alembic_version "
                "FOR ALL USING (public.hhg_is_active_owner()) "
                "WITH CHECK (public.hhg_is_active_owner())",
            ),
        ),
    ),
)


def upgrade():
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("supabase_user_id", sa.String(length=36), nullable=True)
        )
    op.create_index(
        "ix_users_supabase_user_id",
        "users",
        ["supabase_user_id"],
        unique=True,
    )

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute(sa.text(_PG_BACKFILL_SUPABASE_IDS_SQL))
    op.execute(sa.text(_PG_HELPER_FUNCTIONS_SQL))

    for table_name, policies in _RLS_TABLES_AND_POLICIES:
        op.execute(sa.text(f"ALTER TABLE public.{table_name} ENABLE ROW LEVEL SECURITY"))
        for policy_name, create_sql in policies:
            op.execute(
                sa.text(f"DROP POLICY IF EXISTS {policy_name} ON public.{table_name}")
            )
            op.execute(sa.text(create_sql))


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table_name, policies in _RLS_TABLES_AND_POLICIES:
            for policy_name, _ in policies:
                op.execute(
                    sa.text(f"DROP POLICY IF EXISTS {policy_name} ON public.{table_name}")
                )
        for fn_sql in (
            "DROP FUNCTION IF EXISTS public.hhg_current_staff_branch_id()",
            "DROP FUNCTION IF EXISTS public.hhg_is_active_owner()",
            "DROP FUNCTION IF EXISTS public.hhg_current_user_id()",
            "DROP FUNCTION IF EXISTS public.hhg_current_user_row()",
            "DROP FUNCTION IF EXISTS public.hhg_request_sub()",
        ):
            op.execute(sa.text(fn_sql))

    op.drop_index("ix_users_supabase_user_id", table_name="users")
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("supabase_user_id")
