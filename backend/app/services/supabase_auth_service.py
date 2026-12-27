"""Supabase Auth (GoTrue REST) integration service for internal staff authentication.

Uses Python stdlib urllib only (zero extra dependencies) and keeps Supabase service-role
credentials strictly server-side. When SUPABASE_AUTH_ENABLED is false (default in local
tests), existing Flask-JWT password verification remains active unchanged.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from flask import current_app

DEFAULT_SUPABASE_AUTH_TIMEOUT_SECONDS = 8.0


class SupabaseAuthError(RuntimeError):
    """Base error for Supabase Auth interactions."""


class SupabaseAuthNotConfiguredError(SupabaseAuthError):
    """Raised when Supabase Auth is requested without required configuration."""


class SupabaseAuthInvalidCredentialsError(SupabaseAuthError):
    """Raised when Supabase rejects staff credentials or a recovery token."""


class SupabaseAuthUnavailableError(SupabaseAuthError):
    """Raised when Supabase Auth cannot be reached or returns a server error."""


def _get_supabase_url() -> str:
    return str(current_app.config.get("SUPABASE_URL") or "").strip().rstrip("/")


def _get_supabase_anon_key() -> str:
    return str(current_app.config.get("SUPABASE_ANON_KEY") or "").strip()


def is_supabase_auth_configured() -> bool:
    return bool(_get_supabase_url() and _get_supabase_anon_key())


def is_supabase_auth_enabled() -> bool:
    return bool(
        current_app.config.get("SUPABASE_AUTH_ENABLED", False)
        and is_supabase_auth_configured()
    )


def _request_json(
    method: str,
    path: str,
    *,
    payload: dict | None = None,
    bearer_token: str | None = None,
    api_key: str | None = None,
    timeout_seconds: float = DEFAULT_SUPABASE_AUTH_TIMEOUT_SECONDS,
    urlopen_fn=None,
) -> tuple[int, dict]:
    base_url = _get_supabase_url()
    resolved_key = (api_key or _get_supabase_anon_key()).strip()
    if not base_url or not resolved_key:
        raise SupabaseAuthNotConfiguredError(
            "SUPABASE_URL and SUPABASE_ANON_KEY must be configured."
        )

    url = f"{base_url}{path}"
    headers = {
        "apikey": resolved_key,
        "Content-Type": "application/json",
    }
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"

    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method.upper(), headers=headers)
    opener = urlopen_fn or urllib.request.urlopen

    try:
        with opener(req, timeout=timeout_seconds) as resp:
            status = int(getattr(resp, "status", 200))
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            raw = exc.read().decode("utf-8")
        except Exception:
            raw = ""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SupabaseAuthUnavailableError(
            f"Unable to reach Supabase Auth: {exc}"
        ) from exc

    parsed: dict = {}
    if raw:
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                parsed = loaded
        except ValueError:
            parsed = {}
    return status, parsed


def supabase_password_sign_in(email: str, password: str, *, urlopen_fn=None) -> dict:
    """Verify staff email/password against Supabase Auth and return verified user payload."""
    status, body = _request_json(
        "POST",
        "/auth/v1/token?grant_type=password",
        payload={"email": email, "password": password},
        urlopen_fn=urlopen_fn,
    )
    if status in (400, 401, 403):
        raise SupabaseAuthInvalidCredentialsError("Invalid email or password.")
    if status >= 500 or status == 429:
        raise SupabaseAuthUnavailableError(
            "Authentication service is temporarily unavailable. Please try again."
        )
    if status != 200 or not isinstance(body.get("user"), dict):
        raise SupabaseAuthInvalidCredentialsError("Invalid email or password.")
    return body["user"]


def supabase_send_password_recovery(
    email: str,
    *,
    redirect_to: str | None = None,
    urlopen_fn=None,
) -> None:
    """Trigger Supabase Auth's managed password recovery email."""
    path = "/auth/v1/recover"
    if redirect_to and redirect_to.strip():
        qs = urllib.parse.urlencode({"redirect_to": redirect_to.strip()})
        path = f"{path}?{qs}"
    status, _body = _request_json(
        "POST",
        path,
        payload={"email": email},
        urlopen_fn=urlopen_fn,
    )
    if status >= 500:
        raise SupabaseAuthUnavailableError(
            "Unable to send password recovery email right now. Please try again shortly."
        )


def supabase_verify_access_token(access_token: str, *, urlopen_fn=None) -> dict:
    """Authoritatively verify a Supabase access/recovery token via GET /auth/v1/user."""
    cleaned = (access_token or "").strip()
    if not cleaned:
        raise SupabaseAuthInvalidCredentialsError("Missing recovery token.")
    status, body = _request_json(
        "GET",
        "/auth/v1/user",
        bearer_token=cleaned,
        urlopen_fn=urlopen_fn,
    )
    if status in (400, 401, 403, 404):
        raise SupabaseAuthInvalidCredentialsError(
            "Recovery link is invalid or has expired. Please request a new reset email."
        )
    if status >= 500:
        raise SupabaseAuthUnavailableError(
            "Authentication service is temporarily unavailable. Please try again."
        )
    if status != 200 or not body.get("email"):
        raise SupabaseAuthInvalidCredentialsError(
            "Recovery link is invalid or has expired. Please request a new reset email."
        )
    return body


def supabase_update_user_password(
    access_token: str,
    new_password: str,
    *,
    urlopen_fn=None,
) -> dict:
    """Update the authenticated/recovering Supabase user's password."""
    cleaned = (access_token or "").strip()
    if not cleaned:
        raise SupabaseAuthInvalidCredentialsError("Missing recovery token.")
    status, body = _request_json(
        "PUT",
        "/auth/v1/user",
        payload={"password": new_password},
        bearer_token=cleaned,
        urlopen_fn=urlopen_fn,
    )
    if status in (400, 401, 403, 422):
        msg = (
            body.get("msg")
            or body.get("error_description")
            or body.get("message")
            or "Unable to update password. Please ensure it meets security requirements and try again."
        )
        raise SupabaseAuthInvalidCredentialsError(str(msg))
    if status >= 500:
        raise SupabaseAuthUnavailableError(
            "Authentication service is temporarily unavailable. Please try again."
        )
    return body
