from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
from urllib.parse import quote

from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_jwt,
)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy.exc import IntegrityError

from app.auth.decorators import get_current_user, owner_required
from app.auth.validators import validate_email, validate_full_name, validate_password
from app.extensions import db
from app.models import User
from app.models.base import utcnow
from app.routes.auth import _blocklist_token, _build_token_claims
from app.routes.helpers import (
    check_rate_limit_buckets,
    clear_rate_limit_buckets,
    enforce_rate_limit_buckets,
    get_client_ip,
    get_json_body,
    json_error,
    record_rate_limit_buckets,
)
from app.services.audit_service import record_admin_audit
from app.services.cloudinary_config_service import (
    CloudinaryConfigurationValidationError,
    CloudinaryConnectionError,
    CloudinaryVaultError,
    get_safe_cloudinary_status,
    test_cloudinary_settings,
    validate_and_save_cloudinary_settings,
)
from app.services.email_service import (
    EmailDeliveryFailedError,
    EmailDeliveryNotConfiguredError,
    SmtpConfigurationValidationError,
    get_safe_smtp_status,
    is_email_delivery_configured,
    send_owner_email_change_notice,
    send_owner_email_verification,
    send_smtp_test_email,
    validate_and_save_smtp_settings,
)
from app.services.supabase_auth_service import (
    SupabaseAuthInvalidCredentialsError,
    SupabaseAuthUnavailableError,
    is_supabase_auth_enabled,
    supabase_password_sign_in_session,
    supabase_update_user_password,
)

owner_settings_bp = Blueprint(
    "owner_settings",
    __name__,
    url_prefix="/api/auth/owner/settings",
)

EMAIL_VERIFICATION_SALT = "hotelhgrand-owner-email-change-v1"
EMAIL_VERIFICATION_PURPOSE = "owner_email_change"
EMAIL_VERIFICATION_TTL_MINUTES = 30
_PRIVILEGE_TAMPER_KEYS = ("role", "branch_id", "is_active", "permissions", "token_version")
_OWNER_SETTINGS_RATE_LIMIT_EXTENSION = "owner_settings_rate_limiter"
_OWNER_SETTINGS_RATE_LIMIT_MESSAGE = (
    "Too many account settings requests. Please wait a moment and try again."
)


def _owner_settings_rate_limits_enabled() -> bool:
    return bool(current_app.config.get("OWNER_SETTINGS_RATE_LIMIT_ENABLED", True))


def _enforce_owner_settings_request_limit(user_id: int):
    if not _owner_settings_rate_limits_enabled():
        return None
    window_seconds = int(current_app.config.get("OWNER_SETTINGS_WINDOW_SECONDS", 300))
    ip_limit = int(current_app.config.get("OWNER_SETTINGS_IP_MAX_REQUESTS", 30))
    user_limit = int(current_app.config.get("OWNER_SETTINGS_USER_MAX_REQUESTS", 20))
    return enforce_rate_limit_buckets(
        _OWNER_SETTINGS_RATE_LIMIT_EXTENSION,
        [
            (f"owner_settings_ip:{get_client_ip()}", ip_limit, window_seconds),
            (f"owner_settings_user:{user_id}", user_limit, window_seconds),
        ],
        message=_OWNER_SETTINGS_RATE_LIMIT_MESSAGE,
    )


def _credential_fail_buckets(user_id: int) -> list[tuple[str, int, int]]:
    window_seconds = int(current_app.config.get("OWNER_SETTINGS_WINDOW_SECONDS", 300))
    max_attempts = int(current_app.config.get("OWNER_SETTINGS_CREDENTIAL_MAX_ATTEMPTS", 5))
    return [(f"owner_settings_cred_fail:{user_id}", max_attempts, window_seconds)]


def _peek_credential_lockout(user_id: int):
    if not _owner_settings_rate_limits_enabled():
        return None
    return check_rate_limit_buckets(
        _OWNER_SETTINGS_RATE_LIMIT_EXTENSION,
        _credential_fail_buckets(user_id),
        message=_OWNER_SETTINGS_RATE_LIMIT_MESSAGE,
    )


def _record_credential_failure(user_id: int) -> None:
    if not _owner_settings_rate_limits_enabled():
        return
    record_rate_limit_buckets(
        _OWNER_SETTINGS_RATE_LIMIT_EXTENSION,
        _credential_fail_buckets(user_id),
    )


def _clear_credential_failures(user_id: int) -> None:
    if not _owner_settings_rate_limits_enabled():
        return
    clear_rate_limit_buckets(
        _OWNER_SETTINGS_RATE_LIMIT_EXTENSION,
        [f"owner_settings_cred_fail:{user_id}"],
    )


def _format_dt(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _get_email_serializer() -> URLSafeTimedSerializer:
    secret_key = current_app.config.get("SECRET_KEY") or current_app.secret_key
    if not secret_key:
        raise RuntimeError("SECRET_KEY must be configured for email verification tokens.")
    return URLSafeTimedSerializer(secret_key, salt=EMAIL_VERIFICATION_SALT)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _reject_privilege_tamper(payload: dict) -> tuple | None:
    for key in _PRIVILEGE_TAMPER_KEYS:
        if key in payload:
            return json_error(
                "forbidden",
                f"Field '{key}' cannot be modified through Owner account settings.",
                403,
            )
    return None


def _serialize_owner_settings(user: User) -> dict:
    pending_expires = user.pending_email_expires_at
    if pending_expires is not None:
        exp_utc = (
            pending_expires.replace(tzinfo=timezone.utc)
            if pending_expires.tzinfo is None
            else pending_expires.astimezone(timezone.utc)
        )
        if exp_utc <= datetime.now(timezone.utc):
            pending_email = None
            pending_expires_str = None
        else:
            pending_email = user.pending_email
            pending_expires_str = exp_utc.isoformat()
    else:
        pending_email = user.pending_email
        pending_expires_str = None

    return {
        "user": user.to_dict(),
        "pending_email": pending_email,
        "pending_email_expires_at": pending_expires_str,
        "email_delivery_configured": is_email_delivery_configured(),
        "smtp": get_safe_smtp_status(),
        "cloudinary": get_safe_cloudinary_status(),
    }


@owner_settings_bp.route("", methods=["GET"])
@owner_required
def get_owner_settings():
    """Return the authenticated Owner's profile settings and email delivery status."""
    user = get_current_user()
    return jsonify({"settings": _serialize_owner_settings(user)}), 200


@owner_settings_bp.route("/profile", methods=["PATCH"])
@owner_required
def update_owner_profile():
    """Update the authenticated Owner's display full name."""
    user = get_current_user()
    limit_err = _enforce_owner_settings_request_limit(user.id)
    if limit_err is not None:
        return limit_err
    payload, err = get_json_body()
    if err is not None:
        return err

    tamper_err = _reject_privilege_tamper(payload)
    if tamper_err is not None:
        return tamper_err

    if "email" in payload or "password" in payload or "new_password" in payload:
        return json_error(
            "validation_error",
            "Use the dedicated email or password endpoints to change login credentials.",
            400,
        )

    full_name, name_err = validate_full_name(payload.get("full_name"))
    if name_err:
        return json_error("validation_error", name_err, 400)

    user.full_name = full_name
    try:
        user.validate()
        db.session.commit()
    except ValueError:
        db.session.rollback()
        current_app.logger.warning("Validation error updating owner profile")
        return json_error("validation_error", "Provided profile details are invalid.", 400)

    return (
        jsonify(
            {
                "message": "Owner profile updated successfully.",
                "settings": _serialize_owner_settings(user),
            }
        ),
        200,
    )


@owner_settings_bp.route("/email", methods=["POST"])
@owner_required
def request_owner_email_change():
    """Initiate a verified login email change for the Owner (requires password + email provider)."""
    user = get_current_user()
    limit_err = _enforce_owner_settings_request_limit(user.id)
    if limit_err is not None:
        return limit_err

    payload, err = get_json_body()
    if err is not None:
        return err

    tamper_err = _reject_privilege_tamper(payload)
    if tamper_err is not None:
        return tamper_err

    new_email, email_err = validate_email(payload.get("new_email"))
    if email_err:
        return json_error("validation_error", email_err, 400)

    current_password = payload.get("current_password")
    if not isinstance(current_password, str) or not current_password:
        return json_error("validation_error", "Current password is required.", 400)

    lock_err = _peek_credential_lockout(user.id)
    if lock_err is not None:
        return lock_err

    if not user.check_password(current_password):
        _record_credential_failure(user.id)
        return json_error("invalid_credentials", "Current password is incorrect.", 401)

    _clear_credential_failures(user.id)

    if new_email == user.email:
        return json_error(
            "validation_error",
            "New email must be different from your current login email.",
            400,
        )

    existing_email = db.session.execute(
        db.select(User.id).where(User.email == new_email, User.id != user.id)
    ).scalar_one_or_none()
    if existing_email is not None:
        return json_error(
            "duplicate_email",
            "An account with this email already exists.",
            409,
        )

    if not is_email_delivery_configured():
        return json_error(
            "email_provider_not_configured",
            "Email delivery provider is not configured. Configure SMTP settings before requesting a login email change. Your current login email remains active.",
            503,
        )

    if _owner_settings_rate_limits_enabled():
        window_seconds = int(current_app.config.get("OWNER_SETTINGS_WINDOW_SECONDS", 300))
        email_send_limit = int(
            current_app.config.get("OWNER_SETTINGS_EMAIL_SEND_MAX_REQUESTS", 5)
        )
        send_err = enforce_rate_limit_buckets(
            _OWNER_SETTINGS_RATE_LIMIT_EXTENSION,
            [(f"owner_settings_email_send:{user.id}", email_send_limit, window_seconds)],
            message=_OWNER_SETTINGS_RATE_LIMIT_MESSAGE,
        )
        if send_err is not None:
            return send_err

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=EMAIL_VERIFICATION_TTL_MINUTES)
    serializer = _get_email_serializer()
    raw_token = serializer.dumps(
        {
            "purpose": EMAIL_VERIFICATION_PURPOSE,
            "user_id": user.id,
            "new_email": new_email,
            "nonce": secrets.token_urlsafe(16),
        }
    )

    user.pending_email = new_email
    user.pending_email_token_hash = _hash_token(raw_token)
    user.pending_email_expires_at = expires_at

    try:
        send_owner_email_verification(
            to_email=new_email,
            owner_name=user.full_name,
            verification_token=raw_token,
            expires_minutes=EMAIL_VERIFICATION_TTL_MINUTES,
        )
        record_admin_audit(
            actor_user_id=user.id,
            action_type="owner_email_change_requested",
            target_type="user",
            target_id=user.id,
            summary=f"Requested login email change from {user.email} to {new_email}.",
        )
        db.session.commit()
    except EmailDeliveryNotConfiguredError as exc:
        db.session.rollback()
        return json_error("email_provider_not_configured", str(exc), 503)
    except EmailDeliveryFailedError as exc:
        db.session.rollback()
        return json_error("email_delivery_failed", str(exc), 502)

    return (
        jsonify(
            {
                "message": (
                    f"Verification instructions have been sent to {new_email}. "
                    "Your active login email will remain unchanged until verified."
                ),
                "settings": _serialize_owner_settings(user),
            }
        ),
        202,
    )


@owner_settings_bp.route("/email/verify", methods=["POST"])
@owner_required
def verify_owner_email_change():
    """Confirm ownership of the pending email using the verification token."""
    user = get_current_user()
    limit_err = _enforce_owner_settings_request_limit(user.id)
    if limit_err is not None:
        return limit_err

    payload, err = get_json_body()
    if err is not None:
        return err

    tamper_err = _reject_privilege_tamper(payload)
    if tamper_err is not None:
        return tamper_err

    raw_token = payload.get("token")
    if not isinstance(raw_token, str) or not raw_token.strip():
        return json_error("validation_error", "Verification token is required.", 400)
    cleaned_token = raw_token.strip()

    lock_err = _peek_credential_lockout(user.id)
    if lock_err is not None:
        return lock_err

    if not user.pending_email or not user.pending_email_token_hash or not user.pending_email_expires_at:
        return json_error(
            "verification_not_pending",
            "There is no pending email change to verify.",
            400,
        )

    expires_at = user.pending_email_expires_at
    exp_utc = (
        expires_at.replace(tzinfo=timezone.utc)
        if expires_at.tzinfo is None
        else expires_at.astimezone(timezone.utc)
    )
    if exp_utc <= datetime.now(timezone.utc):
        _record_credential_failure(user.id)
        return json_error(
            "verification_expired",
            "Email verification token has expired. Please request a new email change.",
            400,
        )

    serializer = _get_email_serializer()
    try:
        claims = serializer.loads(
            cleaned_token,
            max_age=EMAIL_VERIFICATION_TTL_MINUTES * 60,
        )
    except SignatureExpired:
        _record_credential_failure(user.id)
        return json_error(
            "verification_expired",
            "Email verification token has expired. Please request a new email change.",
            400,
        )
    except BadSignature:
        _record_credential_failure(user.id)
        return json_error(
            "invalid_verification_token",
            "Invalid email verification token.",
            400,
        )

    if (
        not isinstance(claims, dict)
        or claims.get("purpose") != EMAIL_VERIFICATION_PURPOSE
        or claims.get("user_id") != user.id
        or claims.get("new_email") != user.pending_email
        or not hmac.compare_digest(_hash_token(cleaned_token), user.pending_email_token_hash)
    ):
        _record_credential_failure(user.id)
        return json_error(
            "invalid_verification_token",
            "Invalid email verification token.",
            400,
        )

    _clear_credential_failures(user.id)

    duplicate = db.session.execute(
        db.select(User.id).where(User.email == user.pending_email, User.id != user.id)
    ).scalar_one_or_none()
    if duplicate is not None:
        return json_error(
            "duplicate_email",
            "An account with this email already exists.",
            409,
        )

    previous_email = user.email
    user.email = user.pending_email
    user.pending_email = None
    user.pending_email_token_hash = None
    user.pending_email_expires_at = None
    user.token_version = (user.token_version or 1) + 1

    record_admin_audit(
        actor_user_id=user.id,
        action_type="owner_email_verified",
        target_type="user",
        target_id=user.id,
        summary=f"Verified Owner login email change from {previous_email} to {user.email}.",
    )

    try:
        user.validate()
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return json_error(
            "duplicate_email",
            "An account with this email already exists.",
            409,
        )

    send_owner_email_change_notice(
        old_email=previous_email,
        new_email=user.email,
        owner_name=user.full_name,
    )

    claims = _build_token_claims(user)
    identity = str(user.id)
    new_access_token = create_access_token(identity=identity, additional_claims=claims)
    new_refresh_token = create_refresh_token(identity=identity, additional_claims=claims)

    return (
        jsonify(
            {
                "message": "Login email verified and updated successfully.",
                "access_token": new_access_token,
                "refresh_token": new_refresh_token,
                "token_type": "Bearer",
                "settings": _serialize_owner_settings(user),
            }
        ),
        200,
    )


@owner_settings_bp.route("/email", methods=["DELETE"])
@owner_required
def cancel_owner_email_change():
    """Cancel a pending unverified email change request."""
    user = get_current_user()
    limit_err = _enforce_owner_settings_request_limit(user.id)
    if limit_err is not None:
        return limit_err
    user.pending_email = None
    user.pending_email_token_hash = None
    user.pending_email_expires_at = None
    db.session.commit()
    return (
        jsonify(
            {
                "message": "Pending email change cancelled.",
                "settings": _serialize_owner_settings(user),
            }
        ),
        200,
    )


@owner_settings_bp.route("/password", methods=["POST"])
@owner_required
def change_owner_password():
    """Change the Owner password and invalidate all existing authenticated sessions."""
    user = get_current_user()
    limit_err = _enforce_owner_settings_request_limit(user.id)
    if limit_err is not None:
        return limit_err

    payload, err = get_json_body()
    if err is not None:
        return err

    tamper_err = _reject_privilege_tamper(payload)
    if tamper_err is not None:
        return tamper_err

    current_password = payload.get("current_password")
    if not isinstance(current_password, str) or not current_password:
        return json_error("validation_error", "Current password is required.", 400)

    lock_err = _peek_credential_lockout(user.id)
    if lock_err is not None:
        return lock_err

    if not user.check_password(current_password) and not is_supabase_auth_enabled():
        _record_credential_failure(user.id)
        return json_error("invalid_credentials", "Current password is incorrect.", 401)

    new_password = payload.get("new_password")
    password_err = validate_password(new_password)
    if password_err:
        return json_error("validation_error", password_err, 400)

    confirm_password = payload.get("confirm_password")
    if not isinstance(confirm_password, str) or confirm_password != new_password:
        return json_error(
            "validation_error",
            "New password and confirmation do not match.",
            400,
        )

    if new_password == current_password:
        return json_error(
            "validation_error",
            "New password must be different from your current password.",
            400,
        )

    if is_supabase_auth_enabled():
        try:
            supa_user, supa_token = supabase_password_sign_in_session(
                user.email,
                current_password,
            )
        except SupabaseAuthInvalidCredentialsError:
            _record_credential_failure(user.id)
            return json_error("invalid_credentials", "Current password is incorrect.", 401)
        except SupabaseAuthUnavailableError:
            return json_error(
                "auth_provider_unavailable",
                "Authentication service is temporarily unavailable. Please try again shortly.",
                503,
            )
        _clear_credential_failures(user.id)
        supa_id = str(supa_user.get("id") or "").strip()
        if supa_id and user.supabase_user_id and user.supabase_user_id != supa_id:
            return json_error("invalid_credentials", "Account identity verification failed.", 401)
        if supa_id and not user.supabase_user_id:
            user.supabase_user_id = supa_id
        try:
            supabase_update_user_password(supa_token, new_password)
        except SupabaseAuthInvalidCredentialsError as exc:
            return json_error("validation_error", str(exc), 400)
        except SupabaseAuthUnavailableError:
            return json_error(
                "auth_provider_unavailable",
                "Authentication service is temporarily unavailable. Please try again shortly.",
                503,
            )
    else:
        _clear_credential_failures(user.id)

    user.set_password(new_password)
    user.must_change_password = False
    user.password_changed_at = utcnow()
    user.token_version = (user.token_version or 1) + 1
    record_admin_audit(
        actor_user_id=user.id,
        action_type="owner_password_changed",
        target_type="user",
        target_id=user.id,
        summary="Updated Owner account password and revoked existing sessions.",
    )
    db.session.commit()

    # Also record the current access (and optional refresh) token in TokenBlocklist
    jwt_data = {}
    try:
        jwt_data = get_jwt() or {}
    except RuntimeError:
        jwt_data = {}
    jti = jwt_data.get("jti")
    exp_ts = jwt_data.get("exp")
    if jti and exp_ts:
        _blocklist_token(
            jti,
            jwt_data.get("type", "access"),
            user.id,
            datetime.fromtimestamp(exp_ts, tz=timezone.utc),
        )

    raw_refresh = payload.get("refresh_token")
    if isinstance(raw_refresh, str) and raw_refresh.strip():
        try:
            decoded = decode_token(raw_refresh.strip())
            if (
                decoded.get("type") == "refresh"
                and decoded.get("sub") == str(user.id)
                and decoded.get("jti")
                and decoded.get("exp")
            ):
                _blocklist_token(
                    decoded["jti"],
                    "refresh",
                    user.id,
                    datetime.fromtimestamp(decoded["exp"], tz=timezone.utc),
                )
        except Exception:
            pass

    return (
        jsonify(
            {
                "message": "Password updated successfully. Please sign in again with your new password.",
                "requires_relogin": True,
            }
        ),
        200,
    )


@owner_settings_bp.route("/smtp", methods=["PUT"])
@owner_required
def update_owner_smtp_settings():
    """Validate and save Owner SMTP configuration server-side without exposing secrets."""
    user = get_current_user()
    limit_err = _enforce_owner_settings_request_limit(user.id)
    if limit_err is not None:
        return limit_err

    payload, err = get_json_body()
    if err is not None:
        return err

    tamper_err = _reject_privilege_tamper(payload)
    if tamper_err is not None:
        return tamper_err

    try:
        smtp_status = validate_and_save_smtp_settings(payload, actor_user_id=user.id)
    except SmtpConfigurationValidationError as exc:
        return json_error("validation_error", str(exc), 400)
    except OSError:
        current_app.logger.exception("Failed to save Owner SMTP settings")
        return json_error(
            "storage_error",
            "Unable to save SMTP configuration on server.",
            503,
        )

    record_admin_audit(
        actor_user_id=user.id,
        action_type="smtp_settings_updated",
        target_type="smtp_settings",
        target_id="primary",
        summary=f"Saved SMTP configuration for host {smtp_status.get('host') or 'custom'} ({smtp_status.get('from_email')}).",
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": "SMTP configuration saved securely.",
                "smtp": smtp_status,
                "settings": _serialize_owner_settings(user),
            }
        ),
        200,
    )


@owner_settings_bp.route("/smtp/test", methods=["POST"])
@owner_required
def test_owner_smtp_settings():
    """Send a live test email to an explicit recipient using current saved SMTP settings."""
    user = get_current_user()
    limit_err = _enforce_owner_settings_request_limit(user.id)
    if limit_err is not None:
        return limit_err

    payload, err = get_json_body()
    if err is not None:
        return err

    tamper_err = _reject_privilege_tamper(payload)
    if tamper_err is not None:
        return tamper_err

    recipient_email = payload.get("recipient_email")
    try:
        result = send_smtp_test_email(to_email=recipient_email, actor_name=user.full_name)
    except SmtpConfigurationValidationError as exc:
        return json_error("validation_error", str(exc), 400)
    except EmailDeliveryNotConfiguredError as exc:
        return json_error("email_delivery_not_configured", str(exc), 503)
    except EmailDeliveryFailedError as exc:
        record_admin_audit(
            actor_user_id=user.id,
            action_type="smtp_test_failed",
            target_type="smtp_settings",
            target_id="primary",
            reason=str(exc),
            summary=f"SMTP test email to {recipient_email} failed.",
        )
        db.session.commit()
        return json_error("email_delivery_failed", str(exc), 502)

    record_admin_audit(
        actor_user_id=user.id,
        action_type="smtp_test_passed",
        target_type="smtp_settings",
        target_id="primary",
        summary=f"SMTP test email delivered to {result['recipient_email']}.",
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": f"Test email sent successfully to {result['recipient_email']}.",
                "result": result,
                "smtp": get_safe_smtp_status(),
            }
        ),
        200,
    )


@owner_settings_bp.route("/cloudinary", methods=["PUT"])
@owner_required
def update_owner_cloudinary_settings():
    """Validate and save Owner Cloudinary config with Supabase Vault secret storage (Owner-only)."""
    user = get_current_user()
    limit_err = _enforce_owner_settings_request_limit(user.id)
    if limit_err is not None:
        return limit_err

    payload, err = get_json_body()
    if err is not None:
        return err

    tamper_err = _reject_privilege_tamper(payload)
    if tamper_err is not None:
        return tamper_err

    requested_cloud = str(payload.get("cloud_name") or "").strip() or "custom"
    try:
        cloudinary_status = validate_and_save_cloudinary_settings(
            payload,
            actor_user_id=user.id,
        )
    except CloudinaryConfigurationValidationError as exc:
        return json_error("validation_error", str(exc), 400)
    except CloudinaryConnectionError as exc:
        record_admin_audit(
            actor_user_id=user.id,
            action_type="cloudinary_settings_update_failed",
            target_type="cloudinary_settings",
            target_id="primary",
            reason=str(exc),
            summary=f"Cloudinary verification failed before activating cloud '{requested_cloud}'. Previous working configuration preserved.",
        )
        db.session.commit()
        return json_error("cloudinary_connection_failed", str(exc), 502)
    except CloudinaryVaultError as exc:
        record_admin_audit(
            actor_user_id=user.id,
            action_type="cloudinary_settings_update_failed",
            target_type="cloudinary_settings",
            target_id="primary",
            reason=str(exc),
            summary="Failed storing Cloudinary API secret in Supabase Vault. Previous configuration preserved.",
        )
        db.session.commit()
        return json_error("cloudinary_vault_unavailable", str(exc), 503)

    record_admin_audit(
        actor_user_id=user.id,
        action_type="cloudinary_settings_updated",
        target_type="cloudinary_settings",
        target_id="primary",
        summary=f"Verified and saved Cloudinary configuration for cloud '{cloudinary_status.get('cloud_name')}' in Supabase Vault.",
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": "Cloudinary configuration verified and saved securely in Supabase Vault.",
                "cloudinary": cloudinary_status,
                "settings": _serialize_owner_settings(user),
            }
        ),
        200,
    )


@owner_settings_bp.route("/cloudinary/test", methods=["POST"])
@owner_required
def test_owner_cloudinary_settings():
    """Verify draft or saved Cloudinary credentials live without modifying active credentials."""
    user = get_current_user()
    limit_err = _enforce_owner_settings_request_limit(user.id)
    if limit_err is not None:
        return limit_err

    raw_payload = request.get_json(silent=True)
    if raw_payload is None:
        payload = {}
    elif isinstance(raw_payload, dict):
        payload = raw_payload
    else:
        return json_error("validation_error", "Request body must be a JSON object.", 400)

    tamper_err = _reject_privilege_tamper(payload)
    if tamper_err is not None:
        return tamper_err

    try:
        result = test_cloudinary_settings(payload, actor_user_id=user.id)
    except CloudinaryConfigurationValidationError as exc:
        return json_error("validation_error", str(exc), 400)
    except CloudinaryVaultError as exc:
        return json_error("cloudinary_vault_unavailable", str(exc), 503)
    except CloudinaryConnectionError as exc:
        record_admin_audit(
            actor_user_id=user.id,
            action_type="cloudinary_test_failed",
            target_type="cloudinary_settings",
            target_id="primary",
            reason=str(exc),
            summary="Cloudinary connection test failed.",
        )
        db.session.commit()
        return json_error("cloudinary_connection_failed", str(exc), 502)

    record_admin_audit(
        actor_user_id=user.id,
        action_type="cloudinary_test_passed",
        target_type="cloudinary_settings",
        target_id="primary",
        summary=f"Cloudinary connection verified for cloud '{result['cloud_name']}'.",
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": f"Cloudinary connection verified for cloud '{result['cloud_name']}'.",
                "result": result,
                "cloudinary": get_safe_cloudinary_status(),
            }
        ),
        200,
    )
