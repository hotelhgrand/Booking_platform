"""Supabase Auth (GoTrue REST & JWT verification) service for HotelHGrand.

Uses Python stdlib urllib/hashlib/PyJWT only (zero native C DLL dependencies so it
runs cleanly under strict Windows Application Control, Docker Linux, and serverless).
Keeps SUPABASE_SERVICE_ROLE_KEY and SUPABASE_JWT_SECRET strictly server-side.
"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import jwt
from flask import current_app

DEFAULT_SUPABASE_AUTH_TIMEOUT_SECONDS = 8.0
DEFAULT_JWKS_CACHE_TTL_SECONDS = 300.0
DEFAULT_JWT_LEEWAY_SECONDS = 30

# NIST P-256 (secp256r1) curve domain parameters for pure-Python ES256 JWS verification.
_P256_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_P256_A = (_P256_P - 3) % _P256_P
_P256_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_P256_G = (
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
)

_JWKS_CACHE_LOCK = threading.Lock()
_JWKS_CACHE: dict[str, tuple[float, list[dict]]] = {}


class SupabaseAuthError(RuntimeError):
    """Base error for Supabase Auth interactions."""


class SupabaseAuthNotConfiguredError(SupabaseAuthError):
    """Raised when Supabase Auth is requested without required configuration."""


class SupabaseAuthInvalidCredentialsError(SupabaseAuthError):
    """Raised when Supabase rejects staff credentials or a token."""


class SupabaseAuthEmailNotConfirmedError(SupabaseAuthError):
    """Raised when the Supabase Auth user email is not yet confirmed."""


class SupabaseAuthAccountDisabledError(SupabaseAuthError):
    """Raised when the Supabase Auth user is banned or disabled."""


class SupabaseAuthUnavailableError(SupabaseAuthError):
    """Raised when Supabase Auth cannot be reached or returns a server error."""


def _get_supabase_url() -> str:
    return str(current_app.config.get("SUPABASE_URL") or "").strip().rstrip("/")


def _get_supabase_anon_key() -> str:
    return str(current_app.config.get("SUPABASE_ANON_KEY") or "").strip()


def _get_supabase_service_role_key() -> str:
    return str(current_app.config.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()


def _get_supabase_jwt_secret() -> str:
    return str(current_app.config.get("SUPABASE_JWT_SECRET") or "").strip()


def _get_supabase_jwt_audience() -> str:
    return str(current_app.config.get("SUPABASE_JWT_AUDIENCE") or "authenticated").strip() or "authenticated"


def is_supabase_auth_configured() -> bool:
    return bool(_get_supabase_url() and _get_supabase_anon_key())


def is_supabase_auth_requested() -> bool:
    return bool(current_app.config.get("SUPABASE_AUTH_ENABLED", False))


def is_supabase_auth_enabled() -> bool:
    return bool(is_supabase_auth_requested() and is_supabase_auth_configured())


def is_supabase_admin_configured() -> bool:
    return bool(_get_supabase_url() and _get_supabase_service_role_key())


def clear_supabase_jwks_cache() -> None:
    """Clear the cached Supabase JWKS keys (useful after key rotation or in tests)."""
    with _JWKS_CACHE_LOCK:
        _JWKS_CACHE.clear()


def _b64url_decode(segment: str) -> bytes:
    if not isinstance(segment, str) or not segment:
        raise ValueError("Empty base64url segment")
    padding = "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _p256_point_add(
    p1: tuple[int, int] | None,
    p2: tuple[int, int] | None,
) -> tuple[int, int] | None:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % _P256_P == 0:
            return None
        if y1 == 0:
            return None
        lam = ((3 * x1 * x1 + _P256_A) * pow(2 * y1, -1, _P256_P)) % _P256_P
    else:
        lam = ((y2 - y1) * pow((x2 - x1) % _P256_P, -1, _P256_P)) % _P256_P
    x3 = (lam * lam - x1 - x2) % _P256_P
    y3 = (lam * (x1 - x3) - y1) % _P256_P
    return (x3, y3)


def _p256_point_mul(k: int, point: tuple[int, int]) -> tuple[int, int] | None:
    k = k % _P256_N
    if k == 0:
        return None
    result: tuple[int, int] | None = None
    addend: tuple[int, int] | None = point
    while k:
        if k & 1:
            result = _p256_point_add(result, addend)
        addend = _p256_point_add(addend, addend)
        k >>= 1
    return result


def _is_valid_p256_public_key(x: int, y: int) -> bool:
    if not (1 <= x < _P256_P and 1 <= y < _P256_P):
        return False
    lhs = (y * y) % _P256_P
    rhs = (pow(x, 3, _P256_P) + _P256_A * x + _P256_B) % _P256_P
    return lhs == rhs


def _verify_es256_jwk_signature(signing_input: bytes, signature: bytes, jwk_dict: dict) -> bool:
    """Verify an ES256 (ECDSA P-256 + SHA-256, IEEE P1363 64-byte) JWS signature."""
    if jwk_dict.get("kty") != "EC" or jwk_dict.get("crv") != "P-256":
        return False
    if len(signature) != 64:
        return False
    try:
        x_bytes = _b64url_decode(str(jwk_dict.get("x") or ""))
        y_bytes = _b64url_decode(str(jwk_dict.get("y") or ""))
    except Exception:
        return False
    if len(x_bytes) > 32 or len(y_bytes) > 32:
        return False
    x = int.from_bytes(x_bytes, "big")
    y = int.from_bytes(y_bytes, "big")
    if not _is_valid_p256_public_key(x, y):
        return False

    r = int.from_bytes(signature[:32], "big")
    s = int.from_bytes(signature[32:], "big")
    if not (1 <= r < _P256_N and 1 <= s < _P256_N):
        return False

    digest = hashlib.sha256(signing_input).digest()
    z = int.from_bytes(digest, "big")
    w = pow(s, -1, _P256_N)
    u1 = (z * w) % _P256_N
    u2 = (r * w) % _P256_N
    point = _p256_point_add(_p256_point_mul(u1, _P256_G), _p256_point_mul(u2, (x, y)))
    if point is None:
        return False
    return (point[0] % _P256_N) == r


def _request_json(
    method: str,
    path: str,
    *,
    payload: dict | None = None,
    bearer_token: str | None = None,
    api_key: str | None = None,
    require_anon_key: bool = True,
    timeout_seconds: float = DEFAULT_SUPABASE_AUTH_TIMEOUT_SECONDS,
    urlopen_fn=None,
) -> tuple[int, dict]:
    base_url = _get_supabase_url()
    resolved_key = (api_key or (_get_supabase_anon_key() if require_anon_key else "")).strip()
    if not base_url or (require_anon_key and not resolved_key):
        raise SupabaseAuthNotConfiguredError(
            "SUPABASE_URL and required Supabase API keys must be configured."
        )

    url = f"{base_url}{path}"
    headers = {"Content-Type": "application/json"}
    if resolved_key:
        headers["apikey"] = resolved_key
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
            "Unable to reach Supabase Auth service."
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


def _fetch_supabase_jwks(*, force_refresh: bool = False, urlopen_fn=None) -> list[dict]:
    base_url = _get_supabase_url()
    if not base_url:
        raise SupabaseAuthNotConfiguredError("SUPABASE_URL must be configured.")

    now = time.monotonic()
    if not force_refresh and urlopen_fn is None:
        with _JWKS_CACHE_LOCK:
            cached = _JWKS_CACHE.get(base_url)
            if cached is not None and cached[0] > now:
                return list(cached[1])

    status, body = _request_json(
        "GET",
        "/auth/v1/.well-known/jwks.json",
        require_anon_key=False,
        urlopen_fn=urlopen_fn,
    )
    if status >= 500 or status == 429:
        raise SupabaseAuthUnavailableError("Unable to retrieve Supabase JWKS.")
    if status != 200 or not isinstance(body.get("keys"), list):
        raise SupabaseAuthUnavailableError("Invalid Supabase JWKS response.")

    keys = [k for k in body["keys"] if isinstance(k, dict)]
    if urlopen_fn is None:
        with _JWKS_CACHE_LOCK:
            _JWKS_CACHE[base_url] = (now + DEFAULT_JWKS_CACHE_TTL_SECONDS, list(keys))
    return keys


def _validate_standard_jwt_claims(claims: dict) -> dict:
    if not isinstance(claims, dict):
        raise SupabaseAuthInvalidCredentialsError("Invalid token payload.")

    base_url = _get_supabase_url()
    expected_iss = f"{base_url}/auth/v1" if base_url else ""
    expected_aud = _get_supabase_jwt_audience()

    iss = str(claims.get("iss") or "").strip().rstrip("/")
    if not expected_iss or iss != expected_iss:
        raise SupabaseAuthInvalidCredentialsError("Token issuer mismatch.")

    raw_aud = claims.get("aud")
    if isinstance(raw_aud, list):
        aud_matches = expected_aud in [str(item).strip() for item in raw_aud]
    else:
        aud_matches = str(raw_aud or "").strip() == expected_aud
    if not aud_matches:
        raise SupabaseAuthInvalidCredentialsError("Token audience mismatch.")

    now = time.time()
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or exp <= (now - DEFAULT_JWT_LEEWAY_SECONDS):
        raise SupabaseAuthInvalidCredentialsError("Authentication token has expired.")

    nbf = claims.get("nbf")
    if nbf is not None and (not isinstance(nbf, (int, float)) or nbf > (now + DEFAULT_JWT_LEEWAY_SECONDS)):
        raise SupabaseAuthInvalidCredentialsError("Authentication token is not active yet.")

    sub = str(claims.get("sub") or "").strip()
    try:
        normalized_sub = str(uuid.UUID(sub))
    except Exception as exc:
        raise SupabaseAuthInvalidCredentialsError("Token subject is not a valid user UUID.") from exc

    verified = dict(claims)
    verified["sub"] = normalized_sub
    if verified.get("email") is not None:
        verified["email"] = str(verified["email"]).strip().lower()
    return verified


def supabase_verify_jwt(token: str, *, urlopen_fn=None) -> dict:
    """Cryptographically verify a Supabase-issued JWT (signature, iss, aud, exp, sub)."""
    cleaned = (token or "").strip()
    parts = cleaned.split(".")
    if len(parts) != 3 or any(not p for p in parts):
        raise SupabaseAuthInvalidCredentialsError("Malformed authentication token.")

    try:
        header = jwt.get_unverified_header(cleaned)
    except Exception as exc:
        raise SupabaseAuthInvalidCredentialsError("Malformed token header.") from exc

    alg = str(header.get("alg") or "").strip()
    if not alg or alg.lower() == "none":
        raise SupabaseAuthInvalidCredentialsError("Unsupported token signature algorithm.")

    if alg == "HS256":
        secret = _get_supabase_jwt_secret()
        if not secret:
            raise SupabaseAuthInvalidCredentialsError(
                "HS256 token verification is not enabled without SUPABASE_JWT_SECRET."
            )
        base_url = _get_supabase_url()
        try:
            claims = jwt.decode(
                cleaned,
                secret,
                algorithms=["HS256"],
                audience=_get_supabase_jwt_audience(),
                issuer=f"{base_url}/auth/v1" if base_url else None,
                leeway=DEFAULT_JWT_LEEWAY_SECONDS,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
        except jwt.PyJWTError as exc:
            raise SupabaseAuthInvalidCredentialsError("Invalid or expired authentication token.") from exc
        return _validate_standard_jwt_claims(claims)

    if alg != "ES256":
        raise SupabaseAuthInvalidCredentialsError(f"Unsupported token algorithm {alg!r}.")

    kid = str(header.get("kid") or "").strip()
    keys = _fetch_supabase_jwks(force_refresh=False, urlopen_fn=urlopen_fn)
    candidates = [k for k in keys if (not kid or str(k.get("kid") or "").strip() == kid)]
    if not candidates and kid:
        keys = _fetch_supabase_jwks(force_refresh=True, urlopen_fn=urlopen_fn)
        candidates = [k for k in keys if str(k.get("kid") or "").strip() == kid]

    if not candidates:
        raise SupabaseAuthInvalidCredentialsError("No matching signing key found for token.")

    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
    try:
        sig_bytes = _b64url_decode(parts[2])
        claims_bytes = _b64url_decode(parts[1])
        claims = json.loads(claims_bytes.decode("utf-8"))
    except Exception as exc:
        raise SupabaseAuthInvalidCredentialsError("Malformed token payload.") from exc

    verified_sig = any(_verify_es256_jwk_signature(signing_input, sig_bytes, jwk) for jwk in candidates)
    if not verified_sig:
        raise SupabaseAuthInvalidCredentialsError("Invalid authentication token signature.")

    return _validate_standard_jwt_claims(claims)


def supabase_password_sign_in_session(
    email: str,
    password: str,
    *,
    urlopen_fn=None,
) -> tuple[dict, str]:
    """Verify staff email/password against Supabase Auth, verify JWT, and return (user, access_token)."""
    status, body = _request_json(
        "POST",
        "/auth/v1/token?grant_type=password",
        payload={"email": email, "password": password},
        urlopen_fn=urlopen_fn,
    )
    if status in (400, 401, 403):
        err_code = str(body.get("error_code") or body.get("error") or "").strip().lower()
        err_msg = str(body.get("msg") or body.get("error_description") or body.get("message") or "").strip().lower()
        if err_code == "email_not_confirmed" or "email not confirmed" in err_msg:
            raise SupabaseAuthEmailNotConfirmedError(
                "Account email is not confirmed. Please confirm your email address or contact an administrator."
            )
        if err_code in ("user_banned", "account_disabled") or "banned" in err_msg:
            raise SupabaseAuthAccountDisabledError(
                "User account is disabled. Please contact an administrator."
            )
        raise SupabaseAuthInvalidCredentialsError("Invalid email or password.")
    if status >= 500 or status == 429:
        raise SupabaseAuthUnavailableError(
            "Authentication service is temporarily unavailable. Please try again."
        )
    user_payload = body.get("user")
    if status != 200 or not isinstance(user_payload, dict):
        raise SupabaseAuthInvalidCredentialsError("Invalid email or password.")

    raw_access_token = str(body.get("access_token") or "").strip()
    if not raw_access_token:
        raise SupabaseAuthInvalidCredentialsError("Authentication response missing access token.")

    verified_claims = supabase_verify_jwt(raw_access_token, urlopen_fn=urlopen_fn)
    body_user_id = str(user_payload.get("id") or "").strip()
    if body_user_id and body_user_id != verified_claims["sub"]:
        raise SupabaseAuthInvalidCredentialsError("Token subject mismatch.")

    result = dict(user_payload)
    result["id"] = verified_claims["sub"]
    result["_verified_claims"] = {
        "sub": verified_claims["sub"],
        "email": verified_claims.get("email"),
        "aal": verified_claims.get("aal"),
        "session_id": verified_claims.get("session_id"),
    }
    return result, raw_access_token


def supabase_password_sign_in(email: str, password: str, *, urlopen_fn=None) -> dict:
    """Verify staff email/password against Supabase Auth and cryptographically verify its JWT."""
    user_payload, _ = supabase_password_sign_in_session(
        email,
        password,
        urlopen_fn=urlopen_fn,
    )
    return user_payload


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


def _require_admin_service_role_key() -> str:
    service_key = _get_supabase_service_role_key()
    if not _get_supabase_url() or not service_key:
        raise SupabaseAuthNotConfiguredError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured for admin operations."
        )
    return service_key


def supabase_admin_create_user(
    email: str,
    password: str,
    *,
    full_name: str | None = None,
    email_confirm: bool = True,
    urlopen_fn=None,
) -> dict:
    """Create a staff user in Supabase Auth using server-side service role credentials."""
    service_key = _require_admin_service_role_key()
    payload: dict = {
        "email": email.strip().lower(),
        "password": password,
        "email_confirm": bool(email_confirm),
    }
    if full_name and full_name.strip():
        payload["user_metadata"] = {"full_name": full_name.strip()}

    status, body = _request_json(
        "POST",
        "/auth/v1/admin/users",
        payload=payload,
        api_key=service_key,
        bearer_token=service_key,
        require_anon_key=False,
        urlopen_fn=urlopen_fn,
    )
    if status in (400, 409, 422):
        msg = body.get("msg") or body.get("message") or "Unable to create Supabase Auth user."
        raise SupabaseAuthInvalidCredentialsError(str(msg))
    if status >= 500 or status == 429 or status not in (200, 201):
        raise SupabaseAuthUnavailableError(
            "Authentication service is temporarily unavailable while creating staff account."
        )
    return body


def supabase_admin_update_user_password(
    supabase_user_id: str,
    new_password: str,
    *,
    urlopen_fn=None,
) -> dict:
    """Reset a staff user's password via Supabase Auth Admin API without retrieving old password."""
    service_key = _require_admin_service_role_key()
    cleaned_id = str(supabase_user_id or "").strip()
    if not cleaned_id:
        raise SupabaseAuthInvalidCredentialsError("Missing Supabase user ID.")

    status, body = _request_json(
        "PUT",
        f"/auth/v1/admin/users/{urllib.parse.quote(cleaned_id, safe='')}",
        payload={"password": new_password},
        api_key=service_key,
        bearer_token=service_key,
        require_anon_key=False,
        urlopen_fn=urlopen_fn,
    )
    if status in (400, 404, 422):
        msg = body.get("msg") or body.get("message") or "Unable to update Supabase Auth user password."
        raise SupabaseAuthInvalidCredentialsError(str(msg))
    if status >= 500 or status == 429 or status != 200:
        raise SupabaseAuthUnavailableError(
            "Authentication service is temporarily unavailable while resetting staff password."
        )
    return body


def supabase_admin_update_user_status(
    supabase_user_id: str,
    *,
    is_active: bool,
    urlopen_fn=None,
) -> dict:
    """Ban or unban a user in Supabase Auth when staff status toggles."""
    service_key = _require_admin_service_role_key()
    cleaned_id = str(supabase_user_id or "").strip()
    if not cleaned_id:
        raise SupabaseAuthInvalidCredentialsError("Missing Supabase user ID.")

    payload = {"ban_duration": "none" if is_active else "876000h"}
    status, body = _request_json(
        "PUT",
        f"/auth/v1/admin/users/{urllib.parse.quote(cleaned_id, safe='')}",
        payload=payload,
        api_key=service_key,
        bearer_token=service_key,
        require_anon_key=False,
        urlopen_fn=urlopen_fn,
    )
    if status >= 500 or status == 429:
        raise SupabaseAuthUnavailableError(
            "Authentication service is temporarily unavailable while updating user status."
        )
    if status != 200:
        raise SupabaseAuthInvalidCredentialsError("Unable to update user status in Supabase Auth.")
    return body


def supabase_admin_revoke_user_sessions(
    supabase_user_id: str,
    *,
    urlopen_fn=None,
) -> None:
    """Invalidate active Supabase Auth sessions for a user via Admin logout endpoint."""
    service_key = _require_admin_service_role_key()
    cleaned_id = str(supabase_user_id or "").strip()
    if not cleaned_id:
        return
    status, _body = _request_json(
        "POST",
        f"/auth/v1/admin/users/{urllib.parse.quote(cleaned_id, safe='')}/logout?scope=global",
        api_key=service_key,
        bearer_token=service_key,
        require_anon_key=False,
        urlopen_fn=urlopen_fn,
    )
    if status >= 500 or status == 429:
        raise SupabaseAuthUnavailableError(
            "Authentication service is temporarily unavailable while revoking sessions."
        )
