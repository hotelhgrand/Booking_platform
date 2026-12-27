import os
import re
import uuid
from pathlib import Path

from flask import current_app
from werkzeug.utils import secure_filename

from app.services.supabase_storage_service import (
    SupabaseStorageError,
    SupabaseStorageNotConfiguredError,
    delete_storage_object,
    download_storage_object,
    get_receipts_bucket_name,
    is_supabase_storage_configured,
    upload_storage_object,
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
_SUPABASE_KEY_PREFIX = "sb:"
_SUPABASE_KEY_RE = re.compile(r"^sb:[a-f0-9]{32}\.(pdf|png|jpg|jpeg|webp)$")
_SUPABASE_RECEIPT_FOLDER = "receipts"


def _is_supabase_receipts_ready() -> bool:
    return bool(
        is_supabase_storage_configured()
        or current_app.config.get("SUPABASE_STORAGE_UPLOAD_HANDLER") is not None
    )


def _should_use_supabase_receipts() -> bool:
    mode = str(current_app.config.get("EXPENSE_RECEIPT_STORAGE") or "").strip().lower()
    if mode == "local":
        return False
    if mode == "supabase":
        return True
    if os.getenv("VERCEL") or os.getenv("SERVERLESS"):
        return True
    # In non-test runtimes (or whenever Supabase Storage is configured), use private Supabase Storage.
    if _is_supabase_receipts_ready() and (
        not current_app.config.get("TESTING")
        or current_app.config.get("SUPABASE_STORAGE_UPLOAD_HANDLER") is not None
    ):
        return True
    return False


def is_supabase_receipt_key(storage_key: str | None) -> bool:
    return bool(storage_key and _SUPABASE_KEY_RE.fullmatch(storage_key))


def _supabase_receipt_object_path(storage_key: str) -> tuple[str, str]:
    raw_name = storage_key[len(_SUPABASE_KEY_PREFIX) :]
    ext = Path(raw_name).suffix.lower()
    return f"{_SUPABASE_RECEIPT_FOLDER}/{raw_name}", ext.lstrip(".")


def _upload_receipt_to_supabase(
    content: bytes,
    ext: str,
) -> tuple[str | None, tuple[str, str, int] | None]:
    if not _is_supabase_receipts_ready():
        return None, (
            "receipt_storage_not_configured",
            "Supabase Storage credentials must be configured for cloud expense receipt storage.",
            503,
        )

    storage_key = f"{_SUPABASE_KEY_PREFIX}{uuid.uuid4().hex}{ext}"
    object_path, _fmt = _supabase_receipt_object_path(storage_key)
    mime_type = ALLOWED_RECEIPT_EXTENSIONS.get(ext, "application/octet-stream")
    try:
        upload_storage_object(
            get_receipts_bucket_name(),
            object_path,
            content,
            mime_type,
            upsert=False,
            cache_control="private, no-store",
            public=False,
        )
    except SupabaseStorageNotConfiguredError:
        return None, (
            "receipt_storage_not_configured",
            "Supabase Storage credentials must be configured for cloud expense receipt storage.",
            503,
        )
    except (SupabaseStorageError, Exception):
        current_app.logger.exception("Failed uploading expense receipt to Supabase Storage")
        return None, ("receipt_upload_failed", "Unable to store receipt in cloud storage.", 502)
    return storage_key, None


def get_receipt_upload_root() -> Path:
    """Resolve the configured directory where local expense receipts are stored."""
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
    """Validate and persist an uploaded receipt file in private Supabase Storage or local test dir."""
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

    if _should_use_supabase_receipts():
        storage_key, upload_err = _upload_receipt_to_supabase(content, ext)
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
    """Fetch receipt bytes from private Supabase Storage when key uses sb: prefix."""
    if not is_supabase_receipt_key(storage_key):
        return None, None
    assert storage_key is not None
    object_path, fmt = _supabase_receipt_object_path(storage_key)
    try:
        data = download_storage_object(get_receipts_bucket_name(), object_path)
        return data, f".{fmt}"
    except (SupabaseStorageError, Exception):
        current_app.logger.exception("Failed fetching expense receipt from Supabase Storage")
        return None, None


def resolve_receipt_path(storage_key: str | None) -> Path | None:
    """Safely resolve an existing receipt file path inside the local upload root."""
    if not storage_key or not _STORAGE_KEY_RE.fullmatch(storage_key):
        return None
    upload_root = get_receipt_upload_root()
    candidate = (upload_root / storage_key).resolve()
    if candidate.parent != upload_root or not candidate.is_file():
        return None
    return candidate


def delete_receipt_file(storage_key: str | None) -> None:
    """Best-effort safe deletion of a receipt file from Supabase Storage or local upload root."""
    if is_supabase_receipt_key(storage_key):
        assert storage_key is not None
        object_path, _fmt = _supabase_receipt_object_path(storage_key)
        try:
            delete_storage_object(get_receipts_bucket_name(), object_path)
        except Exception:
            pass
        return

    path = resolve_receipt_path(storage_key)
    if path is not None:
        try:
            path.unlink()
        except OSError:
            pass
