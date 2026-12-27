"""Centralized dynamic Cloudinary configuration service backed by Supabase Vault."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
import threading
import time
from typing import Any
from uuid import UUID

from flask import current_app
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models.base import utcnow
from app.models.owner_admin import CloudinarySettingsRecord

DEFAULT_CLOUDINARY_CACHE_TTL_SECONDS = 30.0
CLOUDINARY_VAULT_SECRET_NAME = "hotelhgrand_cloudinary_api_secret"
CLOUDINARY_VAULT_SECRET_DESCRIPTION = (
    "HotelHGrand Cloudinary API secret managed via Owner Settings"
)

_SAFE_CLOUD_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,120}$")
_SAFE_API_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{4,120}$")
_EXT_CACHE_KEY = "cloudinary_config_state"


class CloudinaryConfigurationValidationError(ValueError):
    """Raised when Owner-supplied Cloudinary settings are syntactically invalid."""


class CloudinaryVaultError(RuntimeError):
    """Raised when Supabase Vault cannot store or retrieve the Cloudinary secret."""


class CloudinaryConnectionError(RuntimeError):
    """Raised when live Cloudinary credential verification fails."""


class CloudinaryConfigurationError(RuntimeError):
    """Raised when an active Supabase Cloudinary configuration is invalid or unreadable."""


@dataclass(frozen=True)
class CloudinaryRuntimeConfig:
    """Resolved Cloudinary configuration snapshot for backend media and receipt services."""

    configured: bool
    partially_configured: bool
    source: str
    cloud_name: str
    api_key: str
    api_secret: str
    error: str | None = None
    last_tested_at: str | None = None
    last_test_status: str = "untested"
    last_test_error: str | None = None
    updated_at: str | None = None


@dataclass
class _CachedVaultSnapshot:
    expires_at: float
    has_db_record: bool
    is_active: bool
    cloud_name: str
    api_key: str
    api_secret: str
    vault_secret_id: str
    last_tested_at: str | None
    last_test_status: str
    last_test_error: str | None
    updated_at: str | None


class _AppCloudinaryState:
    """Thread-safe per-Flask-app cache and write lock for Cloudinary settings."""

    def __init__(self) -> None:
        self.cache_lock = threading.RLock()
        self.write_lock = threading.RLock()
        self.snapshot: _CachedVaultSnapshot | None = None


def _get_app_state(app=None) -> _AppCloudinaryState:
    target_app = app or current_app._get_current_object()
    state = target_app.extensions.get(_EXT_CACHE_KEY)
    if state is None:
        state = _AppCloudinaryState()
        target_app.extensions[_EXT_CACHE_KEY] = state
    return state


def invalidate_cloudinary_config_cache(app=None) -> None:
    """Clear the cached Cloudinary configuration immediately so changes take effect live."""
    try:
        state = _get_app_state(app)
    except RuntimeError:
        return
    with state.cache_lock:
        state.snapshot = None


def _get_cache_ttl_seconds() -> float:
    raw = current_app.config.get(
        "CLOUDINARY_CONFIG_CACHE_TTL_SECONDS",
        DEFAULT_CLOUDINARY_CACHE_TTL_SECONDS,
    )
    try:
        parsed = float(raw)
        return max(0.0, parsed)
    except (TypeError, ValueError):
        return DEFAULT_CLOUDINARY_CACHE_TTL_SECONDS


def _format_iso_dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _sanitize_error_message(message: object, *, secret: str | None = None) -> str:
    cleaned = str(message or "").strip()
    if secret:
        cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = re.sub(r"[\r\n\x00]+", " ", cleaned).strip()
    if not cleaned:
        return "Cloudinary credential verification failed."
    return cleaned[:300]


def _normalize_uuid(value: object) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return str(UUID(raw))
    except (ValueError, TypeError, AttributeError):
        return None


def _read_env_fallback_credentials() -> dict[str, str]:
    return {
        "cloud_name": str(current_app.config.get("CLOUDINARY_CLOUD_NAME") or "").strip(),
        "api_key": str(current_app.config.get("CLOUDINARY_API_KEY") or "").strip(),
        "api_secret": str(current_app.config.get("CLOUDINARY_API_SECRET") or "").strip(),
    }


def _assert_postgres_vault_available() -> None:
    dialect = db.engine.dialect.name
    if dialect != "postgresql":
        raise CloudinaryVaultError(
            "Supabase Vault storage requires a PostgreSQL database connection."
        )
    has_ext = db.session.execute(
        text(
            "SELECT EXISTS ("
            "  SELECT 1 FROM pg_extension WHERE extname = 'supabase_vault'"
            ")"
        )
    ).scalar_one()
    if not has_ext:
        raise CloudinaryVaultError(
            "The supabase_vault extension is not enabled in this PostgreSQL database."
        )


def store_cloudinary_secret_in_vault(
    api_secret: str,
    *,
    existing_secret_id: str | None = None,
) -> str:
    """Create or update the Cloudinary API secret inside Supabase Vault without storing plaintext."""
    cleaned_secret = str(api_secret or "").strip()
    if not cleaned_secret:
        raise CloudinaryConfigurationValidationError("Cloudinary API secret is required.")

    _assert_postgres_vault_available()

    try:
        normalized_existing = _normalize_uuid(existing_secret_id)
        if normalized_existing is None:
            found_id = db.session.execute(
                text("SELECT id::text FROM vault.secrets WHERE name = :name LIMIT 1"),
                {"name": CLOUDINARY_VAULT_SECRET_NAME},
            ).scalar_one_or_none()
            normalized_existing = _normalize_uuid(found_id)

        if normalized_existing is not None:
            db.session.execute(
                text(
                    "SELECT vault.update_secret("
                    "  CAST(:secret_id AS uuid), "
                    "  :new_secret, "
                    "  :new_name, "
                    "  :new_description"
                    ")"
                ),
                {
                    "secret_id": normalized_existing,
                    "new_secret": cleaned_secret,
                    "new_name": CLOUDINARY_VAULT_SECRET_NAME,
                    "new_description": CLOUDINARY_VAULT_SECRET_DESCRIPTION,
                },
            )
            return normalized_existing

        created_id = db.session.execute(
            text(
                "SELECT vault.create_secret(:new_secret, :new_name, :new_description)::text"
            ),
            {
                "new_secret": cleaned_secret,
                "new_name": CLOUDINARY_VAULT_SECRET_NAME,
                "new_description": CLOUDINARY_VAULT_SECRET_DESCRIPTION,
            },
        ).scalar_one()
        normalized_created = _normalize_uuid(created_id)
        if not normalized_created:
            raise CloudinaryVaultError("Supabase Vault did not return a valid secret ID.")
        return normalized_created
    except CloudinaryVaultError:
        raise
    except SQLAlchemyError as exc:
        current_app.logger.warning(
            "Failed storing Cloudinary secret in Supabase Vault: %s",
            exc.__class__.__name__,
        )
        raise CloudinaryVaultError(
            "Unable to store Cloudinary API secret in Supabase Vault."
        ) from exc


def read_cloudinary_secret_from_vault(secret_id: str) -> str:
    """Read the decrypted Cloudinary API secret from Supabase Vault by secret UUID."""
    normalized_id = _normalize_uuid(secret_id)
    if not normalized_id:
        raise CloudinaryVaultError("Saved Supabase Vault secret reference is invalid.")

    _assert_postgres_vault_available()

    try:
        decrypted = db.session.execute(
            text(
                "SELECT decrypted_secret "
                "FROM vault.decrypted_secrets "
                "WHERE id = CAST(:secret_id AS uuid) "
                "LIMIT 1"
            ),
            {"secret_id": normalized_id},
        ).scalar_one_or_none()
    except SQLAlchemyError as exc:
        current_app.logger.warning(
            "Failed reading Cloudinary secret from Supabase Vault: %s",
            exc.__class__.__name__,
        )
        raise CloudinaryVaultError(
            "Unable to retrieve Cloudinary API secret from Supabase Vault."
        ) from exc

    cleaned = str(decrypted or "").strip()
    if not cleaned:
        raise CloudinaryVaultError(
            "Saved Cloudinary API secret is missing or empty in Supabase Vault."
        )
    return cleaned


def verify_cloudinary_credentials(
    cloud_name: str,
    api_key: str,
    api_secret: str,
) -> dict[str, Any]:
    """Verify Cloudinary credentials against the Cloudinary Admin ping endpoint."""
    custom_validator = current_app.config.get("CLOUDINARY_VALIDATE_HANDLER")
    if callable(custom_validator):
        result = custom_validator(
            cloud_name=cloud_name,
            api_key=api_key,
            api_secret=api_secret,
        )
        return dict(result or {"status": "ok"})

    try:
        import cloudinary.api

        response = cloudinary.api.ping(
            cloud_name=cloud_name,
            api_key=api_key,
            api_secret=api_secret,
            timeout=10,
        )
        status_value = str((response or {}).get("status") or "").strip().lower()
        if status_value and status_value != "ok":
            raise CloudinaryConnectionError(
                f"Cloudinary health check returned status '{status_value}'."
            )
        return {"status": status_value or "ok"}
    except CloudinaryConnectionError:
        raise
    except Exception as exc:
        safe_msg = _sanitize_error_message(str(exc), secret=api_secret)
        lowered = safe_msg.lower()
        if "401" in lowered or "unauthorized" in lowered or "invalid" in lowered or "must supply" in lowered:
            raise CloudinaryConnectionError(
                "Cloudinary rejected the provided Cloud Name, API Key, or API Secret."
            ) from exc
        if "404" in lowered or "cloud_name" in lowered or "not found" in lowered:
            raise CloudinaryConnectionError(
                "Cloudinary could not verify the provided Cloud Name."
            ) from exc
        raise CloudinaryConnectionError(
            f"Unable to verify Cloudinary connection: {safe_msg}"
        ) from exc


def _load_db_record_uncached() -> CloudinarySettingsRecord | None:
    try:
        return db.session.execute(
            db.select(CloudinarySettingsRecord)
            .order_by(CloudinarySettingsRecord.id.asc())
            .limit(1)
        ).scalar_one_or_none()
    except SQLAlchemyError:
        # In stripped-down unit tests that create an empty in-memory DB without migrations,
        # avoid masking real errors outside TESTING.
        if current_app.config.get("TESTING"):
            db.session.rollback()
            return None
        raise


def _resolve_db_snapshot(*, force_refresh: bool = False) -> _CachedVaultSnapshot:
    state = _get_app_state()
    ttl = _get_cache_ttl_seconds()
    now_mono = time.monotonic()

    if not force_refresh and ttl > 0:
        with state.cache_lock:
            cached = state.snapshot
            if cached is not None and now_mono < cached.expires_at:
                return cached

    with state.cache_lock:
        if not force_refresh and ttl > 0:
            cached = state.snapshot
            if cached is not None and time.monotonic() < cached.expires_at:
                return cached

        record = _load_db_record_uncached()
        if record is None:
            snapshot = _CachedVaultSnapshot(
                expires_at=time.monotonic() + ttl,
                has_db_record=False,
                is_active=False,
                cloud_name="",
                api_key="",
                api_secret="",
                vault_secret_id="",
                last_tested_at=None,
                last_test_status="untested",
                last_test_error=None,
                updated_at=None,
            )
            if ttl > 0:
                state.snapshot = snapshot
            return snapshot

        cloud_name = str(record.cloud_name or "").strip()
        api_key = str(record.api_key or "").strip()
        vault_secret_id = str(record.vault_secret_id or "").strip()

        # Do NOT cache broken/inactive states permanently so recovery is immediate.
        if not record.is_active:
            raise CloudinaryConfigurationError(
                "Saved Supabase Cloudinary configuration is inactive."
            )
        if not cloud_name or not api_key or not vault_secret_id:
            raise CloudinaryConfigurationError(
                "Saved Supabase Cloudinary configuration is incomplete."
            )

        api_secret = read_cloudinary_secret_from_vault(vault_secret_id)
        snapshot = _CachedVaultSnapshot(
            expires_at=time.monotonic() + ttl,
            has_db_record=True,
            is_active=True,
            cloud_name=cloud_name,
            api_key=api_key,
            api_secret=api_secret,
            vault_secret_id=vault_secret_id,
            last_tested_at=_format_iso_dt(record.last_tested_at),
            last_test_status=str(record.last_test_status or "untested"),
            last_test_error=record.last_test_error,
            updated_at=_format_iso_dt(record.updated_at),
        )
        if ttl > 0:
            state.snapshot = snapshot
        return snapshot


def resolve_cloudinary_runtime_config(
    *,
    force_refresh: bool = False,
) -> CloudinaryRuntimeConfig:
    """Resolve active Cloudinary settings (Supabase Vault first, .env only if no DB config exists)."""
    try:
        db_snap = _resolve_db_snapshot(force_refresh=force_refresh)
    except (CloudinaryVaultError, CloudinaryConfigurationError) as exc:
        # Saved Supabase config exists and is invalid/unreadable: do NOT silently fall back to .env.
        record = None
        try:
            record = _load_db_record_uncached()
        except SQLAlchemyError:
            record = None
        return CloudinaryRuntimeConfig(
            configured=False,
            partially_configured=False,
            source="supabase_vault_error",
            cloud_name=str(getattr(record, "cloud_name", "") or "").strip(),
            api_key=str(getattr(record, "api_key", "") or "").strip(),
            api_secret="",
            error=str(exc),
            last_tested_at=_format_iso_dt(getattr(record, "last_tested_at", None)),
            last_test_status=str(getattr(record, "last_test_status", "failed") or "failed"),
            last_test_error=getattr(record, "last_test_error", None) or str(exc),
            updated_at=_format_iso_dt(getattr(record, "updated_at", None)),
        )

    if db_snap.has_db_record:
        return CloudinaryRuntimeConfig(
            configured=True,
            partially_configured=False,
            source="supabase_vault",
            cloud_name=db_snap.cloud_name,
            api_key=db_snap.api_key,
            api_secret=db_snap.api_secret,
            error=None,
            last_tested_at=db_snap.last_tested_at,
            last_test_status=db_snap.last_test_status,
            last_test_error=db_snap.last_test_error,
            updated_at=db_snap.updated_at,
        )

    env_creds = _read_env_fallback_credentials()
    has_any = any(env_creds.values())
    has_all = all(env_creds.values())
    return CloudinaryRuntimeConfig(
        configured=has_all,
        partially_configured=has_any and not has_all,
        source=(
            "environment"
            if has_all
            else ("environment_partial" if has_any else "unconfigured")
        ),
        cloud_name=env_creds["cloud_name"],
        api_key=env_creds["api_key"],
        api_secret=env_creds["api_secret"],
        error=(
            "Environment Cloudinary credentials are incomplete."
            if (has_any and not has_all)
            else None
        ),
        last_tested_at=None,
        last_test_status="untested",
        last_test_error=None,
        updated_at=None,
    )


def get_cloudinary_credentials(*, force_refresh: bool = False) -> dict[str, str]:
    """Return active Cloudinary credentials or raise if active Supabase configuration is broken."""
    cfg = resolve_cloudinary_runtime_config(force_refresh=force_refresh)
    if cfg.source == "supabase_vault_error":
        raise CloudinaryConfigurationError(
            cfg.error or "Saved Supabase Cloudinary configuration is invalid."
        )
    if not cfg.configured:
        return {"cloud_name": "", "api_key": "", "api_secret": ""}
    return {
        "cloud_name": cfg.cloud_name,
        "api_key": cfg.api_key,
        "api_secret": cfg.api_secret,
    }


def is_cloudinary_configured(*, force_refresh: bool = False) -> bool:
    cfg = resolve_cloudinary_runtime_config(force_refresh=force_refresh)
    return cfg.configured


def get_safe_cloudinary_status(*, force_refresh: bool = False) -> dict[str, Any]:
    """Return non-secret Cloudinary settings metadata for Owner UI (never returns api_secret)."""
    cfg = resolve_cloudinary_runtime_config(force_refresh=force_refresh)
    return {
        "configured": cfg.configured,
        "partially_configured": cfg.partially_configured,
        "source": cfg.source,
        "cloud_name": cfg.cloud_name,
        "api_key": cfg.api_key,
        "api_secret_configured": bool(cfg.api_secret) or cfg.source == "supabase_vault",
        "vault_backed": cfg.source in {"supabase_vault", "supabase_vault_error"},
        "error": cfg.error,
        "last_tested_at": cfg.last_tested_at,
        "last_test_status": cfg.last_test_status,
        "last_test_error": cfg.last_test_error,
        "updated_at": cfg.updated_at,
    }


def _validate_cloudinary_fields(
    payload: dict[str, Any],
    *,
    existing_record: CloudinarySettingsRecord | None,
) -> tuple[str, str, str]:
    if not isinstance(payload, dict):
        raise CloudinaryConfigurationValidationError("Cloudinary payload must be a JSON object.")

    raw_cloud_name = payload.get("cloud_name")
    if not isinstance(raw_cloud_name, str) or not raw_cloud_name.strip():
        raise CloudinaryConfigurationValidationError("Cloudinary Cloud Name is required.")
    cloud_name = raw_cloud_name.strip()
    if any(ch in cloud_name for ch in ("\r", "\n", "\x00")) or not _SAFE_CLOUD_NAME_RE.fullmatch(
        cloud_name
    ):
        raise CloudinaryConfigurationValidationError(
            "Cloud Name may only contain letters, numbers, hyphens, and underscores."
        )

    raw_api_key = payload.get("api_key")
    if not isinstance(raw_api_key, str) or not raw_api_key.strip():
        raise CloudinaryConfigurationValidationError("Cloudinary API Key is required.")
    api_key = raw_api_key.strip()
    if any(ch in api_key for ch in ("\r", "\n", "\x00")) or not _SAFE_API_KEY_RE.fullmatch(
        api_key
    ):
        raise CloudinaryConfigurationValidationError(
            "API Key must contain 4–120 valid alphanumeric, hyphen, or underscore characters."
        )

    raw_secret = payload.get("api_secret")
    if raw_secret is not None and not isinstance(raw_secret, str):
        raise CloudinaryConfigurationValidationError("Cloudinary API Secret must be a string.")
    provided_secret = str(raw_secret or "").strip()
    if provided_secret and any(ch in provided_secret for ch in ("\r", "\n", "\x00")):
        raise CloudinaryConfigurationValidationError(
            "Cloudinary API Secret contains invalid control characters."
        )

    if provided_secret:
        effective_secret = provided_secret
    elif existing_record is not None:
        effective_secret = read_cloudinary_secret_from_vault(existing_record.vault_secret_id)
    else:
        env_creds = _read_env_fallback_credentials()
        if env_creds["api_secret"]:
            effective_secret = env_creds["api_secret"]
        else:
            raise CloudinaryConfigurationValidationError(
                "Cloudinary API Secret is required for initial configuration."
            )

    return cloud_name, api_key, effective_secret


def validate_and_save_cloudinary_settings(
    payload: dict[str, Any],
    *,
    actor_user_id: int | None = None,
) -> dict[str, Any]:
    """Validate new Cloudinary credentials live, store secret in Supabase Vault, and activate."""
    state = _get_app_state()
    with state.write_lock:
        existing_record = db.session.execute(
            db.select(CloudinarySettingsRecord)
            .order_by(CloudinarySettingsRecord.id.asc())
            .limit(1)
            .with_for_update()
        ).scalar_one_or_none()

        cloud_name, api_key, effective_secret = _validate_cloudinary_fields(
            payload,
            existing_record=existing_record,
        )

        # Validate live BEFORE mutating Vault or DB so failed updates preserve working config.
        verify_cloudinary_credentials(cloud_name, api_key, effective_secret)

        existing_vault_id = (
            existing_record.vault_secret_id if existing_record is not None else None
        )
        vault_secret_id = store_cloudinary_secret_in_vault(
            effective_secret,
            existing_secret_id=existing_vault_id,
        )

        now = utcnow()
        if existing_record is None:
            record = CloudinarySettingsRecord(
                cloud_name=cloud_name,
                api_key=api_key,
                vault_secret_id=vault_secret_id,
                is_active=True,
                last_tested_at=now,
                last_test_status="verified",
                last_test_error=None,
                updated_by_user_id=actor_user_id,
            )
            db.session.add(record)
        else:
            existing_record.cloud_name = cloud_name
            existing_record.api_key = api_key
            existing_record.vault_secret_id = vault_secret_id
            existing_record.is_active = True
            existing_record.last_tested_at = now
            existing_record.last_test_status = "verified"
            existing_record.last_test_error = None
            existing_record.updated_by_user_id = actor_user_id

        db.session.commit()
        invalidate_cloudinary_config_cache()
        return get_safe_cloudinary_status(force_refresh=True)


def test_cloudinary_settings(
    payload: dict[str, Any] | None = None,
    *,
    actor_user_id: int | None = None,
) -> dict[str, Any]:
    """Verify draft or saved Cloudinary credentials without clobbering active config on failure."""
    del actor_user_id  # Reserved for caller audit trail symmetry.
    data = payload if isinstance(payload, dict) else {}
    existing_record = db.session.execute(
        db.select(CloudinarySettingsRecord)
        .order_by(CloudinarySettingsRecord.id.asc())
        .limit(1)
    ).scalar_one_or_none()

    has_draft_fields = any(
        key in data and str(data.get(key) or "").strip()
        for key in ("cloud_name", "api_key", "api_secret")
    )

    if has_draft_fields:
        cloud_name, api_key, effective_secret = _validate_cloudinary_fields(
            data,
            existing_record=existing_record,
        )
        matches_saved_record = (
            existing_record is not None
            and cloud_name == str(existing_record.cloud_name or "").strip()
            and api_key == str(existing_record.api_key or "").strip()
            and not str(data.get("api_secret") or "").strip()
        )
        try:
            ping_res = verify_cloudinary_credentials(cloud_name, api_key, effective_secret)
        except CloudinaryConnectionError as exc:
            if matches_saved_record and existing_record is not None:
                existing_record.last_tested_at = utcnow()
                existing_record.last_test_status = "failed"
                existing_record.last_test_error = _sanitize_error_message(
                    str(exc), secret=effective_secret
                )
                db.session.commit()
                invalidate_cloudinary_config_cache()
            raise

        if matches_saved_record and existing_record is not None:
            existing_record.last_tested_at = utcnow()
            existing_record.last_test_status = "verified"
            existing_record.last_test_error = None
            db.session.commit()
            invalidate_cloudinary_config_cache()

        return {
            "cloud_name": cloud_name,
            "status": str(ping_res.get("status") or "ok"),
            "source": "saved_check" if matches_saved_record else "draft_input",
        }

    # No draft fields provided: test active runtime configuration directly.
    cfg = resolve_cloudinary_runtime_config(force_refresh=True)
    if cfg.source == "supabase_vault_error":
        raise CloudinaryVaultError(
            cfg.error or "Saved Supabase Cloudinary configuration is invalid."
        )
    if not cfg.configured:
        raise CloudinaryConfigurationValidationError(
            "Cloudinary credentials are not configured yet."
        )

    try:
        ping_res = verify_cloudinary_credentials(
            cfg.cloud_name, cfg.api_key, cfg.api_secret
        )
    except CloudinaryConnectionError as exc:
        if existing_record is not None:
            existing_record.last_tested_at = utcnow()
            existing_record.last_test_status = "failed"
            existing_record.last_test_error = _sanitize_error_message(
                str(exc), secret=cfg.api_secret
            )
            db.session.commit()
            invalidate_cloudinary_config_cache()
        raise

    if existing_record is not None:
        existing_record.last_tested_at = utcnow()
        existing_record.last_test_status = "verified"
        existing_record.last_test_error = None
        db.session.commit()
        invalidate_cloudinary_config_cache()

    return {
        "cloud_name": cfg.cloud_name,
        "status": str(ping_res.get("status") or "ok"),
        "source": cfg.source,
    }
