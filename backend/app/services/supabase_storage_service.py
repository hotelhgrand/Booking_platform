"""Server-side Supabase Storage HTTP client for HotelHGrand media and private receipts."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from flask import current_app

DEFAULT_MEDIA_BUCKET = "hotel-media"
DEFAULT_RECEIPTS_BUCKET = "expense-receipts"
DEFAULT_STORAGE_TIMEOUT_SECONDS = 20.0


class SupabaseStorageError(RuntimeError):
    """Raised when a Supabase Storage API operation fails."""


class SupabaseStorageNotConfiguredError(SupabaseStorageError):
    """Raised when Supabase URL or service-role key is missing."""


def get_supabase_url() -> str:
    return str(current_app.config.get("SUPABASE_URL") or "").strip().rstrip("/")


def get_supabase_service_role_key() -> str:
    return str(current_app.config.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()


def get_media_bucket_name() -> str:
    raw = str(current_app.config.get("SUPABASE_MEDIA_BUCKET") or "").strip()
    return raw or DEFAULT_MEDIA_BUCKET


def get_receipts_bucket_name() -> str:
    raw = str(current_app.config.get("SUPABASE_RECEIPTS_BUCKET") or "").strip()
    return raw or DEFAULT_RECEIPTS_BUCKET


def is_supabase_storage_configured() -> bool:
    return bool(get_supabase_url() and get_supabase_service_role_key())


def _encode_object_path(object_path: str) -> str:
    cleaned = str(object_path or "").strip().lstrip("/")
    if not cleaned or ".." in cleaned.split("/"):
        raise ValueError("Invalid Supabase Storage object path.")
    return "/".join(urllib.parse.quote(seg, safe="") for seg in cleaned.split("/"))


def build_public_storage_url(bucket: str, object_path: str) -> str:
    base = get_supabase_url()
    if not base:
        return ""
    encoded_bucket = urllib.parse.quote(str(bucket).strip(), safe="")
    encoded_path = _encode_object_path(object_path)
    return f"{base}/storage/v1/object/public/{encoded_bucket}/{encoded_path}"


def _auth_headers() -> dict[str, str]:
    service_key = get_supabase_service_role_key()
    if not service_key or not get_supabase_url():
        raise SupabaseStorageNotConfiguredError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured on the server."
        )
    return {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
    }


def upload_storage_object(
    bucket: str,
    object_path: str,
    raw_bytes: bytes,
    content_type: str,
    *,
    upsert: bool = False,
    cache_control: str = "public, max-age=31536000",
    public: bool = True,
) -> dict[str, Any]:
    """Upload bytes to Supabase Storage server-side using the service-role key."""
    custom_handler = current_app.config.get("SUPABASE_STORAGE_UPLOAD_HANDLER")
    if callable(custom_handler):
        result = custom_handler(
            bucket=bucket,
            object_path=object_path,
            raw_bytes=raw_bytes,
            content_type=content_type,
            upsert=upsert,
            cache_control=cache_control,
            public=public,
        )
        return dict(result or {"bucket": bucket, "storage_key": object_path})

    headers = _auth_headers()
    base = get_supabase_url()
    encoded_bucket = urllib.parse.quote(str(bucket).strip(), safe="")
    encoded_path = _encode_object_path(object_path)
    url = f"{base}/storage/v1/object/{encoded_bucket}/{encoded_path}"

    req = urllib.request.Request(
        url,
        data=raw_bytes,
        headers={
            **headers,
            "Content-Type": (content_type or "application/octet-stream").strip(),
            "Cache-Control": cache_control,
            "x-upsert": "true" if upsert else "false",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=DEFAULT_STORAGE_TIMEOUT_SECONDS) as resp:
            body_raw = resp.read().decode("utf-8", "ignore")
            parsed = json.loads(body_raw) if body_raw.strip() else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")[:240]
        raise SupabaseStorageError(
            f"Supabase Storage upload failed (HTTP {exc.code}): {detail}"
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SupabaseStorageError(
            f"Unable to reach Supabase Storage service: {exc.__class__.__name__}"
        ) from exc

    public_url = build_public_storage_url(bucket, object_path) if public else None
    return {
        "bucket": bucket,
        "storage_key": object_path,
        "secure_url": public_url,
        "key": parsed.get("Key") if isinstance(parsed, dict) else None,
        "size_bytes": len(raw_bytes),
    }


def download_storage_object(bucket: str, object_path: str) -> bytes:
    """Download private or public object bytes from Supabase Storage using server credentials."""
    custom_handler = current_app.config.get("SUPABASE_STORAGE_DOWNLOAD_HANDLER")
    if callable(custom_handler):
        data = custom_handler(bucket=bucket, object_path=object_path)
        if not isinstance(data, (bytes, bytearray)):
            raise SupabaseStorageError("Download handler returned invalid data.")
        return bytes(data)

    headers = _auth_headers()
    base = get_supabase_url()
    encoded_bucket = urllib.parse.quote(str(bucket).strip(), safe="")
    encoded_path = _encode_object_path(object_path)
    url = f"{base}/storage/v1/object/{encoded_bucket}/{encoded_path}"

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=DEFAULT_STORAGE_TIMEOUT_SECONDS) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise SupabaseStorageError(
            f"Supabase Storage download failed (HTTP {exc.code})."
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SupabaseStorageError(
            f"Unable to download from Supabase Storage: {exc.__class__.__name__}"
        ) from exc


def create_signed_storage_url(
    bucket: str,
    object_path: str,
    *,
    expires_in: int = 120,
) -> str:
    """Generate a short-lived signed URL for a private Supabase Storage object."""
    headers = _auth_headers()
    base = get_supabase_url()
    encoded_bucket = urllib.parse.quote(str(bucket).strip(), safe="")
    encoded_path = _encode_object_path(object_path)
    url = f"{base}/storage/v1/object/sign/{encoded_bucket}/{encoded_path}"

    req = urllib.request.Request(
        url,
        data=json.dumps({"expiresIn": max(1, int(expires_in))}).encode("utf-8"),
        headers={**headers, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=DEFAULT_STORAGE_TIMEOUT_SECONDS) as resp:
            payload = json.loads(resp.read().decode("utf-8") or "{}")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SupabaseStorageError(
            f"Unable to create signed URL in Supabase Storage: {exc.__class__.__name__}"
        ) from exc

    signed_part = str(payload.get("signedURL") or payload.get("signedUrl") or "").strip()
    if not signed_part:
        raise SupabaseStorageError("Supabase Storage did not return a signedURL.")
    if signed_part.startswith("https://") or signed_part.startswith("http://"):
        return signed_part
    if signed_part.startswith("/storage/v1"):
        return f"{base}{signed_part}"
    if signed_part.startswith("/"):
        return f"{base}/storage/v1{signed_part}"
    return f"{base}/storage/v1/{signed_part}"


def delete_storage_object(bucket: str, object_path: str) -> bool:
    """Delete an object from Supabase Storage safely (treats missing object as already deleted)."""
    custom_handler = current_app.config.get("SUPABASE_STORAGE_DELETE_HANDLER")
    if callable(custom_handler):
        try:
            custom_handler(bucket=bucket, object_path=object_path)
            return True
        except Exception as exc:
            current_app.logger.warning(
                "Custom Supabase Storage delete handler failed: %s",
                exc.__class__.__name__,
            )
            return False

    try:
        headers = _auth_headers()
    except SupabaseStorageNotConfiguredError:
        return False

    base = get_supabase_url()
    encoded_bucket = urllib.parse.quote(str(bucket).strip(), safe="")
    try:
        encoded_path = _encode_object_path(object_path)
    except ValueError:
        return False

    url = f"{base}/storage/v1/object/{encoded_bucket}/{encoded_path}"
    req = urllib.request.Request(url, headers=headers, method="DELETE")
    try:
        with urllib.request.urlopen(req, timeout=DEFAULT_STORAGE_TIMEOUT_SECONDS):
            return True
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return True
        current_app.logger.warning("Supabase Storage delete failed (HTTP %s)", exc.code)
        return False
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        current_app.logger.warning("Supabase Storage delete error: %s", exc.__class__.__name__)
        return False
