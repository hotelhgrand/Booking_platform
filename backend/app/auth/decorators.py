from functools import wraps

from flask import g, jsonify, request
from flask_jwt_extended import get_jwt, get_jwt_identity, verify_jwt_in_request
from flask_jwt_extended.exceptions import JWTDecodeError
from jwt import PyJWTError

from app.extensions import db
from app.models.base import ensure_utc
from app.models.user import User


def _error_response(error_code: str, message: str, status_code: int):
    return jsonify({"error": error_code, "message": message}), status_code


def _extract_bearer_token() -> str | None:
    auth_header = (request.headers.get("Authorization") or "").strip()
    if not auth_header:
        return None
    parts = auth_header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def _verify_and_load_request_user() -> tuple[User | None, tuple | None]:
    """Authenticate caller from Flask-JWT session token or verified Supabase JWT."""
    g.current_user = None
    g.current_auth_claims = None

    try:
        verify_jwt_in_request()
        return load_authenticated_user()
    except (PyJWTError, JWTDecodeError):
        from app.services.supabase_auth_service import (
            SupabaseAuthInvalidCredentialsError,
            SupabaseAuthUnavailableError,
            is_supabase_auth_enabled,
            supabase_verify_jwt,
        )

        if not is_supabase_auth_enabled():
            raise
        raw_token = _extract_bearer_token()
        if not raw_token:
            raise
        # Attempt cryptographic verification as a Supabase-signed JWT before rejecting.
        try:
            supa_claims = supabase_verify_jwt(raw_token)
        except SupabaseAuthInvalidCredentialsError:
            return None, _error_response(
                "invalid_token",
                "Invalid or expired authentication token.",
                401,
            )
        except SupabaseAuthUnavailableError:
            return None, _error_response(
                "auth_provider_unavailable",
                "Authentication service is temporarily unavailable. Please try again shortly.",
                503,
            )

        user = db.session.execute(
            db.select(User).where(User.supabase_user_id == supa_claims["sub"])
        ).scalar_one_or_none()
        if user is None:
            return None, _error_response(
                "unauthorized",
                "Authenticated user account was not found.",
                401,
            )
        if not user.is_active:
            return None, _error_response(
                "account_inactive",
                "User account is inactive.",
                403,
            )
        if user.role == "branch_manager" and user.branch_id is None:
            return None, _error_response(
                "forbidden",
                "Branch manager account is not assigned to a branch.",
                403,
            )

        pw_changed_at = (
            ensure_utc(user.password_changed_at)
            if user.password_changed_at is not None
            else None
        )
        token_iat = supa_claims.get("iat")
        if (
            pw_changed_at is not None
            and isinstance(token_iat, (int, float))
            and token_iat < (pw_changed_at.timestamp() - 1)
        ):
            return None, _error_response(
                "token_revoked",
                "Authentication session has been invalidated. Please sign in again.",
                401,
            )

        g.current_user = user
        g.current_auth_claims = supa_claims
        return user, None


def load_authenticated_user() -> tuple[User | None, tuple | None]:
    """Reload the authenticated user from the database for authoritative RBAC checks."""
    identity = get_jwt_identity()
    try:
        user_id = int(identity)
    except (TypeError, ValueError):
        return None, _error_response(
            "invalid_token",
            "Invalid authentication identity.",
            401,
        )

    user = db.session.get(User, user_id)
    if user is None:
        return None, _error_response(
            "unauthorized",
            "Authenticated user account was not found.",
            401,
        )

    if not user.is_active:
        return None, _error_response(
            "account_inactive",
            "User account is inactive.",
            403,
        )

    jwt_data = get_jwt()
    claim_supa_sub = jwt_data.get("supa_sub")
    if (
        user.supabase_user_id
        and isinstance(claim_supa_sub, str)
        and claim_supa_sub.strip()
        and claim_supa_sub.strip() != user.supabase_user_id
    ):
        return None, _error_response(
            "token_revoked",
            "Authentication identity mismatch. Please sign in again.",
            401,
        )

    token_version = getattr(user, "token_version", 1) or 1
    claim_version = jwt_data.get("tv")
    if token_version > 1 and claim_version != token_version:
        return None, _error_response(
            "token_revoked",
            "Authentication session has been invalidated. Please sign in again.",
            401,
        )
    if claim_version is not None and claim_version != token_version:
        return None, _error_response(
            "token_revoked",
            "Authentication session has been invalidated. Please sign in again.",
            401,
        )

    if user.role == "branch_manager" and user.branch_id is None:
        return None, _error_response(
            "forbidden",
            "Branch manager account is not assigned to a branch.",
            403,
        )

    g.current_user = user
    g.current_auth_claims = jwt_data
    return user, None


def get_current_user() -> User | None:
    """Return the active DB-backed user attached to the current request context."""
    return getattr(g, "current_user", None)


def authorize_branch_access(target_branch_id: int, user: User | None) -> bool:
    """Return True if the DB-loaded user is allowed to manage target_branch_id."""
    if user is None or not user.is_active:
        return False
    if user.role == "owner":
        return True
    if user.role == "branch_manager":
        return user.branch_id is not None and user.branch_id == target_branch_id
    return False


def authorize_customer_access(target_user_id: int, user: User | None) -> bool:
    """Return True if the DB-loaded user owns the customer resource or is an owner."""
    if user is None or not user.is_active:
        return False
    if user.role == "owner":
        return True
    if user.role == "customer":
        return user.id == target_user_id
    return False


def authenticated_required(fn):
    """Protect a route so only active authenticated users may access it."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        _, err = _verify_and_load_request_user()
        if err is not None:
            return err
        return fn(*args, **kwargs)

    return wrapper


def roles_required(*allowed_roles: str):
    """Protect a route so only users with one of allowed_roles may access it."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user, err = _verify_and_load_request_user()
            if err is not None:
                return err
            if user.role not in allowed_roles:
                return _error_response(
                    "forbidden",
                    "You do not have permission to perform this action.",
                    403,
                )
            return fn(*args, **kwargs)

        return wrapper

    return decorator


owner_required = roles_required("owner")
branch_manager_required = roles_required("branch_manager")
customer_required = roles_required("customer")


def branch_access_required(branch_arg: str = "branch_id"):
    """Restrict branch-scoped management routes to owners or the branch's manager."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user, err = _verify_and_load_request_user()
            if err is not None:
                return err

            raw_branch_id = kwargs.get(branch_arg)
            try:
                target_branch_id = int(raw_branch_id)
            except (TypeError, ValueError):
                return _error_response(
                    "invalid_branch",
                    "A valid branch ID is required.",
                    400,
                )

            if not authorize_branch_access(target_branch_id, user):
                return _error_response(
                    "forbidden",
                    "You do not have access to this branch.",
                    403,
                )

            return fn(*args, **kwargs)

        return wrapper

    return decorator
