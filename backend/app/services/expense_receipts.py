import io
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from flask import current_app
from werkzeug.utils import secure_filename

from app.services.cloudinary_config_service import (
    CloudinaryConfigurationError,
    get_cloudinary_credentials,
    resolve_cloudinary_runtime_config,
)

DEFAULT_MAX_RECEIPT_BYTES = 5 * 1024 * 1024  # 5 MiB

ALLOWED_RECEIPT_EXTENSIONS: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

_STORAGE_KEY_RE = re.compile(r"^[a-f0-9]{32}\.(pdf|png|jpg|jpeg|webp)$")
_CLOUDINARY_KEY_PREFIX = "cld:"
_CLOUDINARY_KEY_RE = re.compile(r"^cld:[a-f0-9]{32}\.(pdf|png|jpg|jpeg|webp)$")
_CLOUDINARY_RECEIPT_FOLDER = "hotelhgrand/expense_receipts"


def _is_cloudinary_configured() -> bool:
    return resolve_cloudinary_runtime_config().configured


def _should_use_cloudinary_receipts() -> bool:
    mode = str(current_app.config.get("EXPENSE_RECEIPT_STORAGE") or "").strip().lower()
    if mode == "local":
        return False
    if mode == "cloudinary":
        return True
    # Auto-use Cloudinary on stateless serverless runtimes when credentials are configured
    # (or when an active Supabase Cloudinary config exists and needs to report an explicit error).
    if os.getenv("VERCEL") or os.getenv("SERVERLESS"):
        cfg = resolve_cloudinary_runtime_config()
        if cfg.configured or cfg.source == "supabase_vault_error":
            return True
    return False


def is_cloudinary_receipt_key(storage_key: str | None) -> bool:
    return bool(storage_key and _CLOUDINARY_KEY_RE.fullmatch(storage_key))


def _cloudinary_resource_and_public_id(storage_key: str) -> tuple[str, str, str]:
    raw_name = storage_key[len(_CLOUDINARY_KEY_PREFIX) :]
    stem = Path(raw_name).stem
    ext = Path(raw_name).suffix.lower()
    if ext == ".pdf":
        return "raw", f"{_CLOUDINARY_RECEIPT_FOLDER}/{raw_name}", ext.lstrip(".")
    return "image", f"{_CLOUDINARY_RECEIPT_FOLDER}/{stem}", ext.lstrip(".")


def _upload_receipt_to_cloudinary(content: bytes, ext: str) -> tuple[str | None, tuple[str, str, int] | None]:
    try:
        creds = get_cloudinary_credentials()
    except CloudinaryConfigurationError as exc:
        return None, ("receipt_storage_misconfigured", str(exc), 503)

    if not all(creds.values()):
        return None, (
            "receipt_storage_not_configured",
            "Cloudinary credentials must be configured for cloud expense receipt storage.",
            503,
        )
    storage_key = f"{_CLOUDINARY_KEY_PREFIX}{uuid.uuid4().hex}{ext}"
    resource_type, public_id, _fmt = _cloudinary_resource_and_public_id(storage_key)
    try:
        import cloudinary.uploader

        upload_kwargs = dict(
            public_id=public_id,
            resource_type=resource_type,
            type="authenticated",
            overwrite=False,
            unique_filename=False,
            use_filename=False,
            secure=True,
        )
        try:
            cloudinary.uploader.upload(
                io.BytesIO(content),
                cloud_name=creds["cloud_name"],
                api_key=creds["api_key"],
                api_secret=creds["api_secret"],
                **upload_kwargs,
            )
        except Exception as exc:
            if "401" in str(exc) or "unauthorized" in str(exc).lower() or "authorization" in exc.__class__.__name__.lower():
                refreshed = get_cloudinary_credentials(force_refresh=True)
                if refreshed != creds and all(refreshed.values()):
                    cloudinary.uploader.upload(
                        io.BytesIO(content),
                        cloud_name=refreshed["cloud_name"],
                        api_key=refreshed["api_key"],
                        api_secret=refreshed["api_secret"],
                        **upload_kwargs,
                    )
                else:
                    raise
            else:
                raise
    except CloudinaryConfigurationError as exc:
        return None, ("receipt_storage_misconfigured", str(exc), 503)
    except Exception:
        current_app.logger.exception("Failed uploading expense receipt to Cloudinary")
        return None, ("receipt_upload_failed", "Unable to store receipt in cloud storage.", 502)
    return storage_key, None


def get_receipt_upload_root() -> Path:
    """Resolve the configured directory where expense receipts are stored."""
    configured = current_app.config.get("EXPENSE_RECEIPT_UPLOAD_DIR")
    if configured:
        root = Path(configured)
    else:
        root = Path(current_app.instance_path) / "uploads" / "expense_receipts"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def get_max_receipt_bytes() -> int:
    """Return configured maximum receipt upload size in bytes."""
    raw = current_app.config.get("EXPENSE_RECEIPT_MAX_BYTES", DEFAULT_MAX_RECEIPT_BYTES)
    try:
        parsed = int(raw)
        return parsed if parsed > 0 else DEFAULT_MAX_RECEIPT_BYTES
    except (TypeError, ValueError):
        return DEFAULT_MAX_RECEIPT_BYTES


def _matches_magic_bytes(ext: str, header: bytes) -> bool:
    """Verify file magic-byte signature matches the declared extension."""
    if ext == ".pdf":
        return header.startswith(b"%PDF-")
    if ext == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return header.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    return False


def _sanitize_display_filename(raw_filename: str | None, ext: str) -> str:
    """Produce a safe basename for display without path segments."""
    cleaned = secure_filename((raw_filename or "").strip())
    if not cleaned:
        return f"receipt{ext}"
    if len(cleaned) > 200:
        stem = cleaned[: 200 - len(ext)]
        return f"{stem}{ext}"
    return cleaned


def save_receipt_file(file_storage) -> tuple[dict | None, tuple[str, str, int] | None]:
    """Validate and persist an uploaded receipt file safely on disk.

    Returns (metadata_dict, None) on success, or (None, (error_code, message, status_code)).
    """
    if file_storage is None:
        return None, ("validation_error", "Receipt file is required.", 400)

    raw_name = getattr(file_storage, "filename", None) or ""
    if not raw_name.strip():
        return None, ("validation_error", "Receipt file name cannot be empty.", 400)

    ext = Path(raw_name).suffix.lower()
    if ext not in ALLOWED_RECEIPT_EXTENSIONS:
        return None, (
            "validation_error",
            "Receipt must be a PDF, PNG, JPG, JPEG, or WEBP file.",
            400,
        )

    max_bytes = get_max_receipt_bytes()
    stream = file_storage.stream
    try:
        stream.seek(0)
    except Exception:
        pass

    content = stream.read(max_bytes + 1)
    if not content:
        return None, ("validation_error", "Uploaded receipt file is empty.", 400)
    if len(content) > max_bytes:
        max_mb = max(1, max_bytes // (1024 * 1024))
        return None, (
            "file_too_large",
            f"Receipt file size must not exceed {max_mb} MB.",
            413,
        )

    if not _matches_magic_bytes(ext, content[:16]):
        return None, (
            "validation_error",
            "Uploaded file content does not match a valid PDF or image format.",
            400,
        )

    if _should_use_cloudinary_receipts():
        storage_key, upload_err = _upload_receipt_to_cloudinary(content, ext)
        if upload_err is not None:
            return None, upload_err
        return (
            {
                "receipt_filename": _sanitize_display_filename(raw_name, ext),
                "receipt_storage_key": storage_key,
                "receipt_mime_type": ALLOWED_RECEIPT_EXTENSIONS[ext],
                "receipt_size_bytes": len(content),
            },
            None,
        )

    upload_root = get_receipt_upload_root()
    storage_key = f"{uuid.uuid4().hex}{ext}"
    target_path = (upload_root / storage_key).resolve()
    if target_path.parent != upload_root:
        return None, ("invalid_path", "Invalid receipt storage destination.", 400)

    target_path.write_bytes(content)

    return (
        {
            "receipt_filename": _sanitize_display_filename(raw_name, ext),
            "receipt_storage_key": storage_key,
            "receipt_mime_type": ALLOWED_RECEIPT_EXTENSIONS[ext],
            "receipt_size_bytes": len(content),
        },
        None,
    )


def fetch_receipt_bytes(storage_key: str | None) -> tuple[bytes | None, str | None]:
    """Fetch receipt bytes from Cloudinary authenticated storage when key uses cld: prefix."""
    if not is_cloudinary_receipt_key(storage_key):
        return None, None
    try:
        creds = get_cloudinary_credentials()
    except CloudinaryConfigurationError as exc:
        current_app.logger.warning("Cloudinary config error fetching expense receipt: %s", exc.__class__.__name__)
        return None, None
    if not all(creds.values()):
        return None, None
    assert storage_key is not None
    resource_type, public_id, fmt = _cloudinary_resource_and_public_id(storage_key)
    expires_at = int(time.time()) + 120
    try:
        import cloudinary.utils

        signed_url = cloudinary.utils.private_download_url(
            public_id,
            fmt,
            resource_type=resource_type,
            type="authenticated",
            expires_at=expires_at,
            cloud_name=creds["cloud_name"],
            api_key=creds["api_key"],
            api_secret=creds["api_secret"],
            secure=True,
        )
        with urllib.request.urlopen(signed_url, timeout=10) as resp:
            return resp.read(), f".{fmt}"
    except (urllib.error.URLError, TimeoutError, OSError, Exception):
        current_app.logger.exception("Failed fetching expense receipt from Cloudinary")
        return None, None


def resolve_receipt_path(storage_key: str | None) -> Path | None:
    """Safely resolve an existing receipt file path inside the upload root."""
    if not storage_key or not _STORAGE_KEY_RE.fullmatch(storage_key):
        return None
    upload_root = get_receipt_upload_root()
    candidate = (upload_root / storage_key).resolve()
    if candidate.parent != upload_root or not candidate.is_file():
        return None
    return candidate


def delete_receipt_file(storage_key: str | None) -> None:
    """Best-effort safe deletion of a receipt file from Cloudinary or local upload root."""
    if is_cloudinary_receipt_key(storage_key):
        try:
            creds = get_cloudinary_credentials()
        except CloudinaryConfigurationError:
            return
        if not all(creds.values()):
            return
        assert storage_key is not None
        resource_type, public_id, _fmt = _cloudinary_resource_and_public_id(storage_key)
        try:
            import cloudinary.uploader

            cloudinary.uploader.destroy(
                public_id,
                resource_type=resource_type,
                type="authenticated",
                invalidate=True,
                cloud_name=creds["cloud_name"],
                api_key=creds["api_key"],
                api_secret=creds["api_secret"],
                secure=True,
            )
        except Exception:
            pass
        return

    path = resolve_receipt_path(storage_key)
    if path is not None:
        try:
            path.unlink()
        except OSError:
            pass
