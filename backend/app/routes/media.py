from flask import Blueprint, current_app, jsonify, request, send_file

from app.auth.decorators import get_current_user, roles_required
from app.extensions import db
from app.models import Branch
from app.routes.helpers import (
    enforce_rate_limit_buckets,
    get_client_ip,
    get_json_body,
    json_error,
    parse_bool,
    parse_int,
    parse_rate_limit_int,
)
from app.services.audit_service import record_admin_audit
from app.services.hotel_media_service import (
    BRANCH_SINGLE_SLOTS,
    GALLERY_CATEGORIES,
    SLOT_TYPES,
    delete_gallery_item,
    delete_media_slot,
    get_active_media_asset_by_uuid,
    get_public_media_manifest,
    get_staff_media_overview,
    reorder_branch_gallery_items,
    resolve_media_file_path,
    set_branch_gallery_cover,
    update_media_asset_metadata,
    upload_media_asset,
    upsert_slot_media_metadata,
)

media_bp = Blueprint("media", __name__, url_prefix="/api")


def _enforce_public_media_rate_limit():
    if not current_app.config.get("PUBLIC_DISCOVERY_RATE_LIMIT_ENABLED", True):
        return None
    window_seconds = parse_rate_limit_int("PUBLIC_DISCOVERY_RATE_LIMIT_WINDOW_SECONDS", 60)
    ip_limit = parse_rate_limit_int("PUBLIC_DISCOVERY_RATE_LIMIT_IP_MAX_REQUESTS", 120)
    return enforce_rate_limit_buckets(
        "public_media_rate_limiter",
        [(f"public_media:ip:{get_client_ip()}", ip_limit, window_seconds)],
        message="Too many media requests. Please wait a moment and try again.",
    )


@media_bp.route("/public/media", methods=["GET"])
def public_media_manifest():
    """Return active public branding, branch room photos, and gallery images."""
    limit_err = _enforce_public_media_rate_limit()
    if limit_err is not None:
        return limit_err
    return jsonify({"media": get_public_media_manifest()}), 200


@media_bp.route("/public/media/files/<string:storage_key>", methods=["GET"])
def serve_public_media_file(storage_key: str):
    """Serve a validated uploaded hotel image safely without directory traversal."""
    limit_err = _enforce_public_media_rate_limit()
    if limit_err is not None:
        return limit_err
    path = resolve_media_file_path(storage_key)
    if path is None:
        return json_error("not_found", "Media file was not found.", 404)

    ext = path.suffix.lower()
    mime = (
        "image/png"
        if ext == ".png"
        else "image/webp"
        if ext == ".webp"
        else "image/jpeg"
    )
    response = send_file(path, mimetype=mime, as_attachment=False, conditional=True)
    response.headers.setdefault("Cache-Control", "public, max-age=3600")
    return response


@media_bp.route("/media", methods=["GET"])
@roles_required("owner", "branch_manager")
def get_media_management():
    """Return Owner company-wide or Branch Manager branch-scoped media overview."""
    current_user = get_current_user()
    branches = (
        db.session.execute(
            db.select(Branch)
            .where(Branch.is_active.is_(True))
            .order_by(Branch.id.asc())
        )
        .scalars()
        .all()
    )
    if current_user.role == "branch_manager" and current_user.branch_id is None:
        return json_error("forbidden", "Branch manager account is missing branch assignment.", 403)

    overview = get_staff_media_overview(
        user_role=current_user.role,
        user_branch_id=current_user.branch_id,
        branches=branches,
    )
    return jsonify({"media": overview}), 200


@media_bp.route("/media/upload", methods=["POST"])
@roles_required("owner", "branch_manager")
def upload_hotel_media():
    """Upload or replace a hotel branding, room, branch, or gallery image with strict RBAC."""
    current_user = get_current_user()
    is_owner = current_user.role == "owner"

    slot_type = (request.form.get("slot_type") or "").strip().lower()
    if slot_type not in SLOT_TYPES:
        return json_error(
            "validation_error",
            f"slot_type must be one of: {', '.join(SLOT_TYPES)}.",
            400,
        )

    if not is_owner:
        if current_user.branch_id is None:
            return json_error("forbidden", "Branch manager account is missing branch assignment.", 403)
        if slot_type == "logo":
            return json_error("forbidden", "Only the Owner can manage the company logo.", 403)
        if slot_type == "branch_photo":
            return json_error("forbidden", "Only the Owner can manage branch exterior photos.", 403)

    raw_branch_id = request.form.get("branch_id")
    parsed_branch_id: int | None = None
    if raw_branch_id is not None and str(raw_branch_id).strip() != "":
        parsed_branch_id, b_err = parse_int(raw_branch_id, "branch_id", required=True, minimum=1)
        if b_err is not None:
            return b_err

    if slot_type in BRANCH_SINGLE_SLOTS and parsed_branch_id is None:
        return json_error("validation_error", "branch_id is required for this photo slot.", 400)

    if not is_owner:
        if slot_type == "gallery" and parsed_branch_id is None:
            return json_error(
                "forbidden",
                "Branch managers can only upload gallery photos for their assigned branch.",
                403,
            )
        if parsed_branch_id != current_user.branch_id:
            return json_error(
                "forbidden",
                "You can only upload or modify photos for your assigned branch.",
                403,
            )

    if parsed_branch_id is not None:
        branch = db.session.get(Branch, parsed_branch_id)
        if branch is None or not branch.is_active:
            return json_error("branch_not_found", "Target active branch was not found.", 404)

    gallery_category = request.form.get("gallery_category")
    if gallery_category and gallery_category.strip().lower() not in GALLERY_CATEGORIES:
        return json_error(
            "validation_error",
            f"gallery_category must be one of: {', '.join(GALLERY_CATEGORIES)}.",
            400,
        )

    is_cover_flag = str(request.form.get("is_cover") or "").strip().lower() in {"1", "true", "yes"}
    uploaded_files = [f for f in request.files.getlist("files") if f and getattr(f, "filename", None)]
    single_file = request.files.get("file")
    if single_file is not None and getattr(single_file, "filename", None):
        if not uploaded_files:
            uploaded_files = [single_file]

    if not uploaded_files:
        return json_error("validation_error", "At least one image file is required.", 400)

    if len(uploaded_files) > 1 and slot_type != "gallery":
        return json_error(
            "validation_error",
            "Multiple file upload is supported only for gallery photo uploads.",
            400,
        )
    if len(uploaded_files) > 12:
        return json_error("validation_error", "Upload at most 12 photos in a single batch.", 400)

    created_assets = []
    for idx, file_obj in enumerate(uploaded_files):
        asset, upload_err = upload_media_asset(
            file_storage=file_obj,
            slot_type=slot_type,
            branch_id=parsed_branch_id,
            title=request.form.get("title"),
            alt=request.form.get("alt"),
            gallery_category=gallery_category,
            actor_user_id=current_user.id,
            is_cover=is_cover_flag and idx == 0,
        )
        if upload_err is not None:
            code, msg, status = upload_err
            if created_assets:
                return (
                    jsonify(
                        {
                            "error": code,
                            "message": f"Uploaded {len(created_assets)} image(s), then failed: {msg}",
                            "assets": created_assets,
                        }
                    ),
                    status,
                )
            return json_error(code, msg, status)
        created_assets.append(asset)

    record_admin_audit(
        actor_user_id=current_user.id,
        action_type="media_uploaded",
        target_type="media",
        target_id=created_assets[0]["id"],
        branch_id=parsed_branch_id,
        summary=f"Uploaded {len(created_assets)} {slot_type} image(s)" + (f" for branch #{parsed_branch_id}" if parsed_branch_id else "") + ".",
    )
    db.session.commit()

    return (
        jsonify(
            {
                "message": (
                    f"{len(created_assets)} images uploaded successfully."
                    if len(created_assets) > 1
                    else "Image uploaded successfully."
                ),
                "asset": created_assets[0],
                "assets": created_assets,
            }
        ),
        201,
    )


@media_bp.route("/media/slots/<string:slot_type>", methods=["DELETE"])
@roles_required("owner", "branch_manager")
def delete_hotel_media_slot(slot_type: str):
    """Delete a custom branding/branch/room photo override and revert to built-in default."""
    current_user = get_current_user()
    is_owner = current_user.role == "owner"
    clean_slot = slot_type.strip().lower()
    if clean_slot not in ("logo", *BRANCH_SINGLE_SLOTS):
        return json_error("validation_error", "Invalid media slot_type.", 400)

    if not is_owner:
        if current_user.branch_id is None:
            return json_error("forbidden", "Branch manager account is missing branch assignment.", 403)
        if clean_slot in ("logo", "branch_photo"):
            return json_error("forbidden", "Only the Owner can remove this media slot.", 403)

    branch_id: int | None = None
    if clean_slot in BRANCH_SINGLE_SLOTS:
        branch_id, b_err = parse_int(request.args.get("branch_id"), "branch_id", required=True, minimum=1)
        if b_err is not None:
            return b_err
        if not is_owner and branch_id != current_user.branch_id:
            return json_error("forbidden", "You can only modify media for your assigned branch.", 403)

    hide_default = str(request.args.get("hide_default") or "").strip().lower() in {"1", "true", "yes"}
    deleted = delete_media_slot(
        slot_type=clean_slot,
        branch_id=branch_id,
        hide_default=hide_default,
    )
    if not deleted:
        return json_error("not_found", "No custom uploaded photo exists for this slot.", 404)
    return jsonify(
        {
            "message": (
                "Photo removed successfully."
                if hide_default
                else "Custom photo removed; default asset restored."
            )
        }
    ), 200


@media_bp.route("/media/slots/<string:slot_type>/metadata", methods=["PUT", "POST"])
@roles_required("owner", "branch_manager")
def upsert_hotel_media_slot_metadata(slot_type: str):
    """Persist updated image name/title & alt text for a built-in default or custom slot image."""
    current_user = get_current_user()
    is_owner = current_user.role == "owner"
    clean_slot = slot_type.strip().lower()
    if clean_slot not in ("logo", *BRANCH_SINGLE_SLOTS):
        return json_error("validation_error", "Invalid media slot_type.", 400)

    if not is_owner:
        if current_user.branch_id is None:
            return json_error("forbidden", "Branch manager account is missing branch assignment.", 403)
        if clean_slot in ("logo", "branch_photo"):
            return json_error("forbidden", "Only the Owner can edit this media slot.", 403)

    payload, err = get_json_body()
    if err is not None:
        return err

    branch_id: int | None = None
    if clean_slot in BRANCH_SINGLE_SLOTS:
        branch_id, b_err = parse_int(payload.get("branch_id"), "branch_id", required=True, minimum=1)
        if b_err is not None:
            return b_err
        if not is_owner and branch_id != current_user.branch_id:
            return json_error("forbidden", "You can only modify media for your assigned branch.", 403)

    asset, meta_err = upsert_slot_media_metadata(
        slot_type=clean_slot,
        branch_id=branch_id,
        title=payload.get("title") or "",
        alt=payload.get("alt") if "alt" in payload else None,
        fallback_url=payload.get("fallback_url") or "",
        actor_user_id=current_user.id,
    )
    if meta_err is not None:
        code, msg, status = meta_err
        return json_error(code, msg, status)

    record_admin_audit(
        actor_user_id=current_user.id,
        action_type="media_updated",
        target_type="media",
        target_id=asset["id"],
        branch_id=branch_id,
        summary=f"Updated {clean_slot} image name to '{asset['title']}'.",
    )
    db.session.commit()
    return jsonify({"message": "Image details updated successfully.", "asset": asset}), 200


@media_bp.route("/media/gallery/<string:item_id>", methods=["DELETE"])
@roles_required("owner", "branch_manager")
def delete_hotel_gallery_photo(item_id: str):
    """Delete a custom gallery photo with strict Owner/Branch Manager RBAC."""
    current_user = get_current_user()
    allowed_branch_id = None if current_user.role == "owner" else current_user.branch_id
    if current_user.role == "branch_manager" and allowed_branch_id is None:
        return json_error("forbidden", "Branch manager account is missing branch assignment.", 403)

    deleted, forbidden = delete_gallery_item(
        item_id=item_id.strip(),
        allowed_branch_id=allowed_branch_id,
    )
    if forbidden:
        return json_error("forbidden", "You can only delete gallery photos for your assigned branch.", 403)
    if not deleted:
        return json_error("not_found", "Gallery photo was not found.", 404)
    record_admin_audit(
        actor_user_id=current_user.id,
        action_type="media_deleted",
        target_type="media",
        target_id=item_id.strip(),
        branch_id=allowed_branch_id,
        summary=f"Deleted gallery photo {item_id.strip()}.",
    )
    db.session.commit()
    return jsonify({"message": "Gallery photo deleted successfully."}), 200


@media_bp.route("/media/branch-photos/<string:item_id>/cover", methods=["PATCH"])
@roles_required("owner", "branch_manager")
def mark_branch_gallery_cover(item_id: str):
    """Set a branch gallery photo as the branch main/cover image cleanly."""
    current_user = get_current_user()
    target = get_active_media_asset_by_uuid(item_id.strip())
    if target is None or target.slot_type != "gallery" or target.branch_id is None:
        return json_error("not_found", "Branch gallery photo was not found.", 404)

    if current_user.role != "owner" and target.branch_id != current_user.branch_id:
        return json_error("forbidden", "You can only modify photos for your assigned branch.", 403)

    updated, err = set_branch_gallery_cover(item_id=target.asset_uuid, branch_id=target.branch_id)
    if err is not None:
        code, msg, status = err
        return json_error(code, msg, status)

    record_admin_audit(
        actor_user_id=current_user.id,
        action_type="branch_cover_photo_updated",
        target_type="media",
        target_id=target.asset_uuid,
        branch_id=target.branch_id,
        summary=f"Set photo {target.asset_uuid} as cover image for branch #{target.branch_id}.",
    )
    db.session.commit()
    return jsonify({"message": "Branch cover photo updated.", "asset": updated}), 200


@media_bp.route("/media/branch-photos/reorder", methods=["PATCH"])
@roles_required("owner", "branch_manager")
def reorder_branch_photos():
    """Persist display sort_order for a single branch's gallery photos."""
    current_user = get_current_user()
    payload, err = get_json_body()
    if err is not None:
        return err

    branch_id, b_err = parse_int(payload.get("branch_id"), "branch_id", required=True, minimum=1)
    if b_err is not None:
        return b_err

    if current_user.role != "owner" and branch_id != current_user.branch_id:
        return json_error("forbidden", "You can only reorder photos for your assigned branch.", 403)

    raw_ids = payload.get("asset_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return json_error("validation_error", "asset_ids must be a non-empty list of photo IDs.", 400)

    ordered, r_err = reorder_branch_gallery_items(branch_id=branch_id, asset_ids=raw_ids)
    if r_err is not None:
        code, msg, status = r_err
        return json_error(code, msg, status)

    return jsonify({"message": "Branch photo order updated.", "gallery": ordered}), 200


@media_bp.route("/media/branch-photos/<string:item_id>/replace", methods=["POST"])
@roles_required("owner", "branch_manager")
def replace_branch_photo(item_id: str):
    """Upload a replacement photo first; delete the displaced photo only after DB commit."""
    current_user = get_current_user()
    target = get_active_media_asset_by_uuid(item_id.strip())
    if target is None:
        return json_error("not_found", "Media photo was not found.", 404)

    is_owner = current_user.role == "owner"
    if not is_owner:
        if target.slot_type in ("logo", "branch_photo") or target.branch_id != current_user.branch_id:
            return json_error("forbidden", "You do not have permission to replace this photo.", 403)

    file_obj = request.files.get("file")
    new_asset, upload_err = upload_media_asset(
        file_storage=file_obj,
        slot_type=target.slot_type,
        branch_id=target.branch_id,
        title=request.form.get("title") or target.title,
        alt=request.form.get("alt") or target.alt,
        gallery_category=request.form.get("gallery_category") or target.gallery_category,
        actor_user_id=current_user.id,
        is_cover=bool(target.is_cover),
        sort_order=target.sort_order,
        replace_asset_uuid=target.asset_uuid,
    )
    if upload_err is not None:
        code, msg, status = upload_err
        return json_error(code, msg, status)

    record_admin_audit(
        actor_user_id=current_user.id,
        action_type="media_replaced",
        target_type="media",
        target_id=new_asset["id"],
        branch_id=target.branch_id,
        summary=f"Replaced photo {target.asset_uuid} with {new_asset['id']}.",
    )
    db.session.commit()
    return jsonify({"message": "Photo replaced successfully.", "asset": new_asset}), 200


@media_bp.route("/media/<string:item_id>", methods=["PATCH", "PUT"])
@roles_required("owner", "branch_manager")
def update_hotel_media_metadata(item_id: str):
    """Update editable name/title, alt text, or gallery category on a branch/company image."""
    current_user = get_current_user()
    target = get_active_media_asset_by_uuid(item_id.strip())
    if target is None:
        return json_error("not_found", "Media photo was not found.", 404)

    is_owner = current_user.role == "owner"
    if not is_owner:
        if target.slot_type in ("logo", "branch_photo") or target.branch_id != current_user.branch_id:
            return json_error(
                "forbidden",
                "You do not have permission to edit this photo's details.",
                403,
            )

    payload, err = get_json_body()
    if err is not None:
        return err

    if not any(k in payload for k in ("title", "alt", "gallery_category")):
        return json_error(
            "validation_error",
            "Provide at least one field to update: title, alt, or gallery_category.",
            400,
        )

    updated, upd_err = update_media_asset_metadata(
        item_id=target.asset_uuid,
        title=payload.get("title") if "title" in payload else None,
        alt=payload.get("alt") if "alt" in payload else None,
        gallery_category=payload.get("gallery_category") if "gallery_category" in payload else None,
    )
    if upd_err is not None:
        code, msg, status = upd_err
        return json_error(code, msg, status)

    record_admin_audit(
        actor_user_id=current_user.id,
        action_type="media_updated",
        target_type="media",
        target_id=target.asset_uuid,
        branch_id=target.branch_id,
        summary=f"Updated image metadata for {target.asset_uuid}.",
    )
    db.session.commit()
    return jsonify({"message": "Image details updated successfully.", "asset": updated}), 200
