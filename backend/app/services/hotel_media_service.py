from __future__ import annotations

import hashlib
import io
import json
import os
import re
import struct
import uuid
from pathlib import Path
from typing import Any

from flask import current_app
from sqlalchemy.exc import OperationalError
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models import Branch, HotelMediaAsset
from app.models.base import format_utc_iso, utcnow
from app.services.supabase_storage_service import (
    SupabaseStorageError,
    SupabaseStorageNotConfiguredError,
    build_public_storage_url,
    delete_storage_object,
    get_media_bucket_name,
    is_supabase_storage_configured,
    upload_storage_object,
)

ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}
SLOT_TYPES = ("logo", "branch_photo", "ac_room", "non_ac_room", "gallery")
BRANCH_SINGLE_SLOTS = ("branch_photo", "ac_room", "non_ac_room")
GALLERY_CATEGORIES = ("ac", "non_ac", "interior")
SAFE_STORAGE_KEY_RE = re.compile(r"^[a-f0-9]{24,64}\.(jpg|png|webp)$")

DEFAULT_MAX_IMAGE_BYTES = 5 * 1024 * 1024


def _max_image_bytes() -> int:
    try:
        return int(current_app.config.get("MEDIA_MAX_BYTES", DEFAULT_MAX_IMAGE_BYTES))
    except (TypeError, ValueError):
        return DEFAULT_MAX_IMAGE_BYTES


def _upload_dir() -> Path:
    configured = current_app.config.get("MEDIA_UPLOAD_DIR")
    if configured:
        base = Path(str(configured))
    else:
        base = Path(current_app.instance_path) / "uploads" / "hotel_media"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _legacy_manifest_path() -> Path:
    return _upload_dir() / "media_manifest.json"


def is_supabase_media_configured() -> bool:
    return bool(
        is_supabase_storage_configured()
        or current_app.config.get("SUPABASE_STORAGE_UPLOAD_HANDLER") is not None
    )


def _allow_local_fallback() -> bool:
    if is_supabase_media_configured():
        return False
    return bool(current_app.config.get("TESTING"))


def _supabase_media_object_path(
    *,
    slot_type: str,
    branch_id: int | None,
    gallery_category: str | None,
    asset_uuid: str,
    ext: str,
) -> str:
    clean_ext = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
    if slot_type == "logo":
        return f"logo/{asset_uuid}{clean_ext}"
    if slot_type == "branch_photo":
        return f"branches/{branch_id}/{asset_uuid}{clean_ext}"
    if slot_type == "ac_room":
        return f"rooms/{branch_id}/ac/{asset_uuid}{clean_ext}"
    if slot_type == "non_ac_room":
        return f"rooms/{branch_id}/non_ac/{asset_uuid}{clean_ext}"
    scope = f"branch-{branch_id}" if branch_id is not None else "company"
    category_seg = (gallery_category or "interior").strip().lower()
    return f"gallery/{scope}/{category_seg}/{asset_uuid}{clean_ext}"


def _parse_image_dimensions(raw: bytes) -> tuple[str, str, int, int] | None:
    """Validate actual image magic bytes and extract (mime_type, ext, width, height)."""
    if len(raw) < 16:
        return None

    # PNG
    if raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) >= 24:
        if raw[12:16] != b"IHDR":
            return None
        width, height = struct.unpack(">II", raw[16:24])
        if width <= 0 or height <= 0:
            return None
        return ("image/png", ".png", width, height)

    # WEBP
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" and len(raw) >= 30:
        chunk_type = raw[12:16]
        if chunk_type == b"VP8X" and len(raw) >= 30:
            w_m1 = int.from_bytes(raw[24:27], "little")
            h_m1 = int.from_bytes(raw[27:30], "little")
            return ("image/webp", ".webp", w_m1 + 1, h_m1 + 1)
        if chunk_type == b"VP8 " and len(raw) >= 30 and raw[23:26] == b"\x9d\x01\x2a":
            w_raw, h_raw = struct.unpack("<HH", raw[26:30])
            return ("image/webp", ".webp", w_raw & 0x3FFF, h_raw & 0x3FFF)
        if chunk_type == b"VP8L" and len(raw) >= 25 and raw[20] == 0x2F:
            bits = int.from_bytes(raw[21:25], "little")
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            return ("image/webp", ".webp", width, height)
        return None

    # JPEG
    if raw[:3] == b"\xff\xd8\xff":
        idx = 2
        length = len(raw)
        sof_markers = {
            0xC0, 0xC1, 0xC2, 0xC3,
            0xC5, 0xC6, 0xC7,
            0xC9, 0xCA, 0xCB,
            0xCD, 0xCE, 0xCF,
        }
        while idx + 3 < length:
            if raw[idx] != 0xFF:
                idx += 1
                continue
            while idx < length and raw[idx] == 0xFF:
                idx += 1
            if idx >= length:
                break
            marker = raw[idx]
            idx += 1
            if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
                continue
            if idx + 1 >= length:
                break
            seg_len = int.from_bytes(raw[idx : idx + 2], "big")
            if seg_len < 2 or idx + seg_len > length:
                break
            if marker in sof_markers and seg_len >= 7:
                height = int.from_bytes(raw[idx + 3 : idx + 5], "big")
                width = int.from_bytes(raw[idx + 5 : idx + 7], "big")
                if width <= 0 or height <= 0:
                    return None
                return ("image/jpeg", ".jpg", width, height)
            idx += seg_len
        return None

    return None


def _ensure_https_url(url: str) -> str:
    cleaned = str(url or "").strip()
    if cleaned.startswith("http://"):
        cleaned = "https://" + cleaned[len("http://") :]
    return cleaned


def _upload_bytes_to_supabase_storage(
    raw_bytes: bytes,
    *,
    slot_type: str,
    branch_id: int | None,
    gallery_category: str | None,
    asset_uuid: str,
    ext: str,
    content_type: str,
) -> tuple[dict[str, Any] | None, tuple[str, str, int] | None]:
    if not is_supabase_media_configured():
        return None, (
            "media_storage_unavailable",
            "Cloud image storage (Supabase Storage) is not configured on the server.",
            503,
        )

    bucket = get_media_bucket_name()
    object_path = _supabase_media_object_path(
        slot_type=slot_type,
        branch_id=branch_id,
        gallery_category=gallery_category,
        asset_uuid=asset_uuid,
        ext=ext,
    )

    try:
        upload_res = upload_storage_object(
            bucket,
            object_path,
            raw_bytes,
            content_type,
            upsert=False,
            cache_control="public, max-age=31536000",
            public=True,
        )
    except SupabaseStorageNotConfiguredError:
        return None, (
            "media_storage_unavailable",
            "Cloud image storage (Supabase Storage) is not configured on the server.",
            503,
        )
    except (SupabaseStorageError, Exception) as exc:
        current_app.logger.warning("Supabase Storage media upload failed: %s", exc.__class__.__name__)
        return None, (
            "media_upload_failed",
            "Cloud image upload failed. Existing hotel images were preserved.",
            502,
        )

    raw_secure_url = str((upload_res or {}).get("secure_url") or build_public_storage_url(bucket, object_path)).strip()
    secure_url = _ensure_https_url(raw_secure_url)
    resolved_key = str((upload_res or {}).get("storage_key") or object_path).strip()
    if not secure_url.startswith("https://") or not resolved_key:
        current_app.logger.warning("Supabase Storage returned unexpected upload payload missing secure_url or storage_key")
        return None, (
            "media_upload_failed",
            "Cloud storage did not return a valid HTTPS image URL.",
            502,
        )

    return {
        "storage_key": resolved_key,
        "secure_url": secure_url,
        "resource_type": "image",
        "format": ext.lstrip("."),
        "size_bytes": int((upload_res or {}).get("size_bytes") or len(raw_bytes)),
    }, None


def _delete_supabase_object_if_unreferenced(storage_key: str | None) -> bool:
    clean_key = str(storage_key or "").strip()
    if not clean_key:
        return False

    remaining = db.session.execute(
        db.select(db.func.count(HotelMediaAsset.id)).where(
            HotelMediaAsset.storage_backend == "supabase",
            HotelMediaAsset.storage_key == clean_key,
            HotelMediaAsset.is_active.is_(True),
        )
    ).scalar_one()
    if int(remaining or 0) > 0:
        return False

    return delete_storage_object(get_media_bucket_name(), clean_key)


def _delete_displaced_assets(removed_items: list[tuple[str | None, str | None]]) -> None:
    for backend, storage_key in removed_items:
        if not storage_key:
            continue
        if backend == "supabase":
            _delete_supabase_object_if_unreferenced(storage_key)
        elif backend == "local":
            _remove_local_file_if_unreferenced(storage_key)


def _remove_local_file_if_unreferenced(storage_key: str | None) -> None:
    if not storage_key or not SAFE_STORAGE_KEY_RE.match(storage_key):
        return
    remaining = db.session.execute(
        db.select(db.func.count(HotelMediaAsset.id)).where(
            HotelMediaAsset.storage_key == storage_key,
            HotelMediaAsset.is_active.is_(True),
        )
    ).scalar_one()
    if int(remaining or 0) > 0:
        return
    target = _upload_dir() / storage_key
    try:
        if target.is_file():
            target.unlink()
    except OSError:
        pass


HIDDEN_MEDIA_MARKER = "__hidden__"


def serialize_media_asset(asset: HotelMediaAsset | None) -> dict[str, Any] | None:
    if asset is None:
        return None
    is_hidden = asset.original_filename == HIDDEN_MEDIA_MARKER
    if is_hidden:
        return {
            "id": asset.asset_uuid,
            "url": "",
            "thumbnail_url": "",
            "card_url": "",
            "hidden": True,
            "storage_backend": asset.storage_backend,
            "storage_key": None,
            "filename": "",
            "mime_type": asset.mime_type,
            "format": asset.format,
            "width": asset.width,
            "height": asset.height,
            "size_bytes": 0,
            "title": "",
            "alt": "",
            "is_cover": False,
            "sort_order": 0,
            "updated_at": format_utc_iso(asset.updated_at or asset.created_at),
            "branch_id": asset.branch_id,
        }
    if asset.storage_backend == "supabase":
        fallback_url = (
            build_public_storage_url(get_media_bucket_name(), asset.storage_key)
            if asset.storage_key
            else ""
        )
        base_url = _ensure_https_url(asset.secure_url or fallback_url)
        thumb_url = base_url
        card_url = base_url
    else:
        if asset.storage_key:
            base_url = f"/api/public/media/files/{asset.storage_key}"
        else:
            raw_static_url = str(asset.secure_url or "").strip()
            base_url = raw_static_url if raw_static_url.startswith("/assets/") else ""
        thumb_url = base_url
        card_url = base_url

    payload: dict[str, Any] = {
        "id": asset.asset_uuid,
        "url": base_url,
        "thumbnail_url": thumb_url or base_url,
        "card_url": card_url or base_url,
        "storage_backend": asset.storage_backend,
        "storage_key": asset.storage_key,
        "filename": asset.original_filename or asset.storage_key or "",
        "mime_type": asset.mime_type,
        "format": asset.format,
        "size_bytes": asset.size_bytes,
        "width": asset.width,
        "height": asset.height,
        "title": asset.title,
        "alt": asset.alt,
        "is_cover": bool(getattr(asset, "is_cover", False)),
        "sort_order": int(getattr(asset, "sort_order", 0) or 0),
        "updated_at": format_utc_iso(asset.updated_at or asset.created_at),
        "branch_id": asset.branch_id,
    }
    if asset.slot_type == "gallery":
        payload["category"] = asset.gallery_category or "interior"
    return payload


def _validate_image_bytes(
    *,
    raw_bytes: bytes,
    filename: str,
    content_type: str,
    slot_type: str,
) -> tuple[tuple[str, str, int, int] | None, tuple[str, str, int] | None]:
    clean_name = secure_filename(filename or "upload.jpg") or "upload.jpg"
    ext = Path(clean_name).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        return None, ("validation_error", "Only JPG, JPEG, PNG, and WEBP images are allowed.", 400)

    clean_mime = (content_type or "").split(";", 1)[0].strip().lower()
    if clean_mime and clean_mime not in ALLOWED_IMAGE_MIMES:
        return None, ("validation_error", "Unsupported image MIME type. Use JPG, PNG, or WEBP.", 400)

    max_bytes = _max_image_bytes()
    if not raw_bytes:
        return None, ("validation_error", "Uploaded image file is empty.", 400)
    if len(raw_bytes) > max_bytes:
        mb = round(max_bytes / (1024 * 1024), 1)
        return None, ("validation_error", f"Image file must be {mb} MB or smaller.", 400)

    parsed = _parse_image_dimensions(raw_bytes)
    if parsed is None:
        return None, ("validation_error", "Invalid or corrupted image file contents.", 400)

    detected_mime, canonical_ext, width, height = parsed
    min_w, min_h = (64, 64) if slot_type == "logo" else (320, 200)
    if width < min_w or height < min_h:
        return None, (
            "validation_error",
            f"Image dimensions ({width}x{height}) are too small; minimum required is {min_w}x{min_h}px.",
            400,
        )
    if width > 10000 or height > 10000:
        return None, ("validation_error", "Image dimensions exceed maximum supported resolution.", 400)

    return (detected_mime, canonical_ext, width, height), None


def _store_asset_record(
    *,
    raw_bytes: bytes,
    original_filename: str,
    content_type: str,
    slot_type: str,
    branch_id: int | None,
    title: str | None,
    alt: str | None,
    gallery_category: str | None,
    actor_user_id: int | None,
    is_cover: bool = False,
    sort_order: int | None = None,
    replace_asset_uuid: str | None = None,
) -> tuple[dict[str, Any] | None, tuple[str, str, int] | None]:
    clean_slot = (slot_type or "").strip().lower()
    if clean_slot not in SLOT_TYPES:
        return None, ("validation_error", f"Unsupported media slot '{slot_type}'.", 400)

    parsed, val_err = _validate_image_bytes(
        raw_bytes=raw_bytes,
        filename=original_filename,
        content_type=content_type,
        slot_type=clean_slot,
    )
    if val_err is not None or parsed is None:
        return None, val_err

    detected_mime, canonical_ext, width, height = parsed
    clean_name = secure_filename(original_filename or "upload.jpg") or f"upload{canonical_ext}"
    asset_uuid = str(uuid.uuid4())
    clean_gallery_category = (gallery_category or "interior").strip().lower() if clean_slot == "gallery" else None
    if clean_gallery_category and clean_gallery_category not in GALLERY_CATEGORIES:
        clean_gallery_category = "interior"

    target_branch_id = None if clean_slot == "logo" else branch_id

    use_local = _allow_local_fallback()
    cloud_meta: dict[str, Any] | None = None
    local_storage_key: str | None = None

    if use_local:
        digest = hashlib.sha256(raw_bytes + os.urandom(8)).hexdigest()[:32]
        local_storage_key = f"{digest}{canonical_ext}"
        upload_root = _upload_dir()
        temp_path = upload_root / f".tmp_{local_storage_key}"
        final_path = upload_root / local_storage_key
        temp_path.write_bytes(raw_bytes)
        os.replace(temp_path, final_path)
    else:
        cloud_meta, cloud_err = _upload_bytes_to_supabase_storage(
            raw_bytes,
            slot_type=clean_slot,
            branch_id=target_branch_id,
            gallery_category=clean_gallery_category,
            asset_uuid=asset_uuid,
            ext=canonical_ext,
            content_type=detected_mime,
        )
        if cloud_err is not None or cloud_meta is None:
            return None, cloud_err

    displaced_rows: list[tuple[str | None, str | None]] = []
    persisted = False
    last_exc: Exception | None = None
    for attempt in range(2):
        displaced_rows = []
        try:
            resolved_is_cover = bool(is_cover) or clean_slot == "branch_photo"
            resolved_sort_order = sort_order if sort_order is not None else 0

            if replace_asset_uuid:
                target_old = db.session.execute(
                    db.select(HotelMediaAsset).where(
                        HotelMediaAsset.asset_uuid == replace_asset_uuid,
                        HotelMediaAsset.is_active.is_(True),
                    )
                ).scalar_one_or_none()
                if target_old is not None:
                    displaced_rows.append((target_old.storage_backend, target_old.storage_key))
                    resolved_is_cover = bool(target_old.is_cover)
                    if sort_order is None:
                        resolved_sort_order = int(target_old.sort_order or 0)
                    target_old.is_active = False
            elif clean_slot in ("logo", *BRANCH_SINGLE_SLOTS):
                existing_query = db.select(HotelMediaAsset).where(
                    HotelMediaAsset.slot_type == clean_slot,
                    HotelMediaAsset.is_active.is_(True),
                )
                if target_branch_id is None:
                    existing_query = existing_query.where(HotelMediaAsset.branch_id.is_(None))
                else:
                    existing_query = existing_query.where(HotelMediaAsset.branch_id == target_branch_id)
                existing_rows = db.session.execute(existing_query).scalars().all()
                for row in existing_rows:
                    displaced_rows.append((row.storage_backend, row.storage_key))
                    row.is_active = False
            elif clean_slot == "gallery":
                if resolved_is_cover and target_branch_id is not None:
                    prev_covers = db.session.execute(
                        db.select(HotelMediaAsset).where(
                            HotelMediaAsset.slot_type == "gallery",
                            HotelMediaAsset.branch_id == target_branch_id,
                            HotelMediaAsset.is_active.is_(True),
                            HotelMediaAsset.is_cover.is_(True),
                        )
                    ).scalars().all()
                    for row in prev_covers:
                        row.is_cover = False
                if sort_order is None:
                    max_stmt = db.select(db.func.max(HotelMediaAsset.sort_order)).where(
                        HotelMediaAsset.slot_type == "gallery",
                        HotelMediaAsset.is_active.is_(True),
                    )
                    if target_branch_id is None:
                        max_stmt = max_stmt.where(HotelMediaAsset.branch_id.is_(None))
                    else:
                        max_stmt = max_stmt.where(HotelMediaAsset.branch_id == target_branch_id)
                    current_max = db.session.execute(max_stmt).scalar_one_or_none()
                    resolved_sort_order = (int(current_max) + 1) if current_max is not None else 1

            new_asset = HotelMediaAsset(
                asset_uuid=asset_uuid,
                slot_type=clean_slot,
                branch_id=target_branch_id,
                gallery_category=clean_gallery_category,
                title=(title or clean_name).strip()[:120],
                alt=(alt or title or clean_name).strip()[:240],
                original_filename=clean_name[:255],
                public_id=None,
                secure_url=cloud_meta["secure_url"] if cloud_meta else None,
                resource_type=cloud_meta["resource_type"] if cloud_meta else "image",
                mime_type=detected_mime,
                format=cloud_meta["format"] if cloud_meta else canonical_ext.lstrip("."),
                width=width,
                height=height,
                size_bytes=int(cloud_meta["size_bytes"] or len(raw_bytes)) if cloud_meta else len(raw_bytes),
                storage_backend="local" if use_local else "supabase",
                storage_key=local_storage_key if use_local else (cloud_meta["storage_key"] if cloud_meta else None),
                uploaded_by=actor_user_id,
                is_cover=resolved_is_cover,
                sort_order=resolved_sort_order,
                is_active=True,
            )
            db.session.add(new_asset)
            db.session.commit()
            persisted = True
            break
        except OperationalError as exc:
            last_exc = exc
            db.session.rollback()
            db.session.remove()
            if attempt == 0:
                continue
        except Exception as exc:
            last_exc = exc
            db.session.rollback()
            break

    if not persisted:
        current_app.logger.warning(
            "Failed persisting media asset metadata: %s",
            last_exc.__class__.__name__ if last_exc else "UnknownError",
        )
        if cloud_meta and cloud_meta.get("storage_key"):
            _delete_supabase_object_if_unreferenced(cloud_meta["storage_key"])
        if local_storage_key:
            _remove_local_file_if_unreferenced(local_storage_key)
        return None, ("media_persistence_failed", "Unable to save image metadata.", 500)

    # Clean up old displaced assets only after DB commit succeeds AND references are 0.
    _delete_displaced_assets(displaced_rows)

    return serialize_media_asset(new_asset), None


def upload_media_asset(
    *,
    file_storage,
    slot_type: str,
    branch_id: int | None = None,
    title: str | None = None,
    alt: str | None = None,
    gallery_category: str | None = None,
    actor_user_id: int | None = None,
    is_cover: bool = False,
    sort_order: int | None = None,
    replace_asset_uuid: str | None = None,
) -> tuple[dict[str, Any] | None, tuple[str, str, int] | None]:
    if file_storage is None or not getattr(file_storage, "filename", None):
        return None, ("validation_error", "An image file is required.", 400)

    file_storage.stream.seek(0)
    raw = file_storage.read(_max_image_bytes() + 1)
    file_storage.stream.seek(0)

    return _store_asset_record(
        raw_bytes=raw,
        original_filename=file_storage.filename,
        content_type=getattr(file_storage, "mimetype", None) or getattr(file_storage, "content_type", "") or "",
        slot_type=slot_type,
        branch_id=branch_id,
        title=title,
        alt=alt,
        gallery_category=gallery_category,
        actor_user_id=actor_user_id,
        is_cover=is_cover,
        sort_order=sort_order,
        replace_asset_uuid=replace_asset_uuid,
    )


def set_branch_gallery_cover(
    *,
    item_id: str,
    branch_id: int,
) -> tuple[dict[str, Any] | None, tuple[str, str, int] | None]:
    """Promote a specific branch gallery photo to cover/main image cleanly within its branch."""
    row = db.session.execute(
        db.select(HotelMediaAsset).where(
            HotelMediaAsset.asset_uuid == str(item_id or "").strip(),
            HotelMediaAsset.slot_type == "gallery",
            HotelMediaAsset.branch_id == branch_id,
            HotelMediaAsset.is_active.is_(True),
        )
    ).scalar_one_or_none()
    if row is None:
        return None, ("not_found", "Branch gallery photo was not found for this branch.", 404)

    branch_rows = db.session.execute(
        db.select(HotelMediaAsset)
        .where(
            HotelMediaAsset.slot_type == "gallery",
            HotelMediaAsset.branch_id == branch_id,
            HotelMediaAsset.is_active.is_(True),
        )
        .order_by(HotelMediaAsset.sort_order.asc(), HotelMediaAsset.id.asc())
    ).scalars().all()

    row.is_cover = True
    row.sort_order = 0
    next_order = 1
    for item in branch_rows:
        if item.id == row.id:
            continue
        item.is_cover = False
        item.sort_order = next_order
        next_order += 1

    db.session.commit()
    return serialize_media_asset(row), None


def reorder_branch_gallery_items(
    *,
    branch_id: int,
    asset_ids: list[str],
) -> tuple[list[dict[str, Any]] | None, tuple[str, str, int] | None]:
    """Persist gallery display order strictly within one branch without crossing branch boundaries."""
    rows = db.session.execute(
        db.select(HotelMediaAsset)
        .where(
            HotelMediaAsset.slot_type == "gallery",
            HotelMediaAsset.branch_id == branch_id,
            HotelMediaAsset.is_active.is_(True),
        )
        .order_by(HotelMediaAsset.is_cover.desc(), HotelMediaAsset.sort_order.asc(), HotelMediaAsset.id.asc())
    ).scalars().all()

    by_uuid = {r.asset_uuid: r for r in rows}
    seen: set[str] = set()
    ordered_rows: list[HotelMediaAsset] = []
    for raw_id in asset_ids:
        uid = str(raw_id or "").strip()
        if not uid or uid in seen:
            continue
        if uid not in by_uuid:
            return None, ("validation_error", f"Photo '{uid}' does not belong to this branch gallery.", 400)
        seen.add(uid)
        ordered_rows.append(by_uuid[uid])

    for item in rows:
        if item.asset_uuid not in seen:
            ordered_rows.append(item)

    for idx, item in enumerate(ordered_rows):
        item.sort_order = idx
    db.session.commit()
    return [serialize_media_asset(r) for r in ordered_rows if serialize_media_asset(r) is not None], None


def get_active_media_asset_by_uuid(item_id: str) -> HotelMediaAsset | None:
    return db.session.execute(
        db.select(HotelMediaAsset).where(
            HotelMediaAsset.asset_uuid == str(item_id or "").strip(),
            HotelMediaAsset.is_active.is_(True),
        )
    ).scalar_one_or_none()


def update_media_asset_metadata(
    *,
    item_id: str,
    title: str | None = None,
    alt: str | None = None,
    gallery_category: str | None = None,
) -> tuple[dict[str, Any] | None, tuple[str, str, int] | None]:
    """Update editable name/title, alt text, and gallery category on an active media asset."""
    row = get_active_media_asset_by_uuid(item_id)
    if row is None:
        return None, ("not_found", "Media photo was not found.", 404)

    if title is not None:
        if not isinstance(title, str) or not title.strip():
            return None, ("validation_error", "Image name/title is required.", 400)
        cleaned_title = title.strip()
        if len(cleaned_title) > 120:
            return None, ("validation_error", "Image name/title must not exceed 120 characters.", 400)
        row.title = cleaned_title
        if alt is None and not (row.alt or "").strip():
            row.alt = cleaned_title

    if alt is not None:
        if not isinstance(alt, str):
            return None, ("validation_error", "alt description must be a string.", 400)
        cleaned_alt = alt.strip()
        if len(cleaned_alt) > 240:
            return None, ("validation_error", "alt description must not exceed 240 characters.", 400)
        row.alt = cleaned_alt

    if gallery_category is not None:
        if row.slot_type != "gallery":
            return None, (
                "validation_error",
                "gallery_category can only be updated on gallery images.",
                400,
            )
        clean_cat = str(gallery_category or "").strip().lower()
        if clean_cat not in GALLERY_CATEGORIES:
            return None, (
                "validation_error",
                f"gallery_category must be one of: {', '.join(GALLERY_CATEGORIES)}.",
                400,
            )
        row.gallery_category = clean_cat

    db.session.commit()
    return serialize_media_asset(row), None


def delete_media_slot(
    *,
    slot_type: str,
    branch_id: int | None = None,
    hide_default: bool = False,
) -> bool:
    clean_slot = (slot_type or "").strip().lower()
    if clean_slot not in ("logo", *BRANCH_SINGLE_SLOTS):
        return False

    query = db.select(HotelMediaAsset).where(
        HotelMediaAsset.slot_type == clean_slot,
        HotelMediaAsset.is_active.is_(True),
    )
    if clean_slot == "logo":
        query = query.where(HotelMediaAsset.branch_id.is_(None))
        target_branch_id: int | None = None
    else:
        if branch_id is None:
            return False
        query = query.where(HotelMediaAsset.branch_id == branch_id)
        target_branch_id = branch_id

    rows = db.session.execute(query).scalars().all()
    if not rows and not hide_default:
        return False

    removed: list[tuple[str | None, str | None]] = []
    for row in rows:
        removed.append((row.storage_backend, row.storage_key))
        row.is_active = False

    if hide_default:
        hidden_row = HotelMediaAsset(
            asset_uuid=str(uuid.uuid4()),
            slot_type=clean_slot,
            branch_id=target_branch_id,
            gallery_category=None,
            title="",
            alt="",
            original_filename=HIDDEN_MEDIA_MARKER,
            public_id=None,
            secure_url=None,
            resource_type="image",
            mime_type="image/jpeg",
            format="jpg",
            size_bytes=0,
            storage_backend="local",
            storage_key=None,
            is_cover=False,
            sort_order=0,
            is_active=True,
        )
        db.session.add(hidden_row)

    db.session.commit()

    _delete_displaced_assets(removed)
    return True


def upsert_slot_media_metadata(
    *,
    slot_type: str,
    branch_id: int | None,
    title: str,
    alt: str | None,
    fallback_url: str,
    actor_user_id: int | None,
) -> tuple[dict[str, Any] | None, tuple[str, str, int] | None]:
    """Update or create metadata for a single slot image (including Built-in Default photos)."""
    clean_slot = (slot_type or "").strip().lower()
    if clean_slot not in ("logo", *BRANCH_SINGLE_SLOTS):
        return None, ("validation_error", "Invalid media slot_type.", 400)

    target_branch_id = None if clean_slot == "logo" else branch_id
    if clean_slot in BRANCH_SINGLE_SLOTS and target_branch_id is None:
        return None, ("validation_error", "branch_id is required for this photo slot.", 400)

    if not isinstance(title, str) or not title.strip():
        return None, ("validation_error", "Image name/title is required.", 400)
    cleaned_title = title.strip()[:120]
    cleaned_alt = (alt.strip()[:240] if isinstance(alt, str) and alt.strip() else cleaned_title)

    clean_fallback = str(fallback_url or "").strip()
    if not clean_fallback.startswith("/assets/"):
        return None, ("validation_error", "Default asset path must start with /assets/.", 400)

    query = db.select(HotelMediaAsset).where(
        HotelMediaAsset.slot_type == clean_slot,
        HotelMediaAsset.is_active.is_(True),
    )
    if target_branch_id is None:
        query = query.where(HotelMediaAsset.branch_id.is_(None))
    else:
        query = query.where(HotelMediaAsset.branch_id == target_branch_id)

    existing_rows = db.session.execute(query).scalars().all()
    active_visible = next(
        (r for r in existing_rows if r.original_filename != HIDDEN_MEDIA_MARKER),
        None,
    )
    if active_visible is not None:
        active_visible.title = cleaned_title
        if isinstance(alt, str):
            active_visible.alt = alt.strip()[:240]
        db.session.commit()
        return serialize_media_asset(active_visible), None

    for row in existing_rows:
        row.is_active = False

    new_asset = HotelMediaAsset(
        asset_uuid=str(uuid.uuid4()),
        slot_type=clean_slot,
        branch_id=target_branch_id,
        gallery_category=None,
        title=cleaned_title,
        alt=cleaned_alt,
        original_filename=Path(clean_fallback).name[:255],
        public_id=None,
        secure_url=clean_fallback,
        resource_type="image",
        mime_type="image/jpeg",
        format=Path(clean_fallback).suffix.lstrip(".") or "jpg",
        size_bytes=0,
        storage_backend="local",
        storage_key=None,
        uploaded_by=actor_user_id,
        is_cover=False,
        sort_order=0,
        is_active=True,
    )
    db.session.add(new_asset)
    db.session.commit()
    return serialize_media_asset(new_asset), None


def delete_gallery_item(*, item_id: str, allowed_branch_id: int | None = None) -> tuple[bool, bool]:
    """Return (deleted, forbidden) for a gallery item identified by asset_uuid."""
    row = db.session.execute(
        db.select(HotelMediaAsset).where(
            HotelMediaAsset.slot_type == "gallery",
            HotelMediaAsset.asset_uuid == str(item_id or "").strip(),
            HotelMediaAsset.is_active.is_(True),
        )
    ).scalar_one_or_none()

    if row is None:
        return False, False
    if allowed_branch_id is not None and row.branch_id != allowed_branch_id:
        return False, True

    old_backend, old_key = row.storage_backend, row.storage_key
    row.is_active = False
    db.session.commit()

    _delete_displaced_assets([(old_backend, old_key)])
    return True, False


def _active_media_rows(
    *,
    branch_ids: set[int] | None = None,
    active_branches_only: bool = False,
) -> list[HotelMediaAsset]:
    query = (
        db.select(HotelMediaAsset)
        .where(HotelMediaAsset.is_active.is_(True))
        .order_by(
            HotelMediaAsset.is_cover.desc(),
            HotelMediaAsset.sort_order.asc(),
            HotelMediaAsset.created_at.desc(),
            HotelMediaAsset.id.desc(),
        )
    )
    if active_branches_only:
        active_branch_ids_subq = db.select(Branch.id).where(Branch.is_active.is_(True))
        query = query.where(
            db.or_(
                HotelMediaAsset.branch_id.is_(None),
                HotelMediaAsset.branch_id.in_(active_branch_ids_subq),
            )
        )
    if branch_ids is not None:
        if branch_ids:
            query = query.where(
                db.or_(
                    HotelMediaAsset.branch_id.is_(None),
                    HotelMediaAsset.branch_id.in_(sorted(branch_ids)),
                )
            )
        else:
            query = query.where(HotelMediaAsset.branch_id.is_(None))
    return list(db.session.execute(query).scalars().all())


def collect_branch_media_storage_refs(branch_id: int) -> list[tuple[str | None, str | None]]:
    """Collect (storage_backend, storage_key) pairs for a branch before cascading DB deletion."""
    rows = db.session.execute(
        db.select(HotelMediaAsset.storage_backend, HotelMediaAsset.storage_key).where(
            HotelMediaAsset.branch_id == branch_id
        )
    ).all()
    return [(backend, key) for backend, key in rows]


def purge_branch_media_storage(refs: list[tuple[str | None, str | None]]) -> None:
    """Best-effort delete storage blobs for media rows removed by branch deletion."""
    if refs:
        _delete_displaced_assets(refs)


def get_public_media_manifest() -> dict[str, Any]:
    rows = _active_media_rows(active_branches_only=True)
    logo: dict[str, Any] | None = None
    branches_map: dict[str, dict[str, Any]] = {}
    company_gallery: list[dict[str, Any]] = []

    def _ensure_branch_bucket(b_id: int) -> dict[str, Any]:
        key = str(b_id)
        if key not in branches_map:
            branches_map[key] = {
                "branch_photo": None,
                "ac_room": None,
                "non_ac_room": None,
                "gallery": [],
            }
        return branches_map[key]

    for row in rows:
        serialized = serialize_media_asset(row)
        if serialized is None:
            continue
        if row.slot_type == "logo":
            if logo is None:
                logo = serialized
        elif row.slot_type in BRANCH_SINGLE_SLOTS and row.branch_id is not None:
            bucket = _ensure_branch_bucket(row.branch_id)
            if bucket[row.slot_type] is None:
                bucket[row.slot_type] = serialized
        elif row.slot_type == "gallery":
            if serialized.get("hidden"):
                continue
            if row.branch_id is None:
                company_gallery.append(serialized)
            else:
                bucket = _ensure_branch_bucket(row.branch_id)
                bucket["gallery"].append(serialized)

    for bucket in branches_map.values():
        cover_item = next((g for g in bucket["gallery"] if g.get("is_cover")), None)
        explicit_branch_photo = bucket["branch_photo"]
        if cover_item is not None and explicit_branch_photo is None:
            bucket["branch_photo"] = cover_item
        if explicit_branch_photo and explicit_branch_photo.get("hidden"):
            bucket["cover_photo"] = cover_item
        else:
            bucket["cover_photo"] = cover_item or explicit_branch_photo or (bucket["gallery"][0] if bucket["gallery"] else None)

    return {
        "logo": logo,
        "branches": branches_map,
        "company_gallery": company_gallery,
    }


def get_staff_media_overview(*, user_role: str, user_branch_id: int | None, branches: list[Any]) -> dict[str, Any]:
    is_owner = user_role == "owner"
    visible_branches = branches if is_owner else [b for b in branches if b.id == user_branch_id]
    visible_ids = {int(b.id) for b in visible_branches}

    rows = _active_media_rows(branch_ids=None if is_owner else visible_ids)
    logo: dict[str, Any] | None = None
    company_gallery: list[dict[str, Any]] = []
    by_branch: dict[int, dict[str, Any]] = {
        b.id: {
            "branch": {"id": b.id, "name": b.name, "code": b.code, "city": b.city},
            "branch_photo": None,
            "ac_room": None,
            "non_ac_room": None,
            "gallery": [],
        }
        for b in visible_branches
    }

    for row in rows:
        serialized = serialize_media_asset(row)
        if serialized is None:
            continue
        if row.slot_type == "logo":
            if is_owner and logo is None:
                logo = serialized
        elif row.slot_type in BRANCH_SINGLE_SLOTS and row.branch_id in by_branch:
            if by_branch[row.branch_id][row.slot_type] is None:
                by_branch[row.branch_id][row.slot_type] = serialized
        elif row.slot_type == "gallery":
            if serialized.get("hidden"):
                continue
            if row.branch_id is None:
                if is_owner:
                    company_gallery.append(serialized)
            elif row.branch_id in by_branch:
                by_branch[row.branch_id]["gallery"].append(serialized)

    for bucket in by_branch.values():
        cover_item = next((g for g in bucket["gallery"] if g.get("is_cover")), None)
        explicit_branch_photo = bucket["branch_photo"]
        if explicit_branch_photo and explicit_branch_photo.get("hidden"):
            bucket["cover_photo"] = cover_item
        else:
            bucket["cover_photo"] = cover_item or explicit_branch_photo or (bucket["gallery"][0] if bucket["gallery"] else None)

    return {
        "permissions": {
            "scope": "company" if is_owner else "branch",
            "can_manage_logo": is_owner,
            "can_manage_branch_photo": is_owner,
            "can_manage_company_gallery": is_owner,
            "assigned_branch_id": None if is_owner else user_branch_id,
        },
        "logo": logo,
        "branches": [by_branch[b.id] for b in visible_branches],
        "company_gallery": company_gallery,
    }


def resolve_media_file_path(storage_key: str) -> Path | None:
    clean_key = (storage_key or "").strip()
    if not SAFE_STORAGE_KEY_RE.match(clean_key):
        return None
    upload_root = _upload_dir().resolve()
    target = (upload_root / clean_key).resolve()
    if target.parent != upload_root or not target.is_file():
        return None
    return target


def _slot_has_supabase_asset(slot_type: str, branch_id: int | None) -> bool:
    query = db.select(HotelMediaAsset.id).where(
        HotelMediaAsset.slot_type == slot_type,
        HotelMediaAsset.storage_backend == "supabase",
        HotelMediaAsset.is_active.is_(True),
    )
    if branch_id is None:
        query = query.where(HotelMediaAsset.branch_id.is_(None))
    else:
        query = query.where(HotelMediaAsset.branch_id == branch_id)
    return db.session.execute(query.limit(1)).scalar_one_or_none() is not None


def _gallery_has_supabase_filename(original_filename: str, branch_id: int | None) -> bool:
    query = db.select(HotelMediaAsset.id).where(
        HotelMediaAsset.slot_type == "gallery",
        HotelMediaAsset.original_filename == original_filename,
        HotelMediaAsset.storage_backend == "supabase",
        HotelMediaAsset.is_active.is_(True),
    )
    if branch_id is None:
        query = query.where(HotelMediaAsset.branch_id.is_(None))
    else:
        query = query.where(HotelMediaAsset.branch_id == branch_id)
    return db.session.execute(query.limit(1)).scalar_one_or_none() is not None


def migrate_local_media_to_supabase(*, dry_run: bool = False) -> dict[str, Any]:
    """Idempotently upload existing local media overrides and built-in frontend assets to Supabase Storage."""
    if not is_supabase_media_configured():
        raise RuntimeError(
            "Supabase Storage credentials (SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY) must be configured."
        )

    branches = list(db.session.execute(db.select(Branch).order_by(Branch.id.asc())).scalars().all())
    by_code = {str(b.code or "").strip().upper(): b for b in branches}

    report: dict[str, Any] = {
        "dry_run": dry_run,
        "uploaded": [],
        "skipped": [],
        "errors": [],
        "timestamp": format_utc_iso(utcnow()),
    }

    def _upload_file_if_needed(
        *,
        path: Path,
        slot_type: str,
        branch_id: int | None,
        title: str,
        alt: str,
        gallery_category: str | None = None,
    ) -> None:
        if not path.is_file():
            report["errors"].append({"file": str(path), "reason": "missing_on_disk"})
            return

        if slot_type == "gallery":
            already = _gallery_has_supabase_filename(secure_filename(path.name), branch_id)
        else:
            already = _slot_has_supabase_asset(slot_type, branch_id)

        if already:
            report["skipped"].append({
                "slot_type": slot_type,
                "branch_id": branch_id,
                "file": path.name,
                "reason": "already_in_supabase_db",
            })
            return

        if dry_run:
            report["uploaded"].append({
                "slot_type": slot_type,
                "branch_id": branch_id,
                "file": path.name,
                "dry_run": True,
            })
            return

        raw_bytes = path.read_bytes()
        asset, err = _store_asset_record(
            raw_bytes=raw_bytes,
            original_filename=path.name,
            content_type="",
            slot_type=slot_type,
            branch_id=branch_id,
            title=title,
            alt=alt,
            gallery_category=gallery_category,
            actor_user_id=None,
        )
        if err is not None or asset is None:
            report["errors"].append({"slot_type": slot_type, "branch_id": branch_id, "file": path.name, "error": err})
        else:
            report["uploaded"].append({
                "slot_type": slot_type,
                "branch_id": branch_id,
                "file": path.name,
                "storage_key": asset.get("storage_key"),
                "url": asset.get("url"),
            })

    # 1. Migrate any custom uploads recorded in legacy media_manifest.json
    manifest_file = _legacy_manifest_path()
    if manifest_file.is_file():
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}
        upload_root = _upload_dir()
        if isinstance(manifest.get("logo"), dict) and manifest["logo"].get("storage_key"):
            entry = manifest["logo"]
            _upload_file_if_needed(
                path=upload_root / str(entry["storage_key"]),
                slot_type="logo",
                branch_id=None,
                title=str(entry.get("title") or "Hotel H Grand Logo"),
                alt=str(entry.get("alt") or "Hotel H Grand Logo"),
            )
        for b_key, b_slots in (manifest.get("branches") or {}).items():
            try:
                b_id = int(b_key)
            except (TypeError, ValueError):
                continue
            if not isinstance(b_slots, dict):
                continue
            for slot in BRANCH_SINGLE_SLOTS:
                entry = b_slots.get(slot)
                if isinstance(entry, dict) and entry.get("storage_key"):
                    _upload_file_if_needed(
                        path=upload_root / str(entry["storage_key"]),
                        slot_type=slot,
                        branch_id=b_id,
                        title=str(entry.get("title") or slot),
                        alt=str(entry.get("alt") or slot),
                    )
            for item in b_slots.get("gallery") or []:
                if isinstance(item, dict) and item.get("storage_key"):
                    _upload_file_if_needed(
                        path=upload_root / str(item["storage_key"]),
                        slot_type="gallery",
                        branch_id=b_id,
                        title=str(item.get("title") or "Branch Gallery"),
                        alt=str(item.get("alt") or "Branch Gallery"),
                        gallery_category=str(item.get("category") or "interior"),
                    )
        for item in manifest.get("company_gallery") or []:
            if isinstance(item, dict) and item.get("storage_key"):
                _upload_file_if_needed(
                    path=upload_root / str(item["storage_key"]),
                    slot_type="gallery",
                    branch_id=None,
                    title=str(item.get("title") or "Company Gallery"),
                    alt=str(item.get("alt") or "Company Gallery"),
                    gallery_category=str(item.get("category") or "interior"),
                )

    # 2. Migrate genuine built-in frontend/public/assets images idempotently
    repo_root = Path(current_app.root_path).resolve().parent.parent
    assets_dir = repo_root / "frontend" / "public" / "assets"
    if assets_dir.is_dir():
        _upload_file_if_needed(
            path=assets_dir / "hotelhgrand-logo.jpg",
            slot_type="logo",
            branch_id=None,
            title="Hotel H Grand Brand Emblem",
            alt="Hotel H Grand Hyderabad logo",
        )

        branch_specs = [
            ("HGR-HYD-01", "Hastinapuram", "reception-hastinapuram.jpg", "ac-room-hastinapuram.jpg", "non-ac-room-hastinapuram.jpg"),
            ("HGR-HYD-02", "Panjagutta", "interior-room-panjagutta.jpg", "ac-room-panjagutta.jpg", "non-ac-room-panjagutta.jpg"),
            ("HGR-HYD-03", "Hayathnagar", "reception-hayathnagar.jpg", "ac-room-hayathnagar.jpg", "non-ac-room-hayathnagar.jpg"),
        ]
        for code, label, branch_file, ac_file, non_ac_file in branch_specs:
            branch_obj = by_code.get(code)
            if branch_obj is None:
                continue
            _upload_file_if_needed(
                path=assets_dir / branch_file,
                slot_type="branch_photo",
                branch_id=branch_obj.id,
                title=f"Hotel H Grand {label}",
                alt=f"Hotel H Grand {label} property view",
            )
            _upload_file_if_needed(
                path=assets_dir / ac_file,
                slot_type="ac_room",
                branch_id=branch_obj.id,
                title=f"{label} AC Room",
                alt=f"Private air-conditioned guest room at Hotel H Grand {label}",
            )
            _upload_file_if_needed(
                path=assets_dir / non_ac_file,
                slot_type="non_ac_room",
                branch_id=branch_obj.id,
                title=f"{label} Non-AC Room",
                alt=f"Clean Non-AC guest room at Hotel H Grand {label}",
            )

        gallery_specs = [
            ("hero-hotelhgrand.webp", "Hotel H Grand Signature Lobby", "Hotel H Grand reception and luxury hospitality lobby", "interior"),
            ("interior-room-classic.jpg", "Classic Hospitality Suite", "Well-maintained guest room interior at Hotel H Grand", "interior"),
            ("interior-room-suite.jpg", "Executive Comfort Room", "Calm contemporary guest room at Hotel H Grand", "interior"),
        ]
        for fname, title, alt, cat in gallery_specs:
            _upload_file_if_needed(
                path=assets_dir / fname,
                slot_type="gallery",
                branch_id=None,
                title=title,
                alt=alt,
                gallery_category=cat,
            )

    return report
