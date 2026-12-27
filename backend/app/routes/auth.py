from datetime import datetime, timedelta, timezone
import hashlib
from urllib.parse import quote
import secrets
import string

from flask import Blueprint, current_app, g, jsonify, request
from flask_jwt_extended import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_jwt,
    get_jwt_identity,
    jwt_required,
    verify_jwt_in_request,
)
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.auth.decorators import authenticated_required, get_current_user, owner_required
from app.auth.validators import (
    validate_email,
    validate_full_name,
    validate_password,
    validate_phone,
)
from app.extensions import db
from app.models import AdminAuditLog, Branch, OwnerInvitation, TokenBlocklist, User
from app.models.base import ensure_utc, format_utc_iso, utcnow
from app.routes.helpers import (
    build_user_phone_search_clauses,
    check_rate_limit_buckets,
    clear_rate_limit_buckets,
    enforce_rate_limit_buckets,
    escape_like_pattern,
    get_client_ip,
    parse_bool,
    parse_int,
    parse_optional_bool_query,
    parse_pagination_params,
    paginate_select,
    record_rate_limit_buckets,
)
from app.services.audit_service import record_admin_audit, serialize_admin_audit
from app.services.booking_service import find_users_matching_canonical_phone
from app.services.email_service import (
    EmailDeliveryFailedError,
    EmailDeliveryNotConfiguredError,
    is_email_delivery_configured,
    send_owner_invitation_email,
)
from app.services.supabase_auth_service import (
    SupabaseAuthAccountDisabledError,
    SupabaseAuthEmailNotConfirmedError,
    SupabaseAuthInvalidCredentialsError,
    SupabaseAuthNotConfiguredError,
    SupabaseAuthUnavailableError,
    is_supabase_admin_configured,
    is_supabase_auth_configured,
    is_supabase_auth_enabled,
    is_supabase_auth_requested,
    supabase_admin_create_user,
    supabase_admin_revoke_user_sessions,
    supabase_admin_update_user_password,
    supabase_admin_update_user_status,
    supabase_password_sign_in,
    supabase_password_sign_in_session,
    supabase_send_password_recovery,
    supabase_update_user_password,
    supabase_verify_access_token,
)

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")
STAFF_PORTAL_ROLES = ("owner", "branch_manager")
_AUTH_RATE_LIMIT_EXTENSION = "auth_rate_limiter"
_AUTH_RATE_LIMIT_MESSAGE = "Too many authentication attempts. Please wait a moment and try again."


def _auth_rate_limits_enabled() -> bool:
    return bool(current_app.config.get("AUTH_RATE_LIMIT_ENABLED", True))


def _json_error(error_code: str, message: str, status_code: int):
    return jsonify({"error": error_code, "message": message}), status_code


def _get_json_body() -> tuple[dict | None, tuple | None]:
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return None, _json_error(
            "invalid_request",
            "Request body must be a valid JSON object.",
            400,
        )
    return payload, None


def _build_token_claims(user: User) -> dict:
    claims = {
        "role": user.role,
        "branch_id": user.branch_id,
        "tv": getattr(user, "token_version", 1) or 1,
    }
    if getattr(user, "supabase_user_id", None):
        claims["supa_sub"] = user.supabase_user_id
    return claims


def _sync_supabase_user_id_for_login(user: User, supabase_id: str | None) -> bool:
    """Bind or validate a user's immutable Supabase Auth UUID without overwriting other users."""
    cleaned_id = str(supabase_id or "").strip()
    if not cleaned_id:
        return True
    if user.supabase_user_id:
        return user.supabase_user_id == cleaned_id
    owner_of_id = db.session.execute(
        db.select(User.id).where(User.supabase_user_id == cleaned_id, User.id != user.id)
    ).scalar_one_or_none()
    if owner_of_id is not None:
        return False
    user.supabase_user_id = cleaned_id
    return True


def _blocklist_token(jti: str, token_type: str, user_id: int, expires_at: datetime) -> bool:
    """Persist a token JTI to token_blocklist; returns False if already blocklisted."""
    existing = db.session.execute(
        db.select(TokenBlocklist.id).where(TokenBlocklist.jti == jti)
    ).scalar_one_or_none()
    if existing is not None:
        return False

    entry = TokenBlocklist(
        jti=jti,
        token_type=token_type,
        user_id=user_id,
        expires_at=expires_at,
    )
    db.session.add(entry)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return False
    return True


@auth_bp.route("/register", methods=["POST"])
def register_customer():
    """Public customer registration endpoint. Always assigns role='customer'."""
    if not current_app.config.get("AUTH_PUBLIC_REGISTRATION_ENABLED", True):
        return _json_error(
            "registration_disabled",
            "Public customer registration is disabled.",
            403,
        )

    if _auth_rate_limits_enabled():
        reg_window = int(current_app.config.get("AUTH_REGISTER_WINDOW_SECONDS", 300))
        reg_ip_max = int(current_app.config.get("AUTH_REGISTER_IP_MAX_REQUESTS", 10))
        ip_err = enforce_rate_limit_buckets(
            _AUTH_RATE_LIMIT_EXTENSION,
            [(f"auth_reg_ip:{get_client_ip()}", reg_ip_max, reg_window)],
            message=_AUTH_RATE_LIMIT_MESSAGE,
        )
        if ip_err is not None:
            return ip_err

    payload, err = _get_json_body()
    if err is not None:
        return err

    if "role" in payload and payload.get("role") != "customer":
        return _json_error(
            "forbidden_role",
            "Public registration only supports customer accounts.",
            403,
        )
    if payload.get("branch_id") is not None:
        return _json_error(
            "forbidden_branch",
            "Customer accounts cannot be assigned to a branch.",
            403,
        )

    full_name, name_err = validate_full_name(payload.get("full_name"))
    if name_err:
        return _json_error("validation_error", name_err, 400)

    email, email_err = validate_email(payload.get("email"))
    if email_err:
        return _json_error("validation_error", email_err, 400)

    phone, phone_err = validate_phone(
        payload.get("phone"),
        phone_country=payload.get("phone_country"),
        required=True,
    )
    if phone_err:
        return _json_error("validation_error", phone_err, 400)

    password = payload.get("password")
    password_err = validate_password(password)
    if password_err:
        return _json_error("validation_error", password_err, 400)

    if _auth_rate_limits_enabled():
        reg_window = int(current_app.config.get("AUTH_REGISTER_WINDOW_SECONDS", 300))
        reg_contact_max = int(current_app.config.get("AUTH_REGISTER_CONTACT_MAX_REQUESTS", 5))
        contact_err = enforce_rate_limit_buckets(
            _AUTH_RATE_LIMIT_EXTENSION,
            [
                (f"auth_reg_email:{email}", reg_contact_max, reg_window),
                (f"auth_reg_phone:{phone}", reg_contact_max, reg_window),
            ],
            message=_AUTH_RATE_LIMIT_MESSAGE,
        )
        if contact_err is not None:
            return contact_err

    existing_email = db.session.execute(
        db.select(User.id).where(User.email == email)
    ).scalar_one_or_none()
    if existing_email is not None:
        return _json_error(
            "duplicate_email",
            "An account with this email already exists.",
            409,
        )

    if find_users_matching_canonical_phone(phone):
        return _json_error(
            "duplicate_phone",
            "An account with this phone number already exists.",
            409,
        )

    user = User(
        full_name=full_name,
        email=email,
        phone=phone,
        phone_e164=phone,
        role="customer",
        branch_id=None,
        is_active=True,
    )
    user.set_password(password)

    try:
        db.session.add(user)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _json_error(
            "conflict",
            "An account with the provided email or phone already exists.",
            409,
        )

    return (
        jsonify(
            {
                "message": "Customer registered successfully.",
                "user": user.to_dict(),
            }
        ),
        201,
    )


@auth_bp.route("/login", methods=["POST"])
def login():
    """Authenticate an active user and return JWT access and refresh tokens."""
    rate_limits_enabled = _auth_rate_limits_enabled()
    login_window = int(current_app.config.get("AUTH_LOGIN_WINDOW_SECONDS", 300))
    login_ip_max = int(current_app.config.get("AUTH_LOGIN_IP_MAX_REQUESTS", 20))
    login_account_max = int(current_app.config.get("AUTH_LOGIN_ACCOUNT_MAX_ATTEMPTS", 5))

    if rate_limits_enabled:
        ip_err = enforce_rate_limit_buckets(
            _AUTH_RATE_LIMIT_EXTENSION,
            [(f"auth_login_ip:{get_client_ip()}", login_ip_max, login_window)],
            message=_AUTH_RATE_LIMIT_MESSAGE,
        )
        if ip_err is not None:
            return ip_err

    payload, err = _get_json_body()
    if err is not None:
        return err

    expected_role = None
    if "expected_role" in payload and payload.get("expected_role") is not None:
        raw_expected_role = payload.get("expected_role")
        if not isinstance(raw_expected_role, str):
            return _json_error(
                "validation_error",
                "expected_role must be 'owner' or 'branch_manager'.",
                400,
            )
        expected_role = raw_expected_role.strip()
        if expected_role not in STAFF_PORTAL_ROLES:
            return _json_error(
                "validation_error",
                "expected_role must be 'owner' or 'branch_manager'.",
                400,
            )

    email, email_err = validate_email(payload.get("email"))
    if email_err:
        return _json_error("validation_error", email_err, 400)

    password = payload.get("password")
    if not isinstance(password, str) or not password:
        return _json_error("validation_error", "Password is required.", 400)

    acct_bucket_key = f"auth_login_acct:{email}"
    acct_buckets = [(acct_bucket_key, login_account_max, login_window)]
    if rate_limits_enabled:
        acct_err = check_rate_limit_buckets(
            _AUTH_RATE_LIMIT_EXTENSION,
            acct_buckets,
            message=_AUTH_RATE_LIMIT_MESSAGE,
        )
        if acct_err is not None:
            return acct_err

    user = db.session.execute(
        db.select(User)
        .options(selectinload(User.branch))
        .where(User.email == email)
    ).scalar_one_or_none()

    if is_supabase_auth_requested() and not is_supabase_auth_configured():
        return _json_error(
            "auth_provider_unavailable",
            "Authentication service is temporarily unavailable. Please try again shortly.",
            503,
        )

    if is_supabase_auth_enabled():
        try:
            supabase_user = supabase_password_sign_in(email, password)
        except SupabaseAuthInvalidCredentialsError:
            if rate_limits_enabled:
                record_rate_limit_buckets(_AUTH_RATE_LIMIT_EXTENSION, acct_buckets)
            return _json_error(
                "invalid_credentials",
                "Invalid email or password.",
                401,
            )
        except SupabaseAuthEmailNotConfirmedError as exc:
            if rate_limits_enabled:
                record_rate_limit_buckets(_AUTH_RATE_LIMIT_EXTENSION, acct_buckets)
            return _json_error(
                "account_not_confirmed",
                str(exc),
                403,
            )
        except SupabaseAuthAccountDisabledError as exc:
            if rate_limits_enabled:
                record_rate_limit_buckets(_AUTH_RATE_LIMIT_EXTENSION, acct_buckets)
            return _json_error(
                "account_inactive",
                str(exc),
                403,
            )
        except (SupabaseAuthUnavailableError, SupabaseAuthNotConfiguredError):
            return _json_error(
                "auth_provider_unavailable",
                "Authentication service is temporarily unavailable. Please try again shortly.",
                503,
            )
        verified_email = str(supabase_user.get("email") or "").strip().lower()
        supa_id = str(supabase_user.get("id") or "").strip()
        if supa_id:
            supa_matched_user = db.session.execute(
                db.select(User)
                .options(selectinload(User.branch))
                .where(User.supabase_user_id == supa_id)
            ).scalar_one_or_none()
            if supa_matched_user is not None:
                user = supa_matched_user

        if user is None:
            if rate_limits_enabled:
                record_rate_limit_buckets(_AUTH_RATE_LIMIT_EXTENSION, acct_buckets)
            return _json_error(
                "staff_profile_missing",
                "No staff profile was found for this account. Please contact an administrator.",
                403,
            )

        if (verified_email and verified_email != email.lower()) or not _sync_supabase_user_id_for_login(
            user, supa_id
        ):
            if rate_limits_enabled:
                record_rate_limit_buckets(_AUTH_RATE_LIMIT_EXTENSION, acct_buckets)
            return _json_error(
                "staff_profile_mismatch",
                "Account identity verification failed. Please contact an administrator.",
                403,
            )
    else:
        if user is None or not user.password_hash or not user.check_password(password):
            if rate_limits_enabled:
                record_rate_limit_buckets(_AUTH_RATE_LIMIT_EXTENSION, acct_buckets)
            return _json_error(
                "invalid_credentials",
                "Invalid email or password.",
                401,
            )

    if not user.is_active:
        if rate_limits_enabled:
            record_rate_limit_buckets(_AUTH_RATE_LIMIT_EXTENSION, acct_buckets)
        return _json_error(
            "account_inactive",
            "User account is disabled. Please contact an administrator.",
            403,
        )

    if expected_role is not None and user.role != expected_role:
        if rate_limits_enabled:
            record_rate_limit_buckets(_AUTH_RATE_LIMIT_EXTENSION, acct_buckets)
        return _json_error(
            "forbidden_role",
            "Account role is not authorized to sign in through this portal.",
            403,
        )

    if user.role == "branch_manager" and (user.branch_id is None or user.branch is None):
        if rate_limits_enabled:
            record_rate_limit_buckets(_AUTH_RATE_LIMIT_EXTENSION, acct_buckets)
        return _json_error(
            "forbidden",
            "Branch manager account is not assigned to a valid branch.",
            403,
        )

    if rate_limits_enabled:
        clear_rate_limit_buckets(_AUTH_RATE_LIMIT_EXTENSION, [acct_bucket_key])

    user.last_login_at = utcnow()
    db.session.commit()

    claims = _build_token_claims(user)
    identity = str(user.id)
    access_token = create_access_token(identity=identity, additional_claims=claims)
    refresh_token = create_refresh_token(identity=identity, additional_claims=claims)

    user_data = user.to_dict()
    if user.branch is not None:
        user_data["branch"] = {
            "id": user.branch.id,
            "code": user.branch.code,
            "name": user.branch.name,
            "city": user.branch.city,
        }

    return (
        jsonify(
            {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "Bearer",
                "user": user_data,
            }
        ),
        200,
    )


@auth_bp.route("/config", methods=["GET"])
def get_auth_config():
    """Return safe public auth configuration flags for the staff login UI."""
    return (
        jsonify(
            {
                "supabase_auth_enabled": is_supabase_auth_enabled(),
                "mfa_supported": True,
            }
        ),
        200,
    )


@auth_bp.route("/forgot-password", methods=["POST"])
def forgot_password():
    """Trigger Supabase Auth password recovery email without enumerating accounts."""
    if _auth_rate_limits_enabled():
        ip_err = enforce_rate_limit_buckets(
            _AUTH_RATE_LIMIT_EXTENSION,
            [(f"auth:forgot_pw:ip:{get_client_ip()}", 10, 300)],
            message=_AUTH_RATE_LIMIT_MESSAGE,
        )
        if ip_err is not None:
            return ip_err

    payload, err = _get_json_body()
    if err is not None:
        return err

    email, email_err = validate_email(payload.get("email"))
    if email_err:
        return _json_error("validation_error", email_err, 400)

    if _auth_rate_limits_enabled():
        acct_err = enforce_rate_limit_buckets(
            _AUTH_RATE_LIMIT_EXTENSION,
            [(f"auth:forgot_pw:acct:{email}", 3, 300)],
            message=_AUTH_RATE_LIMIT_MESSAGE,
        )
        if acct_err is not None:
            return acct_err

    if not is_supabase_auth_enabled():
        return _json_error(
            "password_recovery_unavailable",
            "Password recovery via Supabase Auth is not enabled on this server. Contact the Owner or run the CLI recovery command.",
            503,
        )

    frontend_base = str(current_app.config.get("FRONTEND_URL") or "").strip().rstrip("/")
    if not frontend_base:
        cors_origins = current_app.config.get("CORS_ALLOWED_ORIGINS") or []
        if isinstance(cors_origins, list) and cors_origins:
            frontend_base = str(cors_origins[0]).rstrip("/")
    redirect_to = f"{frontend_base}/reset-password" if frontend_base else None

    staff_user = db.session.execute(
        db.select(User).where(
            User.email == email,
            User.is_active.is_(True),
            User.role.in_(("owner", "branch_manager")),
        )
    ).scalar_one_or_none()

    if staff_user is not None:
        try:
            supabase_send_password_recovery(email, redirect_to=redirect_to)
        except SupabaseAuthUnavailableError:
            return _json_error(
                "auth_provider_unavailable",
                "Unable to send password recovery email right now. Please try again shortly.",
                503,
            )

    return (
        jsonify(
            {
                "message": "If an authorized staff account matches that email, a password reset link has been sent."
            }
        ),
        200,
    )


@auth_bp.route("/reset-password", methods=["POST"])
def reset_password_with_supabase():
    """Complete a Supabase Auth password recovery flow and revoke existing local sessions."""
    if _auth_rate_limits_enabled():
        ip_err = enforce_rate_limit_buckets(
            _AUTH_RATE_LIMIT_EXTENSION,
            [(f"auth:reset_pw:ip:{get_client_ip()}", 10, 300)],
            message=_AUTH_RATE_LIMIT_MESSAGE,
        )
        if ip_err is not None:
            return ip_err

    if not is_supabase_auth_enabled():
        return _json_error(
            "password_recovery_unavailable",
            "Password recovery via Supabase Auth is not enabled on this server.",
            503,
        )

    payload, err = _get_json_body()
    if err is not None:
        return err

    access_token = str(payload.get("access_token") or "").strip()
    new_password = payload.get("new_password")
    confirm_password = payload.get("confirm_password")
    if not access_token:
        return _json_error("validation_error", "Recovery access token is required.", 400)

    pw_err = validate_password(new_password)
    if pw_err:
        return _json_error("validation_error", pw_err, 400)
    if not isinstance(confirm_password, str) or confirm_password != new_password:
        return _json_error("validation_error", "Password and confirmation do not match.", 400)

    try:
        verified_user = supabase_verify_access_token(access_token)
    except SupabaseAuthInvalidCredentialsError as exc:
        return _json_error("invalid_recovery_token", str(exc), 401)
    except SupabaseAuthUnavailableError:
        return _json_error(
            "auth_provider_unavailable",
            "Authentication service is temporarily unavailable. Please try again shortly.",
            503,
        )

    verified_email = str(verified_user.get("email") or "").strip().lower()
    user = db.session.execute(
        db.select(User)
        .where(
            User.email == verified_email,
            User.is_active.is_(True),
            User.role.in_(("owner", "branch_manager")),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if user is None:
        return _json_error(
            "invalid_recovery_token",
            "Recovery link is invalid or has expired. Please request a new reset email.",
            401,
        )

    try:
        supabase_update_user_password(access_token, new_password)
    except SupabaseAuthInvalidCredentialsError as exc:
        return _json_error("invalid_recovery_token", str(exc), 401)
    except SupabaseAuthUnavailableError:
        return _json_error(
            "auth_provider_unavailable",
            "Authentication service is temporarily unavailable. Please try again shortly.",
            503,
        )

    user.token_version = (user.token_version or 1) + 1
    user.password_changed_at = utcnow()
    user.must_change_password = False
    record_admin_audit(
        actor_user_id=user.id,
        action_type="staff_password_reset_supabase",
        target_type="user",
        target_id=user.id,
        branch_id=user.branch_id,
        summary=f"Staff password reset completed via Supabase Auth for {user.email}",
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": "Your password has been updated. Please sign in with your new password."
            }
        ),
        200,
    )


@auth_bp.route("/refresh", methods=["POST"])
def refresh():
    """Rotate a valid refresh token and issue new access and refresh tokens."""
    rate_limits_enabled = _auth_rate_limits_enabled()
    refresh_window = int(current_app.config.get("AUTH_REFRESH_WINDOW_SECONDS", 300))
    refresh_ip_max = int(current_app.config.get("AUTH_REFRESH_IP_MAX_REQUESTS", 30))
    refresh_user_max = int(current_app.config.get("AUTH_REFRESH_USER_MAX_REQUESTS", 20))

    if rate_limits_enabled:
        ip_err = enforce_rate_limit_buckets(
            _AUTH_RATE_LIMIT_EXTENSION,
            [(f"auth_refresh_ip:{get_client_ip()}", refresh_ip_max, refresh_window)],
            message=_AUTH_RATE_LIMIT_MESSAGE,
        )
        if ip_err is not None:
            return ip_err

    verify_jwt_in_request(refresh=True)

    jwt_data = get_jwt()
    jti = jwt_data.get("jti")
    exp_ts = jwt_data.get("exp")

    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return _json_error("invalid_token", "Invalid authentication identity.", 401)

    if rate_limits_enabled:
        user_err = enforce_rate_limit_buckets(
            _AUTH_RATE_LIMIT_EXTENSION,
            [(f"auth_refresh_user:{user_id}", refresh_user_max, refresh_window)],
            message=_AUTH_RATE_LIMIT_MESSAGE,
        )
        if user_err is not None:
            return user_err

    user = db.session.get(User, user_id)
    if user is None:
        return _json_error("unauthorized", "Authenticated user account was not found.", 401)

    if not user.is_active:
        return _json_error("account_inactive", "User account is inactive.", 403)

    token_version = getattr(user, "token_version", 1) or 1
    claim_version = jwt_data.get("tv")
    if (token_version > 1 and claim_version != token_version) or (
        claim_version is not None and claim_version != token_version
    ):
        return _json_error(
            "token_revoked",
            "Authentication session has been invalidated. Please sign in again.",
            401,
        )

    if user.role == "branch_manager" and user.branch_id is None:
        return _json_error("forbidden", "Branch manager account is not assigned to a branch.", 403)

    expires_at = datetime.fromtimestamp(exp_ts, tz=timezone.utc)
    rotated = _blocklist_token(jti, "refresh", user.id, expires_at)
    if not rotated:
        return _json_error(
            "token_revoked",
            "Authentication token has been revoked.",
            401,
        )

    claims = _build_token_claims(user)
    identity = str(user.id)
    new_access_token = create_access_token(identity=identity, additional_claims=claims)
    new_refresh_token = create_refresh_token(identity=identity, additional_claims=claims)

    return (
        jsonify(
            {
                "access_token": new_access_token,
                "refresh_token": new_refresh_token,
                "token_type": "Bearer",
                "user": user.to_dict(),
            }
        ),
        200,
    )


@auth_bp.route("/logout", methods=["POST"])
@jwt_required(verify_type=False)
def logout():
    """Revoke the presented JWT token (and optional refresh_token in body)."""
    jwt_data = get_jwt()
    jti = jwt_data.get("jti")
    token_type = jwt_data.get("type", "access")
    exp_ts = jwt_data.get("exp")

    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return _json_error("invalid_token", "Invalid authentication identity.", 401)

    user = db.session.get(User, user_id)
    if user is None:
        return _json_error("unauthorized", "Authenticated user account was not found.", 401)

    expires_at = datetime.fromtimestamp(exp_ts, tz=timezone.utc)
    _blocklist_token(jti, token_type, user.id, expires_at)

    payload = request.get_json(silent=True)
    if isinstance(payload, dict) and payload.get("refresh_token"):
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
                    refresh_exp = datetime.fromtimestamp(decoded["exp"], tz=timezone.utc)
                    _blocklist_token(decoded["jti"], "refresh", user.id, refresh_exp)
            except Exception:
                return _json_error(
                    "invalid_token",
                    "Provided refresh token could not be verified.",
                    400,
                )

    return jsonify({"message": "Successfully logged out."}), 200


@auth_bp.route("/me", methods=["GET"])
@authenticated_required
def get_me():
    """Return the authenticated user's profile from the database."""
    user = get_current_user()
    user_data = user.to_dict()
    if user.branch is not None:
        user_data["branch"] = {
            "id": user.branch.id,
            "code": user.branch.code,
            "name": user.branch.name,
            "city": user.branch.city,
        }
    return jsonify({"user": user_data}), 200


def _serialize_branch_manager(user: User) -> dict:
    """Serialize a branch manager with safe branch summary and zero credentials."""
    user_data = user.to_dict()
    if user.branch is not None:
        user_data["branch"] = {
            "id": user.branch.id,
            "code": user.branch.code,
            "name": user.branch.name,
            "city": user.branch.city,
            "is_active": bool(user.branch.is_active),
        }
    else:
        user_data["branch"] = None
    return user_data


def _resolve_active_branch(raw_branch_id) -> tuple[Branch | None, tuple | None]:
    """Validate branch_id and verify it refers to an existing active branch."""
    branch_id, err = parse_int(raw_branch_id, "branch_id", required=True, minimum=1)
    if err is not None:
        return None, err

    branch = db.session.get(Branch, branch_id)
    if branch is None:
        return None, _json_error(
            "branch_not_found",
            "Target active branch was not found.",
            404,
        )
    if not branch.is_active:
        return None, _json_error(
            "branch_inactive",
            "Target branch is inactive.",
            400,
        )
    return branch, None


def _check_unique_contact(
    *,
    email: str | None = None,
    phone: str | None = None,
    exclude_user_id: int | None = None,
) -> tuple | None:
    """Ensure email and optional phone do not collide with another user account."""
    if email is not None:
        stmt = db.select(User.id).where(User.email == email)
        if exclude_user_id is not None:
            stmt = stmt.where(User.id != exclude_user_id)
        if db.session.execute(stmt).scalar_one_or_none() is not None:
            return _json_error(
                "duplicate_email",
                "An account with this email already exists.",
                409,
            )

    if phone is not None:
        if find_users_matching_canonical_phone(phone, exclude_user_id=exclude_user_id):
            return _json_error(
                "duplicate_phone",
                "An account with this phone number already exists.",
                409,
            )

    return None


def _load_target_branch_manager(manager_id: int) -> tuple[User | None, tuple | None]:
    """Load a branch_manager target safely while protecting owner/self accounts."""
    current_user = get_current_user()
    if current_user is not None and current_user.id == manager_id:
        return None, _json_error(
            "forbidden",
            "You cannot modify or deactivate your own administrative account.",
            403,
        )

    manager = db.session.execute(
        db.select(User)
        .options(selectinload(User.branch))
        .where(User.id == manager_id)
    ).scalar_one_or_none()

    if manager is None:
        return None, _json_error(
            "branch_manager_not_found",
            "Branch manager was not found.",
            404,
        )
    if manager.role == "owner":
        return None, _json_error(
            "forbidden",
            "Owner accounts cannot be managed through branch manager endpoints.",
            403,
        )
    if manager.role != "branch_manager":
        return None, _json_error(
            "branch_manager_not_found",
            "Branch manager was not found.",
            404,
        )
    return manager, None


@auth_bp.route("/change-password", methods=["POST"])
@authenticated_required
def change_own_password():
    """Allow an authenticated Owner or Branch Manager to voluntarily change their password."""
    user = get_current_user()
    payload, err = _get_json_body()
    if err is not None:
        return err

    current_password = payload.get("current_password")
    if not isinstance(current_password, str) or not current_password:
        return _json_error("validation_error", "current_password is required.", 400)

    new_password = payload.get("new_password")
    password_err = validate_password(new_password)
    if password_err:
        return _json_error("validation_error", password_err, 400)

    if "confirm_password" in payload:
        confirm_password = payload.get("confirm_password")
        if not isinstance(confirm_password, str) or confirm_password != new_password:
            return _json_error(
                "validation_error",
                "New password and confirmation do not match.",
                400,
            )

    if new_password == current_password:
        return _json_error(
            "validation_error",
            "New password must differ from the current password.",
            400,
        )

    if is_supabase_auth_enabled():
        try:
            supa_user, supa_token = supabase_password_sign_in_session(
                user.email,
                current_password,
            )
        except SupabaseAuthInvalidCredentialsError:
            return _json_error("invalid_credentials", "Current password is incorrect.", 401)
        except SupabaseAuthUnavailableError:
            return _json_error(
                "auth_provider_unavailable",
                "Authentication service is temporarily unavailable. Please try again shortly.",
                503,
            )
        if not _sync_supabase_user_id_for_login(user, supa_user.get("id")):
            return _json_error(
                "invalid_credentials",
                "Account identity verification failed.",
                401,
            )
        try:
            supabase_update_user_password(supa_token, new_password)
        except SupabaseAuthInvalidCredentialsError as exc:
            return _json_error("validation_error", str(exc), 400)
        except SupabaseAuthUnavailableError:
            return _json_error(
                "auth_provider_unavailable",
                "Authentication service is temporarily unavailable. Please try again shortly.",
                503,
            )
    else:
        if not user.check_password(current_password):
            return _json_error("invalid_credentials", "Current password is incorrect.", 401)

    now = utcnow()
    user.set_password(new_password)
    user.must_change_password = False
    user.password_changed_at = now
    user.token_version = (user.token_version or 1) + 1
    record_admin_audit(
        actor_user_id=user.id,
        action_type="staff_password_changed",
        target_type="user",
        target_id=user.id,
        branch_id=user.branch_id,
        summary=f"Account password updated via Settings -> Security by {user.full_name} ({user.email}).",
    )
    db.session.commit()

    active_claims = getattr(g, "current_auth_claims", None)
    if isinstance(active_claims, dict) and active_claims.get("jti") and active_claims.get("exp"):
        _blocklist_token(
            active_claims["jti"],
            active_claims.get("type", "access"),
            user.id,
            datetime.fromtimestamp(active_claims["exp"], tz=timezone.utc),
        )

    claims = _build_token_claims(user)
    identity = str(user.id)
    access_token = create_access_token(identity=identity, additional_claims=claims)
    refresh_token = create_refresh_token(identity=identity, additional_claims=claims)

    user_data = user.to_dict()
    if user.branch is not None:
        user_data["branch"] = {
            "id": user.branch.id,
            "code": user.branch.code,
            "name": user.branch.name,
            "city": user.branch.city,
        }

    return (
        jsonify(
            {
                "message": "Password updated successfully.",
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "Bearer",
                "user": user_data,
            }
        ),
        200,
    )


def _generate_secure_temporary_password() -> str:
    """Generate a high-entropy 16-character temporary password satisfying complexity rules."""
    upper = secrets.choice(string.ascii_uppercase)
    lower = secrets.choice(string.ascii_lowercase)
    digit = secrets.choice(string.digits)
    symbol = secrets.choice("!@#$%^&*")
    pool = string.ascii_letters + string.digits + "!@#$%^&*"
    rest = [secrets.choice(pool) for _ in range(12)]
    chars = [upper, lower, digit, symbol, *rest]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


@auth_bp.route("/branch-managers", methods=["GET"])
@owner_required
def list_branch_managers():
    """Owner-only endpoint to list all branch_manager accounts across branches."""
    branch_id, branch_err = parse_int(
        request.args.get("branch_id"),
        "branch_id",
        required=False,
        minimum=1,
    )
    if branch_err is not None:
        return branch_err

    is_active, active_err = parse_optional_bool_query(
        request.args.get("is_active"),
        "is_active",
    )
    if active_err is not None:
        return active_err

    raw_q = request.args.get("q")
    search_term = ""
    if raw_q is not None:
        if not isinstance(raw_q, str):
            return _json_error("validation_error", "q must be a string.", 400)
        search_term = raw_q.strip()
        if len(search_term) > 120:
            return _json_error(
                "validation_error",
                "q must not exceed 120 characters.",
                400,
            )

    stmt = (
        db.select(User)
        .options(selectinload(User.branch))
        .where(User.role == "branch_manager")
        .order_by(User.full_name.asc(), User.id.asc())
    )

    if branch_id is not None:
        stmt = stmt.where(User.branch_id == branch_id)
    if is_active is not None:
        stmt = stmt.where(User.is_active.is_(is_active))
    if search_term:
        pattern = f"%{escape_like_pattern(search_term)}%"
        stmt = stmt.where(
            or_(
                User.full_name.ilike(pattern, escape="\\"),
                User.email.ilike(pattern, escape="\\"),
                *build_user_phone_search_clauses(User, search_term, pattern),
            )
        )

    managers = db.session.execute(stmt).scalars().all()
    return (
        jsonify(
            {
                "branch_managers": [_serialize_branch_manager(m) for m in managers],
            }
        ),
        200,
    )


@auth_bp.route("/branch-managers/<int:manager_id>", methods=["GET"])
@owner_required
def get_branch_manager(manager_id: int):
    """Owner-only endpoint to view a single branch_manager account's details."""
    manager, err = _load_target_branch_manager(manager_id)
    if err is not None:
        return err
    return jsonify({"branch_manager": _serialize_branch_manager(manager)}), 200


@auth_bp.route("/branch-managers", methods=["POST"])
@owner_required
def provision_branch_manager():
    """Owner-only endpoint to provision a branch_manager account for a branch."""
    payload, err = _get_json_body()
    if err is not None:
        return err

    if "role" in payload and payload.get("role") != "branch_manager":
        return _json_error(
            "forbidden_role",
            "This endpoint can only provision branch_manager accounts.",
            403,
        )

    full_name, name_err = validate_full_name(payload.get("full_name"))
    if name_err:
        return _json_error("validation_error", name_err, 400)

    email, email_err = validate_email(payload.get("email"))
    if email_err:
        return _json_error("validation_error", email_err, 400)

    phone, phone_err = validate_phone(
        payload.get("phone"),
        phone_country=payload.get("phone_country"),
        required=False,
    )
    if phone_err:
        return _json_error("validation_error", phone_err, 400)

    password = payload.get("password")
    password_err = validate_password(password)
    if password_err:
        return _json_error("validation_error", password_err, 400)

    branch, branch_err = _resolve_active_branch(payload.get("branch_id"))
    if branch_err is not None:
        return branch_err

    dup_err = _check_unique_contact(email=email, phone=phone)
    if dup_err is not None:
        return dup_err

    must_change_pw = False

    supabase_user_id = None
    if is_supabase_auth_enabled() and is_supabase_admin_configured():
        try:
            supa_created = supabase_admin_create_user(
                email,
                password,
                full_name=full_name,
                email_confirm=True,
            )
            supabase_user_id = str(supa_created.get("id") or "").strip() or None
        except SupabaseAuthInvalidCredentialsError as exc:
            return _json_error("validation_error", str(exc), 400)
        except SupabaseAuthUnavailableError:
            return _json_error(
                "auth_provider_unavailable",
                "Authentication service is temporarily unavailable while provisioning account.",
                503,
            )

    manager = User(
        full_name=full_name,
        email=email,
        phone=phone,
        phone_e164=phone,
        role="branch_manager",
        branch_id=branch.id,
        branch=branch,
        is_active=True,
        must_change_password=must_change_pw,
        supabase_user_id=supabase_user_id,
    )
    manager.set_password(password)

    try:
        db.session.add(manager)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _json_error(
            "conflict",
            "An account with the provided email or phone already exists.",
            409,
        )

    return (
        jsonify(
            {
                "message": "Branch manager provisioned successfully.",
                "user": _serialize_branch_manager(manager),
            }
        ),
        201,
    )


@auth_bp.route("/branch-managers/<int:manager_id>", methods=["PATCH", "PUT"])
@owner_required
def update_branch_manager(manager_id: int):
    """Owner-only endpoint to update a branch_manager's profile or branch assignment."""
    manager, err = _load_target_branch_manager(manager_id)
    if err is not None:
        return err

    payload, body_err = _get_json_body()
    if body_err is not None:
        return body_err

    if "role" in payload and payload.get("role") != "branch_manager":
        return _json_error(
            "forbidden_role",
            "Branch manager role cannot be changed.",
            403,
        )

    updatable_keys = ("full_name", "email", "phone", "branch_id", "is_active")
    if not any(key in payload for key in updatable_keys):
        return _json_error(
            "validation_error",
            "At least one updatable field (full_name, email, phone, branch_id, or is_active) is required.",
            400,
        )

    next_email = None
    next_phone = None
    phone_provided = False
    previous_branch_id = manager.branch_id
    previous_is_active = bool(manager.is_active)
    previous_email = manager.email

    if "full_name" in payload:
        full_name, name_err = validate_full_name(payload.get("full_name"))
        if name_err:
            return _json_error("validation_error", name_err, 400)
        manager.full_name = full_name

    if "email" in payload:
        next_email, email_err = validate_email(payload.get("email"))
        if email_err:
            return _json_error("validation_error", email_err, 400)

    if "phone" in payload:
        phone_provided = True
        next_phone, phone_err = validate_phone(
            payload.get("phone"),
            phone_country=payload.get("phone_country"),
            required=False,
        )
        if phone_err:
            return _json_error("validation_error", phone_err, 400)

    if "branch_id" in payload:
        branch, branch_err = _resolve_active_branch(payload.get("branch_id"))
        if branch_err is not None:
            return branch_err
        manager.branch_id = branch.id
        manager.branch = branch

    if "is_active" in payload:
        is_active_val, active_err = parse_bool(
            payload.get("is_active"),
            "is_active",
            allow_null=False,
        )
        if active_err is not None:
            return active_err
        manager.is_active = is_active_val

    dup_err = _check_unique_contact(
        email=next_email,
        phone=next_phone,
        exclude_user_id=manager.id,
    )
    if dup_err is not None:
        return dup_err

    if next_email is not None:
        manager.email = next_email
    if phone_provided:
        manager.phone = next_phone
        manager.phone_e164 = next_phone

    try:
        manager.validate()
    except ValueError:
        current_app.logger.warning("Validation error updating branch manager %s", manager_id)
        return _json_error("validation_error", "Provided branch manager details are invalid.", 400)

    if (
        manager.branch_id != previous_branch_id
        or bool(manager.is_active) != previous_is_active
        or manager.email != previous_email
    ):
        manager.token_version = (manager.token_version or 1) + 1

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _json_error(
            "conflict",
            "An account with the provided email or phone already exists.",
            409,
        )

    return (
        jsonify(
            {
                "message": "Branch manager updated successfully.",
                "branch_manager": _serialize_branch_manager(manager),
            }
        ),
        200,
    )


@auth_bp.route("/branch-managers/<int:manager_id>/status", methods=["PATCH"])
@owner_required
def update_branch_manager_status(manager_id: int):
    """Owner-only endpoint to activate or deactivate a branch_manager account."""
    manager, err = _load_target_branch_manager(manager_id)
    if err is not None:
        return err

    payload, body_err = _get_json_body()
    if body_err is not None:
        return body_err

    is_active_val, active_err = parse_bool(
        payload.get("is_active"),
        "is_active",
        allow_null=False,
    )
    if active_err is not None:
        return active_err

    previous_is_active = bool(manager.is_active)
    manager.is_active = is_active_val
    reassigned_branch = None
    if "reassign_branch_id" in payload and payload.get("reassign_branch_id") is not None:
        reassigned_branch, branch_err = _resolve_active_branch(payload.get("reassign_branch_id"))
        if branch_err is not None:
            return branch_err
        manager.branch_id = reassigned_branch.id
        manager.branch = reassigned_branch

    raw_reason = payload.get("reason")
    reason_text = raw_reason.strip()[:500] if isinstance(raw_reason, str) and raw_reason.strip() else None

    if bool(is_active_val) != previous_is_active or not is_active_val:
        manager.token_version = (manager.token_version or 1) + 1

    if (
        is_supabase_auth_enabled()
        and manager.supabase_user_id
        and is_supabase_admin_configured()
    ):
        try:
            supabase_admin_update_user_status(
                manager.supabase_user_id,
                is_active=bool(is_active_val),
            )
            if not is_active_val:
                supabase_admin_revoke_user_sessions(manager.supabase_user_id)
        except SupabaseAuthUnavailableError:
            return _json_error(
                "auth_provider_unavailable",
                "Authentication service is temporarily unavailable while updating user status.",
                503,
            )

    actor = get_current_user()
    action_type = "branch_manager_activated" if is_active_val else "branch_manager_deactivated"
    record_admin_audit(
        actor_user_id=actor.id if actor else None,
        action_type=action_type,
        target_type="user",
        target_id=manager.id,
        branch_id=manager.branch_id,
        reason=reason_text,
        summary=(
            f"{'Activated' if is_active_val else 'Deactivated'} branch manager "
            f"{manager.full_name} ({manager.email}) and revoked active tokens."
        ),
        details={
            "reassigned_branch_id": reassigned_branch.id if reassigned_branch else None,
        },
    )
    db.session.commit()

    action_label = "activated" if is_active_val else "deactivated"
    return (
        jsonify(
            {
                "message": f"Branch manager {action_label} successfully.",
                "branch_manager": _serialize_branch_manager(manager),
            }
        ),
        200,
    )


@auth_bp.route("/branch-managers/<int:manager_id>/revoke-sessions", methods=["POST"])
@owner_required
def revoke_branch_manager_sessions(manager_id: int):
    """Owner-only endpoint to immediately revoke all active JWT sessions for a branch manager."""
    manager, err = _load_target_branch_manager(manager_id)
    if err is not None:
        return err

    payload = request.get_json(silent=True) or {}
    raw_reason = payload.get("reason") if isinstance(payload, dict) else None
    reason_text = raw_reason.strip()[:500] if isinstance(raw_reason, str) and raw_reason.strip() else None

    manager.token_version = (manager.token_version or 1) + 1
    if (
        is_supabase_auth_enabled()
        and manager.supabase_user_id
        and is_supabase_admin_configured()
    ):
        try:
            supabase_admin_revoke_user_sessions(manager.supabase_user_id)
        except SupabaseAuthUnavailableError:
            return _json_error(
                "auth_provider_unavailable",
                "Authentication service is temporarily unavailable while revoking sessions.",
                503,
            )
    actor = get_current_user()
    record_admin_audit(
        actor_user_id=actor.id if actor else None,
        action_type="branch_manager_sessions_revoked",
        target_type="user",
        target_id=manager.id,
        branch_id=manager.branch_id,
        reason=reason_text or "Session revocation triggered by Owner",
        summary=f"Revoked active sessions for branch manager {manager.full_name} ({manager.email}).",
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": "Active sessions revoked for branch manager.",
                "branch_manager": _serialize_branch_manager(manager),
            }
        ),
        200,
    )


@auth_bp.route("/branch-managers/<int:manager_id>/reset-password", methods=["POST"])
@owner_required
def reset_branch_manager_password(manager_id: int):
    """Owner-authorized endpoint to reset a branch_manager password, revoke active sessions, and audit."""
    manager, err = _load_target_branch_manager(manager_id)
    if err is not None:
        return err

    payload = request.get_json(silent=True)
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return _json_error("invalid_request", "Request body must be a valid JSON object.", 400)

    raw_temp = payload.get("new_password")
    if raw_temp is None:
        raw_temp = payload.get("temporary_password")
    if raw_temp is None:
        raw_temp = payload.get("password")

    generated = False
    if raw_temp is None or (isinstance(raw_temp, str) and not raw_temp.strip()):
        temp_password = _generate_secure_temporary_password()
        generated = True
    else:
        pw_err = validate_password(raw_temp)
        if pw_err:
            return _json_error("validation_error", pw_err, 400)
        if "confirm_password" in payload:
            confirm_password = payload.get("confirm_password")
            if not isinstance(confirm_password, str) or confirm_password != raw_temp:
                return _json_error(
                    "validation_error",
                    "New password and confirmation do not match.",
                    400,
                )
        temp_password = raw_temp

    require_change = False
    if "require_password_change" in payload:
        req_val, req_err = parse_bool(
            payload.get("require_password_change"),
            "require_password_change",
            allow_null=False,
        )
        if req_err is not None:
            return req_err
        require_change = bool(req_val)

    is_prod = str(current_app.config.get("APP_ENV", "")).strip().lower() == "production"
    supabase_synced = False
    if is_supabase_auth_enabled():
        if manager.supabase_user_id and is_supabase_admin_configured():
            try:
                supabase_admin_update_user_password(manager.supabase_user_id, temp_password)
                supabase_admin_revoke_user_sessions(manager.supabase_user_id)
                supabase_synced = True
            except SupabaseAuthInvalidCredentialsError as exc:
                return _json_error("validation_error", str(exc), 400)
            except SupabaseAuthUnavailableError:
                return _json_error(
                    "auth_provider_unavailable",
                    "Authentication service is temporarily unavailable while resetting manager password.",
                    503,
                )
        elif is_prod:
            return _json_error(
                "auth_provider_unavailable",
                "Supabase Admin credentials are required to reset manager passwords in production.",
                503,
            )

    actor = get_current_user()
    manager.set_password(temp_password)
    manager.must_change_password = require_change
    manager.password_changed_at = utcnow()
    manager.token_version = (manager.token_version or 1) + 1
    record_admin_audit(
        actor_user_id=actor.id if actor else None,
        action_type="branch_manager_password_reset",
        target_type="user",
        target_id=manager.id,
        branch_id=manager.branch_id,
        summary=(
            f"Owner {actor.full_name if actor else 'System'} reset password and revoked active "
            f"sessions for branch manager {manager.full_name} ({manager.email})."
        ),
        details={
            "branch_id": manager.branch_id,
            "manager_id": manager.id,
            "sessions_revoked": True,
            "supabase_synced": supabase_synced,
            "token_version": manager.token_version,
        },
    )
    db.session.commit()

    response_payload = {
        "message": "Branch manager password updated and active sessions revoked.",
        "branch_manager": _serialize_branch_manager(manager),
        "supabase_synced": supabase_synced,
    }
    if generated:
        response_payload["temporary_password"] = temp_password
    return jsonify(response_payload), 200


OWNER_INVITE_TTL_HOURS = 48


def _hash_invitation_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _serialize_owner_account(owner: User, current_user_id: int | None = None) -> dict:
    return {
        "id": owner.id,
        "full_name": owner.full_name,
        "email": owner.email,
        "phone": owner.phone,
        "role": owner.role,
        "is_active": bool(owner.is_active),
        "must_change_password": bool(owner.must_change_password),
        "token_version": owner.token_version,
        "last_login_at": format_utc_iso(owner.last_login_at),
        "password_changed_at": format_utc_iso(owner.password_changed_at),
        "created_at": format_utc_iso(owner.created_at),
        "is_self": owner.id == current_user_id,
    }


def _serialize_owner_invitation(inv: OwnerInvitation) -> dict:
    now_utc = utcnow()
    expires_utc = ensure_utc(inv.expires_at)
    effective_status = inv.status
    if inv.status == "pending" and expires_utc is not None and expires_utc <= now_utc:
        effective_status = "expired"

    return {
        "id": inv.id,
        "email": inv.email,
        "full_name": inv.full_name,
        "status": effective_status,
        "invited_by": inv.invited_by,
        "invited_by_user": (
            {
                "id": inv.inviter.id,
                "full_name": inv.inviter.full_name,
                "email": inv.inviter.email,
            }
            if inv.inviter is not None
            else None
        ),
        "accepted_user_id": inv.accepted_user_id,
        "accepted_at": format_utc_iso(inv.accepted_at),
        "revoked_at": format_utc_iso(inv.revoked_at),
        "expires_at": format_utc_iso(inv.expires_at),
        "created_at": format_utc_iso(inv.created_at),
    }


@auth_bp.route("/owners", methods=["GET"])
@owner_required
def list_owners_and_invitations():
    """Owner-only listing of all Owner accounts and multi-owner invitations."""
    current_user = get_current_user()
    owners = db.session.execute(
        db.select(User)
        .where(User.role == "owner")
        .order_by(User.is_active.desc(), User.id.asc())
    ).scalars().all()
    invitations = db.session.execute(
        db.select(OwnerInvitation)
        .options(selectinload(OwnerInvitation.inviter))
        .order_by(OwnerInvitation.created_at.desc(), OwnerInvitation.id.desc())
        .limit(50)
    ).scalars().all()

    active_owner_count = sum(1 for o in owners if o.is_active)
    return (
        jsonify(
            {
                "owners": [_serialize_owner_account(o, current_user.id) for o in owners],
                "invitations": [_serialize_owner_invitation(i) for i in invitations],
                "summary": {
                    "total_owners": len(owners),
                    "active_owners": active_owner_count,
                    "pending_invitations": sum(
                        1 for i in invitations if _serialize_owner_invitation(i)["status"] == "pending"
                    ),
                },
            }
        ),
        200,
    )


@auth_bp.route("/owners/invite", methods=["POST"])
@owner_required
def invite_owner():
    """Owner-only endpoint to invite an additional Owner by email with a 48h token-gated invite."""
    current_user = get_current_user()
    payload, err = _get_json_body()
    if err is not None:
        return err

    full_name, name_err = validate_full_name(payload.get("full_name"))
    if name_err:
        return _json_error("validation_error", name_err, 400)

    email, email_err = validate_email(payload.get("email"))
    if email_err or not email:
        return _json_error("validation_error", email_err or "Valid email is required.", 400)

    existing_user = db.session.execute(
        db.select(User).where(User.email == email)
    ).scalar_one_or_none()
    if existing_user is not None:
        return _json_error(
            "duplicate_email",
            "An account with this email address already exists.",
            409,
        )

    now_utc = utcnow()
    existing_invites = db.session.execute(
        db.select(OwnerInvitation).where(
            OwnerInvitation.email == email,
            OwnerInvitation.status == "pending",
        )
    ).scalars().all()
    for prev in existing_invites:
        prev.status = "revoked"
        prev.revoked_at = now_utc

    raw_token = secrets.token_urlsafe(32)
    invitation = OwnerInvitation(
        email=email,
        full_name=full_name,
        token_hash=_hash_invitation_token(raw_token),
        status="pending",
        invited_by=current_user.id,
        expires_at=now_utc + timedelta(hours=OWNER_INVITE_TTL_HOURS),
    )
    db.session.add(invitation)
    db.session.flush()

    frontend_base = str(current_app.config.get("FRONTEND_BASE_URL") or "http://localhost:5173").rstrip("/")
    invite_url = f"{frontend_base}/accept-owner-invite?token={quote(raw_token, safe='')}"

    email_sent = False
    delivery_note = None
    if is_email_delivery_configured():
        try:
            send_owner_invitation_email(
                to_email=email,
                invitee_name=full_name,
                invited_by_name=current_user.full_name,
                invite_url=invite_url,
                invite_token=raw_token,
                expires_hours=OWNER_INVITE_TTL_HOURS,
            )
            email_sent = True
        except (EmailDeliveryNotConfiguredError, EmailDeliveryFailedError) as exc:
            db.session.rollback()
            return _json_error("email_delivery_failed", str(exc), 502)
    else:
        delivery_note = (
            "SMTP is not configured, so no email was sent automatically. "
            "Share this secure one-time invitation link directly or configure SMTP in Account Settings."
        )

    record_admin_audit(
        actor_user_id=current_user.id,
        action_type="owner_invited",
        target_type="owner_invitation",
        target_id=invitation.id,
        summary=f"Invited {full_name} ({email}) as an Owner.",
        details={
            "email": email,
            "email_sent": email_sent,
            "expires_hours": OWNER_INVITE_TTL_HOURS,
        },
    )
    db.session.commit()

    refreshed = db.session.execute(
        db.select(OwnerInvitation)
        .options(selectinload(OwnerInvitation.inviter))
        .where(OwnerInvitation.id == invitation.id)
    ).scalar_one()

    response_data = {
        "message": (
            f"Owner invitation sent to {email}."
            if email_sent
            else "Owner invitation created (email not sent because SMTP is not configured)."
        ),
        "invitation": _serialize_owner_invitation(refreshed),
        "email_sent": email_sent,
    }
    if not email_sent:
        response_data["manual_invite_url"] = invite_url
        response_data["delivery_note"] = delivery_note
    return jsonify(response_data), 201


@auth_bp.route("/owners/invitations/<int:invitation_id>/revoke", methods=["POST"])
@owner_required
def revoke_owner_invitation(invitation_id: int):
    """Owner-only endpoint to revoke a pending Owner invitation."""
    current_user = get_current_user()
    invitation = db.session.execute(
        db.select(OwnerInvitation)
        .options(selectinload(OwnerInvitation.inviter))
        .where(OwnerInvitation.id == invitation_id)
    ).scalar_one_or_none()
    if invitation is None:
        return _json_error("not_found", "Owner invitation was not found.", 404)
    if invitation.status != "pending":
        return _json_error(
            "invalid_transition",
            f"Invitation is already {invitation.status!r} and cannot be revoked.",
            409,
        )

    invitation.status = "revoked"
    invitation.revoked_at = utcnow()
    record_admin_audit(
        actor_user_id=current_user.id,
        action_type="owner_invitation_revoked",
        target_type="owner_invitation",
        target_id=invitation.id,
        summary=f"Revoked pending Owner invitation for {invitation.email}.",
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": "Owner invitation revoked.",
                "invitation": _serialize_owner_invitation(invitation),
            }
        ),
        200,
    )


@auth_bp.route("/owner-invitations/validate", methods=["GET", "POST"])
def validate_owner_invitation_token():
    """Public token-gated verification endpoint used by the Owner invitation acceptance page.

    Prefer POST with JSON body ``{"token": "..."}`` so single-use tokens stay out of URL logs.
    GET query param remains supported only for backward compatibility.
    """
    if _auth_rate_limits_enabled():
        limit_err = enforce_rate_limit_buckets(
            _AUTH_RATE_LIMIT_EXTENSION,
            [(f"auth:owner_invite_validate:ip:{get_client_ip()}", 20, 300)],
            message=_AUTH_RATE_LIMIT_MESSAGE,
        )
        if limit_err is not None:
            return limit_err

    if request.method == "POST":
        payload, err = _get_json_body()
        if err is not None:
            return err
        raw_token = str(payload.get("token") or "").strip()
    else:
        raw_token = (request.args.get("token") or "").strip()
    if not raw_token:
        return _json_error("validation_error", "Invitation token is required.", 400)

    token_hash = _hash_invitation_token(raw_token)
    invitation = db.session.execute(
        db.select(OwnerInvitation).where(OwnerInvitation.token_hash == token_hash)
    ).scalar_one_or_none()
    if invitation is None:
        return _json_error("invalid_invitation_token", "Owner invitation link is invalid.", 404)
    if invitation.status == "accepted":
        return _json_error("invitation_already_accepted", "This Owner invitation has already been accepted.", 409)
    if invitation.status == "revoked":
        return _json_error("invitation_revoked", "This Owner invitation has been revoked.", 410)

    exp_utc = ensure_utc(invitation.expires_at)
    if exp_utc is None or exp_utc <= utcnow():
        return _json_error("invitation_expired", "This Owner invitation has expired.", 410)

    return (
        jsonify(
            {
                "valid": True,
                "invitation": {
                    "email": invitation.email,
                    "full_name": invitation.full_name,
                    "expires_at": format_utc_iso(invitation.expires_at),
                },
            }
        ),
        200,
    )


@auth_bp.route("/owner-invitations/accept", methods=["POST"])
def accept_owner_invitation():
    """Complete a pending Owner invitation by validating its token and setting an initial password."""
    if _auth_rate_limits_enabled():
        limit_err = enforce_rate_limit_buckets(
            _AUTH_RATE_LIMIT_EXTENSION,
            [(f"auth:owner_invite_accept:ip:{get_client_ip()}", 10, 300)],
            message=_AUTH_RATE_LIMIT_MESSAGE,
        )
        if limit_err is not None:
            return limit_err

    payload, err = _get_json_body()
    if err is not None:
        return err

    raw_token = str(payload.get("token") or "").strip()
    if not raw_token:
        return _json_error("validation_error", "Invitation token is required.", 400)

    token_hash = _hash_invitation_token(raw_token)
    invitation = db.session.execute(
        db.select(OwnerInvitation)
        .where(OwnerInvitation.token_hash == token_hash)
        .with_for_update()
    ).scalar_one_or_none()
    if invitation is None:
        return _json_error("invalid_invitation_token", "Owner invitation link is invalid.", 404)
    if invitation.status == "accepted":
        return _json_error("invitation_already_accepted", "This Owner invitation has already been accepted.", 409)
    if invitation.status == "revoked":
        return _json_error("invitation_revoked", "This Owner invitation has been revoked.", 410)

    exp_utc = ensure_utc(invitation.expires_at)
    if exp_utc is None or exp_utc <= utcnow():
        invitation.status = "expired"
        db.session.commit()
        return _json_error("invitation_expired", "This Owner invitation has expired.", 410)

    existing_user = db.session.execute(
        db.select(User).where(User.email == invitation.email)
    ).scalar_one_or_none()
    if existing_user is not None:
        return _json_error(
            "duplicate_email",
            "An account with this email address already exists.",
            409,
        )

    chosen_name = invitation.full_name
    if "full_name" in payload and payload.get("full_name"):
        chosen_name, name_err = validate_full_name(payload.get("full_name"))
        if name_err:
            return _json_error("validation_error", name_err, 400)

    new_password = payload.get("password")
    pw_err = validate_password(new_password)
    if pw_err:
        return _json_error("validation_error", pw_err, 400)
    confirm_password = payload.get("confirm_password")
    if not isinstance(confirm_password, str) or confirm_password != new_password:
        return _json_error("validation_error", "Password and confirmation do not match.", 400)

    now_utc = utcnow()
    new_owner = User(
        full_name=chosen_name,
        email=invitation.email,
        role="owner",
        branch_id=None,
        is_active=True,
        must_change_password=False,
        password_changed_at=now_utc,
        token_version=1,
    )
    new_owner.set_password(new_password)
    db.session.add(new_owner)
    db.session.flush()

    invitation.status = "accepted"
    invitation.accepted_at = now_utc
    invitation.accepted_user_id = new_owner.id

    record_admin_audit(
        actor_user_id=new_owner.id,
        action_type="owner_invitation_accepted",
        target_type="user",
        target_id=new_owner.id,
        summary=f"Owner account activated for {new_owner.full_name} ({new_owner.email}) via verified invitation.",
        details={"invitation_id": invitation.id, "invited_by": invitation.invited_by},
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": "Owner account created cleanly. You may now sign in to the Owner Portal.",
                "user": _serialize_owner_account(new_owner),
            }
        ),
        201,
    )


@auth_bp.route("/owners/<int:owner_id>/deactivate", methods=["POST"])
@owner_required
def deactivate_owner_account(owner_id: int):
    """Owner-only deactivation with strict self-lockout and last-active-Owner protection."""
    current_user = get_current_user()
    if current_user.id == owner_id:
        return _json_error(
            "forbidden",
            "You cannot deactivate your own active Owner account.",
            403,
        )

    target = db.session.execute(
        db.select(User).where(User.id == owner_id, User.role == "owner")
    ).scalar_one_or_none()
    if target is None:
        return _json_error("not_found", "Owner account was not found.", 404)
    if not target.is_active:
        return _json_error("invalid_transition", "Owner account is already deactivated.", 409)

    active_count = db.session.execute(
        db.select(db.func.count())
        .select_from(User)
        .where(User.role == "owner", User.is_active.is_(True))
    ).scalar_one()
    if active_count <= 1:
        return _json_error(
            "last_active_owner_protected",
            "Cannot deactivate the last remaining active Owner account.",
            409,
        )

    payload = request.get_json(silent=True) or {}
    raw_reason = payload.get("reason") if isinstance(payload, dict) else None
    reason_text = raw_reason.strip()[:500] if isinstance(raw_reason, str) and raw_reason.strip() else None

    target.is_active = False
    target.token_version = (target.token_version or 1) + 1
    record_admin_audit(
        actor_user_id=current_user.id,
        action_type="owner_deactivated",
        target_type="user",
        target_id=target.id,
        reason=reason_text or "Deactivated by peer Owner",
        summary=f"Deactivated Owner account {target.full_name} ({target.email}) and revoked all sessions.",
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": "Owner account deactivated and active sessions revoked.",
                "owner": _serialize_owner_account(target, current_user.id),
            }
        ),
        200,
    )


@auth_bp.route("/owners/<int:owner_id>/activate", methods=["POST"])
@owner_required
def activate_owner_account(owner_id: int):
    """Owner-only reactivation of a previously deactivated Owner account."""
    current_user = get_current_user()
    target = db.session.execute(
        db.select(User).where(User.id == owner_id, User.role == "owner")
    ).scalar_one_or_none()
    if target is None:
        return _json_error("not_found", "Owner account was not found.", 404)
    if target.is_active:
        return _json_error("invalid_transition", "Owner account is already active.", 409)

    target.is_active = True
    record_admin_audit(
        actor_user_id=current_user.id,
        action_type="owner_activated",
        target_type="user",
        target_id=target.id,
        summary=f"Reactivated Owner account {target.full_name} ({target.email}).",
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": "Owner account reactivated.",
                "owner": _serialize_owner_account(target, current_user.id),
            }
        ),
        200,
    )


@auth_bp.route("/owners/<int:owner_id>/revoke-sessions", methods=["POST"])
@owner_required
def revoke_owner_sessions(owner_id: int):
    """Owner-only session revocation for another Owner account."""
    current_user = get_current_user()
    target = db.session.execute(
        db.select(User).where(User.id == owner_id, User.role == "owner")
    ).scalar_one_or_none()
    if target is None:
        return _json_error("not_found", "Owner account was not found.", 404)

    target.token_version = (target.token_version or 1) + 1
    record_admin_audit(
        actor_user_id=current_user.id,
        action_type="owner_sessions_revoked",
        target_type="user",
        target_id=target.id,
        summary=f"Revoked active JWT sessions for Owner {target.full_name} ({target.email}).",
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": "All active sessions revoked for Owner account.",
                "owner": _serialize_owner_account(target, current_user.id),
            }
        ),
        200,
    )


@auth_bp.route("/owners/audit-logs", methods=["GET"])
@owner_required
def list_admin_audit_logs():
    """Owner-only audit log feed covering Owner, Manager, Staff, Payroll, Media, and No-Show actions."""
    page, limit, page_err = parse_pagination_params(default_limit=40, max_limit=100)
    if page_err is not None:
        return page_err

    stmt = (
        db.select(AdminAuditLog)
        .options(selectinload(AdminAuditLog.actor))
        .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
    )
    action_filter = (request.args.get("action_type") or request.args.get("action") or "").strip()
    if action_filter:
        stmt = stmt.where(AdminAuditLog.action == action_filter)
    target_filter = (request.args.get("target_type") or "").strip()
    if target_filter:
        stmt = stmt.where(AdminAuditLog.target_type == target_filter)

    items, pagination = paginate_select(stmt, page, limit)
    return (
        jsonify(
            {
                "audit_logs": [serialize_admin_audit(item) for item in items],
                "pagination": pagination,
            }
        ),
        200,
    )
