"""add ops no-show audit, staff/payroll void, media cover/order, and multi-owner/smtp tables

Revision ID: e6f4a9c21b08
Revises: c4e8a2b91d10
Create Date: 2026-12-25 14:55:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "e6f4a9c21b08"
down_revision = "c4e8a2b91d10"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("bookings", schema=None) as batch_op:
        batch_op.add_column(sa.Column("no_show_reason", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("no_show_marked_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("no_show_marked_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("no_show_initiator", sa.String(length=30), nullable=True))
        batch_op.add_column(sa.Column("no_show_source", sa.String(length=40), nullable=True))
        batch_op.create_index("ix_bookings_no_show_marked_by", ["no_show_marked_by"], unique=False)
        batch_op.create_index("ix_bookings_no_show_initiator", ["no_show_initiator"], unique=False)
        batch_op.create_foreign_key(
            "fk_bookings_no_show_marked_by_users",
            "users",
            ["no_show_marked_by"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_check_constraint(
            "ck_bookings_no_show_initiator_valid",
            "no_show_initiator IS NULL OR no_show_initiator IN ('manager', 'owner', 'system')",
        )

    with op.batch_alter_table("branch_staff", schema=None) as batch_op:
        batch_op.add_column(sa.Column("status_reason", sa.String(length=500), nullable=True))
        batch_op.add_column(sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("deactivated_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("terminated_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("termination_date", sa.Date(), nullable=True))
        batch_op.add_column(sa.Column("terminated_by", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_branch_staff_deactivated_by_users",
            "users",
            ["deactivated_by"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_branch_staff_terminated_by_users",
            "users",
            ["terminated_by"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.drop_constraint("ck_branch_staff_employment_status_valid", type_="check")
        batch_op.create_check_constraint(
            "ck_branch_staff_employment_status_valid",
            "employment_status IN ('active', 'inactive', 'terminated')",
        )

    with op.batch_alter_table("staff_salary_payments", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "entry_status",
                sa.String(length=20),
                nullable=False,
                server_default="recorded",
            )
        )
        batch_op.add_column(sa.Column("void_reason", sa.String(length=500), nullable=True))
        batch_op.add_column(sa.Column("voided_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("corrected_from_payment_id", sa.Integer(), nullable=True))
        batch_op.create_index("ix_staff_salary_payments_entry_status", ["entry_status"], unique=False)
        batch_op.create_foreign_key(
            "fk_staff_salary_payments_voided_by_users",
            "users",
            ["voided_by"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_staff_salary_payments_corrected_from",
            "staff_salary_payments",
            ["corrected_from_payment_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_check_constraint(
            "ck_staff_salary_payments_entry_status_valid",
            "entry_status IN ('recorded', 'voided', 'corrected')",
        )

    with op.batch_alter_table("hotel_media_assets", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "is_cover",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "sort_order",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("0"),
            )
        )

    op.create_table(
        "owner_invitations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("role", sa.String(length=30), nullable=False, server_default="owner"),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("invited_by", sa.Integer(), nullable=True),
        sa.Column("accepted_user_id", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role = 'owner'", name="ck_owner_invitations_role_owner"),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')",
            name="ck_owner_invitations_status_valid",
        ),
        sa.ForeignKeyConstraint(["invited_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["accepted_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_owner_invitations_email", "owner_invitations", ["email"], unique=False)
    op.create_index("ix_owner_invitations_status", "owner_invitations", ["status"], unique=False)
    op.create_index(
        "ix_owner_invitations_email_status",
        "owner_invitations",
        ["email", "status"],
        unique=False,
    )

    op.create_table(
        "admin_audit_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("actor_email", sa.String(length=255), nullable=True),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("target_type", sa.String(length=50), nullable=False),
        sa.Column("target_id", sa.String(length=80), nullable=True),
        sa.Column("target_label", sa.String(length=255), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_admin_audit_logs_action", "admin_audit_logs", ["action"], unique=False)
    op.create_index("ix_admin_audit_logs_target_type", "admin_audit_logs", ["target_type"], unique=False)
    op.create_index("ix_admin_audit_logs_created_at", "admin_audit_logs", ["created_at"], unique=False)
    op.create_index(
        "ix_admin_audit_logs_action_created",
        "admin_audit_logs",
        ["action", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_admin_audit_logs_target",
        "admin_audit_logs",
        ["target_type", "target_id"],
        unique=False,
    )

    op.create_table(
        "smtp_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("host", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("port", sa.Integer(), nullable=False, server_default=sa.text("587")),
        sa.Column("security_mode", sa.String(length=20), nullable=False, server_default="starttls"),
        sa.Column("from_name", sa.String(length=120), nullable=False, server_default="HotelHGrand"),
        sa.Column(
            "from_email",
            sa.String(length=255),
            nullable=False,
            server_default="contact@hotelhgrand.in",
        ),
        sa.Column("username", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("encrypted_password", sa.Text(), nullable=True),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_test_status", sa.String(length=20), nullable=False, server_default="untested"),
        sa.Column("last_test_error", sa.String(length=300), nullable=True),
        sa.Column("updated_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "security_mode IN ('starttls', 'ssl', 'none')",
            name="ck_smtp_settings_security_mode_valid",
        ),
        sa.CheckConstraint("port >= 1 AND port <= 65535", name="ck_smtp_settings_port_valid"),
        sa.CheckConstraint(
            "last_test_status IN ('untested', 'verified', 'failed')",
            name="ck_smtp_settings_test_status_valid",
        ),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade():
    op.drop_table("smtp_settings")
    op.drop_index("ix_admin_audit_logs_target", table_name="admin_audit_logs")
    op.drop_index("ix_admin_audit_logs_action_created", table_name="admin_audit_logs")
    op.drop_index("ix_admin_audit_logs_created_at", table_name="admin_audit_logs")
    op.drop_index("ix_admin_audit_logs_target_type", table_name="admin_audit_logs")
    op.drop_index("ix_admin_audit_logs_action", table_name="admin_audit_logs")
    op.drop_table("admin_audit_logs")

    op.drop_index("ix_owner_invitations_email_status", table_name="owner_invitations")
    op.drop_index("ix_owner_invitations_status", table_name="owner_invitations")
    op.drop_index("ix_owner_invitations_email", table_name="owner_invitations")
    op.drop_table("owner_invitations")

    with op.batch_alter_table("hotel_media_assets", schema=None) as batch_op:
        batch_op.drop_column("sort_order")
        batch_op.drop_column("is_cover")

    with op.batch_alter_table("staff_salary_payments", schema=None) as batch_op:
        batch_op.drop_constraint("ck_staff_salary_payments_entry_status_valid", type_="check")
        batch_op.drop_constraint("fk_staff_salary_payments_corrected_from", type_="foreignkey")
        batch_op.drop_constraint("fk_staff_salary_payments_voided_by_users", type_="foreignkey")
        batch_op.drop_index("ix_staff_salary_payments_entry_status")
        batch_op.drop_column("corrected_from_payment_id")
        batch_op.drop_column("voided_at")
        batch_op.drop_column("voided_by")
        batch_op.drop_column("void_reason")
        batch_op.drop_column("entry_status")

    with op.batch_alter_table("branch_staff", schema=None) as batch_op:
        batch_op.drop_constraint("ck_branch_staff_employment_status_valid", type_="check")
        batch_op.create_check_constraint(
            "ck_branch_staff_employment_status_valid",
            "employment_status IN ('active', 'inactive')",
        )
        batch_op.drop_constraint("fk_branch_staff_terminated_by_users", type_="foreignkey")
        batch_op.drop_constraint("fk_branch_staff_deactivated_by_users", type_="foreignkey")
        batch_op.drop_column("terminated_by")
        batch_op.drop_column("termination_date")
        batch_op.drop_column("terminated_at")
        batch_op.drop_column("deactivated_by")
        batch_op.drop_column("deactivated_at")
        batch_op.drop_column("status_reason")

    with op.batch_alter_table("bookings", schema=None) as batch_op:
        batch_op.drop_constraint("ck_bookings_no_show_initiator_valid", type_="check")
        batch_op.drop_constraint("fk_bookings_no_show_marked_by_users", type_="foreignkey")
        batch_op.drop_index("ix_bookings_no_show_initiator")
        batch_op.drop_index("ix_bookings_no_show_marked_by")
        batch_op.drop_column("no_show_source")
        batch_op.drop_column("no_show_initiator")
        batch_op.drop_column("no_show_marked_at")
        batch_op.drop_column("no_show_marked_by")
        batch_op.drop_column("no_show_reason")
