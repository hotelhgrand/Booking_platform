import sqlalchemy as sa
from sqlalchemy import CheckConstraint, Index, text

from app.extensions import db
from app.models.base import TimestampMixin, utcnow

OWNER_INVITATION_STATUSES = ("pending", "accepted", "revoked", "expired")
SMTP_SECURITY_MODES = ("starttls", "ssl", "none")
SMTP_TEST_STATUSES = ("untested", "verified", "failed")
CLOUDINARY_TEST_STATUSES = ("untested", "verified", "failed")


class OwnerInvitation(TimestampMixin, db.Model):
    """Single-use invitation allowing an authorized Owner to onboard an additional Owner."""

    __tablename__ = "owner_invitations"
    __table_args__ = (
        CheckConstraint(
            "role = 'owner'",
            name="ck_owner_invitations_role_owner",
        ),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')",
            name="ck_owner_invitations_status_valid",
        ),
        Index("ix_owner_invitations_email_status", "email", "status"),
    )

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    role = db.Column(
        db.String(30),
        nullable=False,
        default="owner",
        server_default="owner",
    )
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    status = db.Column(
        db.String(20),
        nullable=False,
        default="pending",
        server_default="pending",
        index=True,
    )
    invited_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    accepted_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    accepted_at = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_at = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    inviter = db.relationship("User", foreign_keys=[invited_by], lazy="select")
    accepted_user = db.relationship("User", foreign_keys=[accepted_user_id], lazy="select")
    revoker = db.relationship("User", foreign_keys=[revoked_by], lazy="select")


class AdminAuditLog(db.Model):
    """Persistent administrative audit trail for Owner, Manager, Staff, Payroll, and Settings actions."""

    __tablename__ = "admin_audit_logs"
    __table_args__ = (
        Index("ix_admin_audit_logs_action_created", "action", "created_at"),
        Index("ix_admin_audit_logs_target", "target_type", "target_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    actor_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    actor_email = db.Column(db.String(255), nullable=True)
    action = db.Column(db.String(80), nullable=False, index=True)
    target_type = db.Column(db.String(50), nullable=False, index=True)
    target_id = db.Column(db.String(80), nullable=True)
    target_label = db.Column(db.String(255), nullable=True)
    reason = db.Column(db.String(500), nullable=True)
    details = db.Column(db.JSON, nullable=True)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        index=True,
    )

    actor = db.relationship("User", foreign_keys=[actor_user_id], lazy="select")


class SmtpSettingsRecord(TimestampMixin, db.Model):
    """Persistent Owner-configured SMTP delivery settings with encrypted credential storage."""

    __tablename__ = "smtp_settings"
    __table_args__ = (
        CheckConstraint(
            "security_mode IN ('starttls', 'ssl', 'none')",
            name="ck_smtp_settings_security_mode_valid",
        ),
        CheckConstraint(
            "port >= 1 AND port <= 65535",
            name="ck_smtp_settings_port_valid",
        ),
        CheckConstraint(
            "last_test_status IN ('untested', 'verified', 'failed')",
            name="ck_smtp_settings_test_status_valid",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    host = db.Column(db.String(255), nullable=False, default="")
    port = db.Column(db.Integer, nullable=False, default=587, server_default=text("587"))
    security_mode = db.Column(
        db.String(20),
        nullable=False,
        default="starttls",
        server_default="starttls",
    )
    from_name = db.Column(
        db.String(120),
        nullable=False,
        default="HotelHGrand",
        server_default="HotelHGrand",
    )
    from_email = db.Column(
        db.String(255),
        nullable=False,
        default="contact@hotelhgrand.in",
        server_default="contact@hotelhgrand.in",
    )
    username = db.Column(db.String(255), nullable=False, default="")
    encrypted_password = db.Column(db.Text, nullable=True)
    last_tested_at = db.Column(db.DateTime(timezone=True), nullable=True)
    last_test_status = db.Column(
        db.String(20),
        nullable=False,
        default="untested",
        server_default="untested",
    )
    last_test_error = db.Column(db.String(300), nullable=True)
    updated_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    updated_by_user = db.relationship("User", foreign_keys=[updated_by_user_id], lazy="select")


class CloudinarySettingsRecord(TimestampMixin, db.Model):
    """Persistent Owner-managed Cloudinary metadata referencing a Supabase Vault secret."""

    __tablename__ = "cloudinary_settings"
    __table_args__ = (
        CheckConstraint(
            "last_test_status IN ('untested', 'verified', 'failed')",
            name="ck_cloudinary_settings_test_status_valid",
        ),
        CheckConstraint(
            "TRIM(cloud_name) <> ''",
            name="ck_cloudinary_settings_cloud_name_nonempty",
        ),
        CheckConstraint(
            "TRIM(api_key) <> ''",
            name="ck_cloudinary_settings_api_key_nonempty",
        ),
        CheckConstraint(
            "TRIM(vault_secret_id) <> ''",
            name="ck_cloudinary_settings_vault_secret_id_nonempty",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    cloud_name = db.Column(db.String(120), nullable=False)
    api_key = db.Column(db.String(120), nullable=False)
    vault_secret_id = db.Column(db.String(36), nullable=False)
    is_active = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=sa.true(),
    )
    last_tested_at = db.Column(db.DateTime(timezone=True), nullable=True)
    last_test_status = db.Column(
        db.String(20),
        nullable=False,
        default="untested",
        server_default="untested",
    )
    last_test_error = db.Column(db.String(300), nullable=True)
    updated_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    updated_by_user = db.relationship("User", foreign_keys=[updated_by_user_id], lazy="select")
