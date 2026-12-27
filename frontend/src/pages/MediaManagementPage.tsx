import {
  ArrowLeft,
  ArrowRight,
  Camera,
  CheckCircle2,
  Edit3,
  ImagePlus,
  RefreshCw,
  ShieldCheck,
  Star,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { Button } from "../components/common/Button.tsx";
import { EmptyState, ErrorState, LoadingState } from "../components/common/StateFeedback.tsx";
import { useAuth } from "../context/AuthContext.tsx";
import { useHotelMedia } from "../context/MediaContext.tsx";
import { PromotionalOffersPanel } from "../components/operations/PromotionalOffersPanel.tsx";
import { useAsyncData } from "../hooks/useAsyncData.ts";
import { ApiError } from "../services/api.ts";
import {
  deleteHotelGalleryItem,
  deleteHotelMediaSlot,
  fetchStaffMediaOverview,
  reorderBranchGalleryPhotos,
  replaceBranchPhotoAsset,
  resolveBackendMediaUrl,
  setBranchGalleryCoverPhoto,
  updateHotelMediaAsset,
  updateSlotMediaMetadata,
  uploadHotelMediaAsset,
  uploadMultipleBranchGalleryPhotos,
} from "../services/mediaApi.ts";
import type { HotelMediaAsset, HotelMediaSlotType, StaffBranchMediaGroup } from "../types/api";
import { HOTEL_BRAND_ASSETS, getBranchMedia, getCategoryRoomMedia } from "../utils/hotelMedia.ts";

interface QueuedPreviewFile {
  id: string;
  file: File;
  previewUrl: string;
}

interface PhotoSlotCardProps {
  title: string;
  subtitle: string;
  currentUrl: string | null;
  isCustom: boolean;
  isHidden?: boolean;
  customAsset?: HotelMediaAsset | null;
  slotType: Exclude<HotelMediaSlotType, "gallery">;
  branchId?: number | null;
  busyKeys: Record<string, boolean>;
  onUpload: (slotType: Exclude<HotelMediaSlotType, "gallery">, file: File, branchId?: number | null) => void;
  onEdit: () => void;
  onDelete: () => void;
}

function PhotoSlotCard({
  title,
  subtitle,
  currentUrl,
  isCustom,
  isHidden = false,
  customAsset = null,
  slotType,
  branchId = null,
  busyKeys,
  onUpload,
  onEdit,
  onDelete,
}: PhotoSlotCardProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const opKey = `${slotType}:${branchId ?? "company"}`;
  const isUploading = Boolean(busyKeys[`upload:${opKey}`]);
  const isCardBusy = Boolean(
    isUploading ||
      busyKeys[`delete:${opKey}`] ||
      busyKeys[`edit-slot:${opKey}`] ||
      (customAsset ? busyKeys[`edit:${customAsset.id}`] || busyKeys[`gallery:${customAsset.id}`] : false)
  );
  const badgeLabel = isHidden ? "Removed" : isCustom ? "Custom Uploaded" : "Built-in Default";
  const badgeClass = isHidden ? "badge-warning" : isCustom ? "badge-success" : "badge-neutral";

  return (
    <div className="ops-section-card" style={{ padding: "16px", display: "flex", flexDirection: "column", gap: "12px" }}>
      <div className="override-card-top">
        <div>
          <strong style={{ fontSize: "0.975rem" }}>{title}</strong>
          <p className="rate-subtext" style={{ marginTop: "2px" }}>{subtitle}</p>
          {isCustom && customAsset?.title ? (
            <p className="rate-subtext" style={{ marginTop: "4px", fontWeight: 600 }}>
              Image Name: {customAsset.title}
            </p>
          ) : null}
        </div>
        <span className={`badge ${badgeClass}`}>
          {badgeLabel}
        </span>
      </div>

      <div
        style={{
          height: "170px",
          borderRadius: "10px",
          overflow: "hidden",
          border: "1px solid var(--color-border)",
          backgroundColor: "var(--color-surface-muted)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        {currentUrl ? (
          <img
            src={currentUrl}
            alt={title}
            style={{ width: "100%", height: "100%", objectFit: "cover" }}
          />
        ) : (
          <div style={{ textAlign: "center", padding: "16px", color: "var(--color-text-secondary)" }}>
            <Camera size={24} aria-hidden="true" />
            <div style={{ fontSize: "0.8125rem", marginTop: "6px" }}>No photo uploaded yet</div>
          </div>
        )}
      </div>

      <input
        ref={inputRef}
        type="file"
        accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
        style={{ display: "none" }}
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) {
            onUpload(slotType, file, branchId);
          }
        }}
      />

      <div className="auth-actions-row" style={{ justifyContent: "space-between", alignItems: "center" }}>
        <Button
          type="button"
          variant="primary"
          size="sm"
          disabled={isCardBusy}
          onClick={() => inputRef.current?.click()}
        >
          <Upload size={14} aria-hidden="true" />
          {isUploading ? "Uploading..." : isCustom ? "Replace Image" : "Upload Image"}
        </Button>
        {currentUrl ? (
          <div style={{ display: "inline-flex", alignItems: "center", gap: "6px", flexShrink: 0 }}>
            <button
              type="button"
              className="icon-btn"
              style={{ width: "36px", height: "36px" }}
              disabled={isCardBusy}
              onClick={onEdit}
              aria-label={`Edit ${title} image name`}
              title="Edit image name"
            >
              <Edit3 size={15} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="icon-btn ops-btn-danger-outline"
              style={{ width: "36px", height: "36px" }}
              disabled={isCardBusy}
              onClick={onDelete}
              aria-label={`Delete ${title} image`}
              title="Delete image"
            >
              <Trash2 size={15} aria-hidden="true" />
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}

interface BranchGallerySectionProps {
  group: StaffBranchMediaGroup;
  busyKeys: Record<string, boolean>;
  onPublishMultiple: (
    branchId: number,
    files: File[],
    category: "ac" | "non_ac" | "interior",
    title: string,
    isCoverFirst: boolean
  ) => Promise<boolean>;
  onSetCover: (itemId: string) => void;
  onReorder: (branchId: number, orderedIds: string[]) => void;
  onReplace: (itemId: string, file: File) => void;
  onRequestEdit: (item: HotelMediaAsset) => void;
  onRequestDelete: (item: HotelMediaAsset) => void;
}

function BranchGalleryManager({
  group,
  busyKeys,
  onPublishMultiple,
  onSetCover,
  onReorder,
  onReplace,
  onRequestEdit,
  onRequestDelete,
}: BranchGallerySectionProps) {
  const b = group.branch;
  const isPublishingMulti = Boolean(busyKeys[`multi:${b.id}`]);
  const isReordering = Boolean(busyKeys[`reorder:${b.id}`]);
  const multiInputRef = useRef<HTMLInputElement | null>(null);
  const replaceInputRef = useRef<HTMLInputElement | null>(null);
  const [replacingId, setReplacingId] = useState<string | null>(null);
  const [queued, setQueued] = useState<QueuedPreviewFile[]>([]);
  const [batchCategory, setBatchCategory] = useState<"ac" | "non_ac" | "interior">("interior");
  const [batchTitle, setBatchTitle] = useState("");
  const [firstAsCover, setFirstAsCover] = useState(group.gallery.length === 0);

  useEffect(() => {
    return () => {
      for (const item of queued) {
        URL.revokeObjectURL(item.previewUrl);
      }
    };
  }, [queued]);

  const handleQueueFiles = (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    const added: QueuedPreviewFile[] = [];
    for (let i = 0; i < Math.min(12 - queued.length, fileList.length); i++) {
      const f = fileList.item(i);
      if (f) {
        added.push({
          id: `${f.name}-${f.size}-${Date.now()}-${i}`,
          file: f,
          previewUrl: URL.createObjectURL(f),
        });
      }
    }
    setQueued((prev) => [...prev, ...added]);
  };

  const handleRemoveQueued = (id: string) => {
    setQueued((prev) => {
      const found = prev.find((q) => q.id === id);
      if (found) URL.revokeObjectURL(found.previewUrl);
      return prev.filter((q) => q.id !== id);
    });
  };

  const handlePublish = async () => {
    if (queued.length === 0) return;
    const ok = await onPublishMultiple(
      b.id,
      queued.map((q) => q.file),
      batchCategory,
      batchTitle,
      firstAsCover
    );
    if (ok) {
      for (const item of queued) {
        URL.revokeObjectURL(item.previewUrl);
      }
      setQueued([]);
      setBatchTitle("");
      setFirstAsCover(false);
    }
  };

  const handleMove = (index: number, delta: -1 | 1) => {
    const nextIdx = index + delta;
    if (nextIdx < 0 || nextIdx >= group.gallery.length) return;
    const ids = group.gallery.map((g) => g.id);
    const tmp = ids[index];
    ids[index] = ids[nextIdx];
    ids[nextIdx] = tmp;
    onReorder(b.id, ids);
  };

  return (
    <div style={{ marginTop: "var(--space-4)", paddingTop: "var(--space-4)", borderTop: "1px solid var(--color-border)" }}>
      <div className="ops-section-header" style={{ marginBottom: "12px" }}>
        <div>
          <strong style={{ fontSize: "1rem" }}>{b.name} Branch Gallery ({group.gallery.length} photo{group.gallery.length === 1 ? "" : "s"})</strong>
          <p className="ops-status-note">
            Photos added here belong strictly to {b.name} and never overwrite other branches. Preview photos before publishing, set the main branch cover photo, or reorder display order.
          </p>
        </div>
        <div className="ops-inline-badges">
          <input
            ref={multiInputRef}
            type="file"
            multiple
            accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
            style={{ display: "none" }}
            onChange={(e) => {
              handleQueueFiles(e.target.files);
              e.target.value = "";
            }}
          />
          <Button
            type="button"
            variant="gold"
            size="sm"
            disabled={isPublishingMulti}
            onClick={() => multiInputRef.current?.click()}
          >
            <ImagePlus size={15} aria-hidden="true" />
            Select Photos ({queued.length}/12)
          </Button>
        </div>
      </div>

      {/* Preview Before Publishing Queue */}
      {queued.length > 0 ? (
        <div
          className="ops-section-card"
          style={{
            marginBottom: "16px",
            backgroundColor: "var(--color-surface-muted)",
            border: "1px solid var(--palette-champagne-gold)",
          }}
        >
          <div className="ops-section-header" style={{ marginBottom: "10px" }}>
            <strong style={{ fontSize: "0.95rem" }}>Preview Before Publishing ({queued.length} ready)</strong>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={isPublishingMulti}
              onClick={() => {
                for (const q of queued) URL.revokeObjectURL(q.previewUrl);
                setQueued([]);
              }}
            >
              Clear Queue
            </Button>
          </div>
          <div className="filters-grid" style={{ marginBottom: "12px" }}>
            <div className="field-group">
              <label htmlFor={`batch-title-${b.id}`} className="field-label">Batch Caption (Optional)</label>
              <input
                id={`batch-title-${b.id}`}
                className="input"
                placeholder={`e.g., ${b.name} Lobby & Suites`}
                value={batchTitle}
                onChange={(e) => setBatchTitle(e.target.value)}
              />
            </div>
            <div className="field-group">
              <label htmlFor={`batch-cat-${b.id}`} className="field-label">Category</label>
              <select
                id={`batch-cat-${b.id}`}
                className="select"
                value={batchCategory}
                onChange={(e) => setBatchCategory(e.target.value as "ac" | "non_ac" | "interior")}
              >
                <option value="interior">Property / Exterior &amp; Lobby</option>
                <option value="ac">AC Room</option>
                <option value="non_ac">Non-AC Room</option>
              </select>
            </div>
            <label style={{ display: "flex", alignItems: "center", gap: "8px", fontSize: "0.875rem", cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={firstAsCover}
                onChange={(e) => setFirstAsCover(e.target.checked)}
              />
              Set first uploaded photo as Branch Cover
            </label>
          </div>

          <div className="grid grid-4" style={{ marginBottom: "12px" }}>
            {queued.map((item) => (
              <div key={item.id} style={{ position: "relative", borderRadius: "8px", overflow: "hidden", border: "1px solid var(--color-border)" }}>
                <img src={item.previewUrl} alt={item.file.name} style={{ width: "100%", height: "110px", objectFit: "cover", display: "block" }} />
                <button
                  type="button"
                  aria-label={`Remove ${item.file.name} from preview`}
                  onClick={() => handleRemoveQueued(item.id)}
                  style={{
                    position: "absolute",
                    top: "6px",
                    right: "6px",
                    width: "24px",
                    height: "24px",
                    borderRadius: "999px",
                    border: "none",
                    background: "rgba(15, 23, 42, 0.78)",
                    color: "#fff",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    cursor: "pointer",
                  }}
                >
                  <X size={13} />
                </button>
                <div style={{ padding: "4px 8px", fontSize: "0.75rem", background: "var(--color-surface)" }}>
                  {item.file.name}
                </div>
              </div>
            ))}
          </div>

          <Button
            type="button"
            variant="primary"
            disabled={isPublishingMulti}
            onClick={() => void handlePublish()}
          >
            <Upload size={15} aria-hidden="true" />
            {isPublishingMulti ? "Publishing to Branch..." : `Publish ${queued.length} Photo(s) to ${b.name}`}
          </Button>
        </div>
      ) : null}

      <input
        ref={replaceInputRef}
        type="file"
        accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
        style={{ display: "none" }}
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file && replacingId) {
            onReplace(replacingId, file);
          }
          setReplacingId(null);
        }}
      />

      {group.gallery.length === 0 ? (
        <p className="ops-cell-secondary">No custom branch gallery photos uploaded for {b.name} yet.</p>
      ) : (
        <div className="grid grid-3">
          {group.gallery.map((item, idx) => {
            const url = resolveBackendMediaUrl(item.thumbnail_url ?? item.url);
            const isItemBusy = Boolean(
              isReordering ||
                busyKeys[`cover:${item.id}`] ||
                busyKeys[`replace:${item.id}`] ||
                busyKeys[`edit:${item.id}`] ||
                busyKeys[`gallery:${item.id}`]
            );
            return (
              <div key={item.id} className="ops-section-card" style={{ padding: "12px", display: "flex", flexDirection: "column", gap: "8px" }}>
                <div style={{ height: "140px", borderRadius: "8px", overflow: "hidden", position: "relative" }}>
                  {url ? (
                    <img src={url} alt={item.alt || item.title} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
                  ) : null}
                  {item.is_cover ? (
                    <span
                      className="badge badge-gold"
                      style={{ position: "absolute", top: "8px", left: "8px" }}
                    >
                      <Star size={12} aria-hidden="true" />
                      Main Cover
                    </span>
                  ) : null}
                </div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "6px" }}>
                  <div style={{ minWidth: 0 }}>
                    <strong style={{ fontSize: "0.875rem", display: "block", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {item.title || `Photo #${idx + 1}`}
                    </strong>
                    <span className="ops-cell-secondary">Order #{idx + 1} · {item.category || "interior"}</span>
                  </div>
                </div>
                <div className="ops-inline-badges" style={{ gap: "6px" }}>
                  {!item.is_cover ? (
                    <Button
                      type="button"
                      variant="primary"
                      size="sm"
                      disabled={isItemBusy}
                      onClick={() => onSetCover(item.id)}
                    >
                      <Star size={12} aria-hidden="true" />
                      Set Cover
                    </Button>
                  ) : null}
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={isItemBusy}
                    onClick={() => {
                      setReplacingId(item.id);
                      replaceInputRef.current?.click();
                    }}
                  >
                    <RefreshCw size={12} aria-hidden="true" />
                    Replace
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={isItemBusy || idx === 0}
                    aria-label="Move earlier"
                    onClick={() => handleMove(idx, -1)}
                  >
                    <ArrowLeft size={12} />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={isItemBusy || idx === group.gallery.length - 1}
                    aria-label="Move later"
                    onClick={() => handleMove(idx, 1)}
                  >
                    <ArrowRight size={12} />
                  </Button>
                  <div style={{ display: "inline-flex", alignItems: "center", gap: "6px", flexShrink: 0, marginLeft: "auto" }}>
                    <button
                      type="button"
                      className="icon-btn"
                      style={{ width: "32px", height: "32px" }}
                      disabled={isItemBusy}
                      onClick={() => onRequestEdit(item)}
                      aria-label={`Edit ${item.title || "photo"} name`}
                      title="Edit image name"
                    >
                      <Edit3 size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="icon-btn ops-btn-danger-outline"
                      style={{ width: "32px", height: "32px" }}
                      disabled={isItemBusy}
                      onClick={() => onRequestDelete(item)}
                      aria-label={`Delete ${item.title || "photo"}`}
                      title="Delete image"
                    >
                      <Trash2 size={14} aria-hidden="true" />
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function MediaManagementPage() {
  const [searchParams] = useSearchParams();
  const sectionParam = searchParams.get("section");
  const { user } = useAuth();
  const { refreshMedia } = useHotelMedia();
  const isOwner = user?.role === "owner";

  const { data: overview, loading, error, reload } = useAsyncData(
    (signal) => fetchStaffMediaOverview(signal),
    []
  );

  const [selectedBranchId, setSelectedBranchId] = useState<string>("");
  const [busyKeys, setBusyKeys] = useState<Record<string, boolean>>({});
  const setOpBusy = (key: string, active: boolean) => {
    setBusyKeys((prev) => {
      if (active) {
        return { ...prev, [key]: true };
      }
      if (!prev[key]) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [galleryTitle, setGalleryTitle] = useState("");
  const [galleryCategory, setGalleryCategory] = useState<"ac" | "non_ac" | "interior">("interior");
  const galleryInputRef = useRef<HTMLInputElement | null>(null);
  const [editingMediaTarget, setEditingMediaTarget] = useState<
    | {
        kind: "asset";
        item: HotelMediaAsset;
        isGallery: boolean;
      }
    | {
        kind: "slot_default";
        slotType: Exclude<HotelMediaSlotType, "gallery">;
        branchId: number | null;
        fallbackUrl: string;
      }
    | null
  >(null);
  const [editTitleInput, setEditTitleInput] = useState("");
  const [editAltInput, setEditAltInput] = useState("");
  const [editCategoryInput, setEditCategoryInput] = useState<"ac" | "non_ac" | "interior">("interior");
  const [editError, setEditError] = useState<string | null>(null);
  const [deleteConfirmItem, setDeleteConfirmItem] = useState<HotelMediaAsset | null>(null);

  const visibleBranchGroups = useMemo(() => {
    const groups = overview?.branches ?? [];
    if (!isOwner || !selectedBranchId) return groups;
    const parsed = Number(selectedBranchId);
    return groups.filter((g) => g.branch.id === parsed);
  }, [overview?.branches, isOwner, selectedBranchId]);

  const handleUploadSlot = async (
    slotType: Exclude<HotelMediaSlotType, "gallery">,
    file: File,
    branchId?: number | null
  ) => {
    const key = `upload:${slotType}:${branchId ?? "company"}`;
    setOpBusy(key, true);
    setFeedback(null);
    try {
      const res = await uploadHotelMediaAsset({ file, slotType, branchId });
      await Promise.all([reload(), refreshMedia()]);
      setFeedback({ type: "success", text: res.message || "Image updated and live on website." });
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Unable to upload image.",
      });
    } finally {
      setOpBusy(key, false);
    }
  };

  const handleDeleteSlot = async (
    slotType: Exclude<HotelMediaSlotType, "gallery">,
    branchId?: number | null,
    hideDefault = false
  ) => {
    const key = `delete:${slotType}:${branchId ?? "company"}`;
    setOpBusy(key, true);
    setFeedback(null);
    try {
      const res = await deleteHotelMediaSlot(slotType, branchId, { hideDefault });
      await Promise.all([reload(), refreshMedia()]);
      setFeedback({ type: "success", text: res.message });
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Unable to delete image.",
      });
    } finally {
      setOpBusy(key, false);
    }
  };

  const handlePublishMultipleBranchPhotos = async (
    branchId: number,
    files: File[],
    category: "ac" | "non_ac" | "interior",
    title: string,
    isCoverFirst: boolean
  ): Promise<boolean> => {
    const key = `multi:${branchId}`;
    setOpBusy(key, true);
    setFeedback(null);
    try {
      const res = await uploadMultipleBranchGalleryPhotos({
        files,
        branchId,
        galleryCategory: category,
        title: title || undefined,
        isCoverFirst,
      });
      await Promise.all([reload(), refreshMedia()]);
      setFeedback({ type: "success", text: res.message || "Branch gallery updated cleanly." });
      return true;
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Unable to upload branch gallery photos.",
      });
      return false;
    } finally {
      setOpBusy(key, false);
    }
  };

  const handleSetCover = async (itemId: string) => {
    const key = `cover:${itemId}`;
    setOpBusy(key, true);
    setFeedback(null);
    try {
      const res = await setBranchGalleryCoverPhoto(itemId);
      await Promise.all([reload(), refreshMedia()]);
      setFeedback({ type: "success", text: res.message });
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Unable to set cover photo.",
      });
    } finally {
      setOpBusy(key, false);
    }
  };

  const handleReorder = async (branchId: number, orderedIds: string[]) => {
    const key = `reorder:${branchId}`;
    setOpBusy(key, true);
    setFeedback(null);
    try {
      const res = await reorderBranchGalleryPhotos(branchId, orderedIds);
      await Promise.all([reload(), refreshMedia()]);
      setFeedback({ type: "success", text: res.message });
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Unable to reorder branch gallery.",
      });
    } finally {
      setOpBusy(key, false);
    }
  };

  const handleReplace = async (itemId: string, file: File) => {
    const key = `replace:${itemId}`;
    setOpBusy(key, true);
    setFeedback(null);
    try {
      const res = await replaceBranchPhotoAsset(itemId, file);
      await Promise.all([reload(), refreshMedia()]);
      setFeedback({ type: "success", text: res.message });
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Unable to replace photo.",
      });
    } finally {
      setOpBusy(key, false);
    }
  };

  const handleUploadCompanyGallery = async (file: File) => {
    setOpBusy("gallery:upload", true);
    setFeedback(null);
    try {
      const res = await uploadHotelMediaAsset({
        file,
        slotType: "gallery",
        branchId: null,
        title: galleryTitle || file.name,
        galleryCategory,
      });
      setGalleryTitle("");
      await Promise.all([reload(), refreshMedia()]);
      setFeedback({ type: "success", text: res.message || "Website gallery photo added." });
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Unable to upload website gallery photo.",
      });
    } finally {
      setOpBusy("gallery:upload", false);
    }
  };

  const openEditMediaModal = (item: HotelMediaAsset, isGallery: boolean) => {
    setEditError(null);
    setEditingMediaTarget({ kind: "asset", item, isGallery });
    setEditTitleInput(item.title ?? "");
    setEditAltInput(item.alt ?? "");
    setEditCategoryInput(item.category ?? "interior");
  };

  const openEditDefaultSlotModal = (params: {
    slotType: Exclude<HotelMediaSlotType, "gallery">;
    branchId: number | null;
    fallbackUrl: string;
    defaultTitle: string;
    defaultAlt: string;
  }) => {
    setEditError(null);
    setEditingMediaTarget({
      kind: "slot_default",
      slotType: params.slotType,
      branchId: params.branchId,
      fallbackUrl: params.fallbackUrl,
    });
    setEditTitleInput(params.defaultTitle);
    setEditAltInput(params.defaultAlt);
    setEditCategoryInput("interior");
  };

  const handleSaveMediaMetadata = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!editingMediaTarget) return;
    const cleanedTitle = editTitleInput.trim();
    if (!cleanedTitle) {
      setEditError("Image name/title is required.");
      return;
    }
    const targetKey =
      editingMediaTarget.kind === "asset"
        ? `edit:${editingMediaTarget.item.id}`
        : `edit-slot:${editingMediaTarget.slotType}:${editingMediaTarget.branchId ?? "company"}`;
    setOpBusy(targetKey, true);
    setEditError(null);
    setFeedback(null);
    try {
      const res =
        editingMediaTarget.kind === "asset"
          ? await updateHotelMediaAsset(editingMediaTarget.item.id, {
              title: cleanedTitle,
              alt: editAltInput.trim(),
              ...(editingMediaTarget.isGallery ? { gallery_category: editCategoryInput } : {}),
            })
          : await updateSlotMediaMetadata(editingMediaTarget.slotType, {
              branchId: editingMediaTarget.branchId,
              title: cleanedTitle,
              alt: editAltInput.trim(),
              fallbackUrl: editingMediaTarget.fallbackUrl,
            });
      setEditingMediaTarget(null);
      await Promise.all([reload(), refreshMedia()]);
      setFeedback({ type: "success", text: res.message || "Image name updated." });
    } catch (err) {
      if (
        err instanceof ApiError &&
        err.status === 404 &&
        err.message === "The requested resource was not found."
      ) {
        setEditError(
          "Backend API route was not found (404). Please restart the running backend server (python run.py) so the updated media edit endpoint is loaded."
        );
      } else {
        setEditError(err instanceof Error ? err.message : "Unable to update image details.");
      }
    } finally {
      setOpBusy(targetKey, false);
    }
  };

  const handleConfirmDeleteGallery = async () => {
    if (!deleteConfirmItem) return;
    const key = `gallery:${deleteConfirmItem.id}`;
    setOpBusy(key, true);
    setFeedback(null);
    try {
      const res = await deleteHotelGalleryItem(deleteConfirmItem.id);
      setDeleteConfirmItem(null);
      await Promise.all([reload(), refreshMedia()]);
      setFeedback({ type: "success", text: res.message });
    } catch (err) {
      setFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Unable to remove gallery photo.",
      });
    } finally {
      setOpBusy(key, false);
    }
  };

  const showCompanyContentFirst = sectionParam === "content";

  return (
    <section className="section">
      <div className="container">
        <div className="section-header-row">
          <div className="section-header" style={{ marginBottom: 0 }}>
            <span className="eyebrow">
              {isOwner ? "Website & Branch Photography" : "Branch Photography"}
            </span>
            <h1>
              {showCompanyContentFirst
                ? "Website Content, Branding & Showcase"
                : isOwner
                  ? "Branch Photos & Website Media"
                  : "Branch Room & Gallery Photos"}
            </h1>
            <p style={{ maxWidth: "66ch" }}>
              {isOwner
                ? "Select any branch to upload multiple branch photos with preview, pick its main cover image, reorder galleries, replace photos safely, or manage company-wide branding."
                : "Upload, preview, reorder, replace, or remove room and gallery photographs strictly for your assigned branch."}
            </p>
          </div>
          <span className={`badge ${isOwner ? "badge-gold" : "badge-navy"}`}>
            <ShieldCheck size={14} aria-hidden="true" />
            {isOwner ? "Owner · All Branches" : "Manager · Assigned Branch Only"}
          </span>
        </div>

        {feedback ? (
          <div
            className={`avail-banner ${
              feedback.type === "success" ? "avail-banner-success" : "avail-banner-error"
            }`}
            role={feedback.type === "error" ? "alert" : "status"}
            style={{ marginBottom: "18px" }}
          >
            {feedback.type === "success" ? <CheckCircle2 size={16} aria-hidden="true" /> : null}
            <span>{feedback.text}</span>
          </div>
        ) : null}

        {loading && !overview ? <LoadingState label="Loading media configuration..." /> : null}
        {!loading && error ? (
          <ErrorState title="Could not load media management" message={error} onRetry={reload} />
        ) : null}

        {overview ? (
          <div className="ops-dashboard-stack">
            {isOwner && !showCompanyContentFirst ? (
              <div className="filter-bar">
                <div className="field-group" style={{ minWidth: "260px" }}>
                  <label htmlFor="media-branch-selector" className="field-label">Select Branch to Manage</label>
                  <select
                    id="media-branch-selector"
                    className="select"
                    value={selectedBranchId}
                    onChange={(e) => setSelectedBranchId(e.target.value)}
                  >
                    <option value="">All Branches ({overview.branches.length})</option>
                    {overview.branches.map((grp) => (
                      <option key={grp.branch.id} value={String(grp.branch.id)}>
                        {grp.branch.name} ({grp.branch.code})
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            ) : null}

            {!showCompanyContentFirst ? (
              visibleBranchGroups.map((group) => {
                const b = group.branch;
                const defaultBranchMedia = getBranchMedia(b);
                const defaultAcMedia = getCategoryRoomMedia(true, b);
                const defaultNonAcMedia = getCategoryRoomMedia(false, b);

                return (
                  <section key={b.id} className="ops-section-card" aria-label={`${b.name} photos`}>
                    <div className="ops-section-header">
                      <div className="ops-section-title-group">
                        <span className="eyebrow">{b.code} · {b.city}</span>
                        <h2 style={{ fontSize: "1.25rem" }}>{b.name} Branch &amp; Room Photos</h2>
                        <p className="ops-status-note">
                          PNG, JPG, or WEBP up to 5 MB (minimum 320×200px). Existing image stays intact until replacement finishes cleanly.
                        </p>
                      </div>
                    </div>

                    <div className="grid grid-3">
                      {overview.permissions.can_manage_branch_photo ? (() => {
                        const branchPhotoHidden = Boolean(group.branch_photo?.hidden && !group.cover_photo);
                        const branchPhotoUrl = branchPhotoHidden
                          ? null
                          : resolveBackendMediaUrl(group.cover_photo?.url ?? group.branch_photo?.url) ??
                            defaultBranchMedia.src;
                        const activeBranchAsset =
                          group.branch_photo && !group.branch_photo.hidden
                            ? group.branch_photo
                            : group.cover_photo && !group.cover_photo.hidden
                              ? group.cover_photo
                              : null;
                        return (
                          <PhotoSlotCard
                            key={`${b.id}-branch_photo`}
                            title="Primary Branch Exterior Slot"
                            subtitle="Default branch hero photo on Branches cards"
                            currentUrl={branchPhotoUrl}
                            isCustom={Boolean(activeBranchAsset)}
                            isHidden={branchPhotoHidden}
                            customAsset={activeBranchAsset}
                            slotType="branch_photo"
                            branchId={b.id}
                            busyKeys={busyKeys}
                            onUpload={handleUploadSlot}
                            onEdit={() => {
                              if (activeBranchAsset) {
                                openEditMediaModal(
                                  activeBranchAsset,
                                  !(group.branch_photo && !group.branch_photo.hidden) &&
                                    Boolean(group.cover_photo)
                                );
                              } else if (branchPhotoUrl) {
                                openEditDefaultSlotModal({
                                  slotType: "branch_photo",
                                  branchId: b.id,
                                  fallbackUrl: branchPhotoUrl,
                                  defaultTitle: `${b.name} Property`,
                                  defaultAlt: defaultBranchMedia.alt,
                                });
                              }
                            }}
                            onDelete={() => {
                              if (!group.branch_photo && group.cover_photo) {
                                setDeleteConfirmItem(group.cover_photo);
                              } else {
                                void handleDeleteSlot("branch_photo", b.id, true);
                              }
                            }}
                          />
                        );
                      })() : null}

                      {(() => {
                        const acHidden = Boolean(group.ac_room?.hidden);
                        const acUrl = acHidden
                          ? null
                          : resolveBackendMediaUrl(group.ac_room?.url) ?? defaultAcMedia.src;
                        const acAsset = group.ac_room && !group.ac_room.hidden ? group.ac_room : null;
                        return (
                          <PhotoSlotCard
                            key={`${b.id}-ac_room`}
                            title="AC Room Photo"
                            subtitle="Displayed on AC category listing & details"
                            currentUrl={acUrl}
                            isCustom={Boolean(acAsset)}
                            isHidden={acHidden}
                            customAsset={acAsset}
                            slotType="ac_room"
                            branchId={b.id}
                            busyKeys={busyKeys}
                            onUpload={handleUploadSlot}
                            onEdit={() => {
                              if (acAsset) {
                                openEditMediaModal(acAsset, false);
                              } else if (acUrl) {
                                openEditDefaultSlotModal({
                                  slotType: "ac_room",
                                  branchId: b.id,
                                  fallbackUrl: acUrl,
                                  defaultTitle: `${b.name} AC Room`,
                                  defaultAlt: defaultAcMedia.alt,
                                });
                              }
                            }}
                            onDelete={() => void handleDeleteSlot("ac_room", b.id, true)}
                          />
                        );
                      })()}

                      {(() => {
                        const nonAcHidden = Boolean(group.non_ac_room?.hidden);
                        const nonAcUrl = nonAcHidden
                          ? null
                          : resolveBackendMediaUrl(group.non_ac_room?.url) ?? defaultNonAcMedia.src;
                        const nonAcAsset =
                          group.non_ac_room && !group.non_ac_room.hidden ? group.non_ac_room : null;
                        return (
                          <PhotoSlotCard
                            key={`${b.id}-non_ac_room`}
                            title="Non-AC Room Photo"
                            subtitle="Displayed on Non-AC category listing & details"
                            currentUrl={nonAcUrl}
                            isCustom={Boolean(nonAcAsset)}
                            isHidden={nonAcHidden}
                            customAsset={nonAcAsset}
                            slotType="non_ac_room"
                            branchId={b.id}
                            busyKeys={busyKeys}
                            onUpload={handleUploadSlot}
                            onEdit={() => {
                              if (nonAcAsset) {
                                openEditMediaModal(nonAcAsset, false);
                              } else if (nonAcUrl) {
                                openEditDefaultSlotModal({
                                  slotType: "non_ac_room",
                                  branchId: b.id,
                                  fallbackUrl: nonAcUrl,
                                  defaultTitle: `${b.name} Non-AC Room`,
                                  defaultAlt: defaultNonAcMedia.alt,
                                });
                              }
                            }}
                            onDelete={() => void handleDeleteSlot("non_ac_room", b.id, true)}
                          />
                        );
                      })()}
                    </div>

                    <BranchGalleryManager
                      group={group}
                      busyKeys={busyKeys}
                      onPublishMultiple={handlePublishMultipleBranchPhotos}
                      onSetCover={(id) => void handleSetCover(id)}
                      onReorder={(bId, ids) => void handleReorder(bId, ids)}
                      onReplace={(id, f) => void handleReplace(id, f)}
                      onRequestEdit={(asset) => openEditMediaModal(asset, true)}
                      onRequestDelete={(item) => setDeleteConfirmItem(item)}
                    />
                  </section>
                );
              })
            ) : null}

            {overview.permissions.can_manage_logo ? (
              <PromotionalOffersPanel
                isOwner={isOwner}
                branches={overview.branches.map((g) => g.branch)}
                assignedBranchId={user?.branch_id ?? null}
                assignedBranchName={user?.branch?.name ?? null}
              />
            ) : null}

            {overview.permissions.can_manage_logo ? (
              <section className="ops-section-card" aria-labelledby="branding-logo-heading">
                <div className="ops-section-header">
                  <div className="ops-section-title-group">
                    <span className="eyebrow">Company Brand Identity</span>
                    <h2 id="branding-logo-heading" style={{ fontSize: "1.25rem" }}>
                      Website &amp; Company Logo
                    </h2>
                    <p className="ops-status-note">
                      PNG, JPG, or WEBP up to 5 MB (minimum 64×64px). Shown in navigation, footer, and booking checkout.
                    </p>
                  </div>
                </div>
                <div style={{ maxWidth: "420px" }}>
                  {(() => {
                    const logoHidden = Boolean(overview.logo?.hidden);
                    const logoUrl = logoHidden
                      ? null
                      : resolveBackendMediaUrl(overview.logo?.url) ?? HOTEL_BRAND_ASSETS.logo;
                    const logoAsset = overview.logo && !overview.logo.hidden ? overview.logo : null;
                    return (
                      <PhotoSlotCard
                        key="company-logo"
                        title="HotelHGrand Official Logo"
                        subtitle="Displayed across public site & executive portals"
                        currentUrl={logoUrl}
                        isCustom={Boolean(logoAsset)}
                        isHidden={logoHidden}
                        customAsset={logoAsset}
                        slotType="logo"
                        busyKeys={busyKeys}
                        onUpload={handleUploadSlot}
                        onEdit={() => {
                          if (logoAsset) {
                            openEditMediaModal(logoAsset, false);
                          } else if (logoUrl) {
                            openEditDefaultSlotModal({
                              slotType: "logo",
                              branchId: null,
                              fallbackUrl: logoUrl,
                              defaultTitle: "HotelHGrand Official Logo",
                              defaultAlt: "HotelHGrand logo",
                            });
                          }
                        }}
                        onDelete={() => void handleDeleteSlot("logo", null, true)}
                      />
                    );
                  })()}
                </div>
              </section>
            ) : null}

            {overview.permissions.can_manage_company_gallery ? (
              <section className="ops-section-card" aria-labelledby="company-gallery-heading">
                <div className="ops-section-header">
                  <div className="ops-section-title-group">
                    <span className="eyebrow">Website Showcase</span>
                    <h2 id="company-gallery-heading" style={{ fontSize: "1.25rem" }}>
                      Company-Wide Website Gallery
                    </h2>
                    <p className="ops-status-note">
                      Add brand-level photos featured across public homepage and showcase strips. For branch-specific photos, use each branch&apos;s gallery above.
                    </p>
                  </div>
                </div>

                <div className="filters-grid" style={{ marginBottom: "18px" }}>
                  <div className="field-group">
                    <label htmlFor="media-gallery-title" className="field-label">Photo Title / Caption</label>
                    <input
                      id="media-gallery-title"
                      type="text"
                      className="input"
                      placeholder="e.g., Executive Reception Lounge"
                      value={galleryTitle}
                      onChange={(e) => setGalleryTitle(e.target.value)}
                    />
                  </div>
                  <div className="field-group">
                    <label htmlFor="media-gallery-cat" className="field-label">Category</label>
                    <select
                      id="media-gallery-cat"
                      className="select"
                      value={galleryCategory}
                      onChange={(e) => setGalleryCategory(e.target.value as "ac" | "non_ac" | "interior")}
                    >
                      <option value="interior">Property / Interior</option>
                      <option value="ac">AC Room</option>
                      <option value="non_ac">Non-AC Room</option>
                    </select>
                  </div>
                  <div className="filters-actions">
                    <input
                      ref={galleryInputRef}
                      type="file"
                      accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
                      style={{ display: "none" }}
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        e.target.value = "";
                        if (file) void handleUploadCompanyGallery(file);
                      }}
                    />
                    <Button
                      type="button"
                      variant="gold"
                      disabled={Boolean(busyKeys["gallery:upload"])}
                      onClick={() => galleryInputRef.current?.click()}
                    >
                      <ImagePlus size={16} aria-hidden="true" />
                      {busyKeys["gallery:upload"] ? "Uploading..." : "Upload Website Photo"}
                    </Button>
                  </div>
                </div>

                {(overview.company_gallery?.length ?? 0) === 0 ? (
                  <EmptyState
                    icon={<Camera size={22} />}
                    title="No custom company gallery photos uploaded yet"
                    message="Built-in verified property photography continues displaying on the public showcase until custom photos are added."
                  />
                ) : (
                  <div className="grid grid-3">
                    {overview.company_gallery.map((item) => {
                      const resolved = resolveBackendMediaUrl(item.thumbnail_url ?? item.url);
                      const isCompanyItemBusy = Boolean(
                        busyKeys[`edit:${item.id}`] || busyKeys[`gallery:${item.id}`]
                      );
                      return (
                        <div key={item.id} className="ops-section-card" style={{ padding: "12px" }}>
                          <div style={{ height: "150px", borderRadius: "8px", overflow: "hidden", marginBottom: "10px" }}>
                            {resolved ? (
                              <img src={resolved} alt={item.alt || item.title} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
                            ) : null}
                          </div>
                          <div className="override-card-top" style={{ alignItems: "center", gap: "10px" }}>
                            <div style={{ minWidth: 0, flex: 1 }}>
                              <strong style={{ fontSize: "0.9rem", display: "block" }}>
                                {item.title || "Gallery Photo"}
                              </strong>
                              <div className="rate-subtext">Hotel H Grand Website</div>
                            </div>
                            <div style={{ display: "inline-flex", alignItems: "center", gap: "6px", flexShrink: 0 }}>
                              <button
                                type="button"
                                className="icon-btn"
                                style={{ width: "34px", height: "34px" }}
                                disabled={isCompanyItemBusy}
                                onClick={() => openEditMediaModal(item, true)}
                                aria-label={`Edit ${item.title || "gallery photo"} name`}
                                title="Edit image name"
                              >
                                <Edit3 size={15} aria-hidden="true" />
                              </button>
                              <button
                                type="button"
                                className="icon-btn ops-btn-danger-outline"
                                style={{ width: "34px", height: "34px" }}
                                disabled={isCompanyItemBusy}
                                onClick={() => setDeleteConfirmItem(item)}
                                aria-label={`Delete ${item.title || "gallery photo"}`}
                                title="Delete image"
                              >
                                <Trash2 size={15} aria-hidden="true" />
                              </button>
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            ) : null}
          </div>
        ) : null}

        {/* Edit Image Name & Details Modal */}
        {editingMediaTarget ? (() => {
          const activeEditKey =
            editingMediaTarget.kind === "asset"
              ? `edit:${editingMediaTarget.item.id}`
              : `edit-slot:${editingMediaTarget.slotType}:${editingMediaTarget.branchId ?? "company"}`;
          const isSavingEdit = Boolean(busyKeys[activeEditKey]);
          return (
          <div
            className="modal-backdrop"
            role="presentation"
            onClick={(e) => {
              if (e.target === e.currentTarget && !isSavingEdit) {
                setEditingMediaTarget(null);
              }
            }}
          >
            <div className="modal-dialog modal-dialog-md" role="dialog" aria-modal="true" aria-labelledby="edit-photo-title">
              <div className="modal-header">
                <div>
                  <span className="eyebrow">Update Photo Details</span>
                  <h2 id="edit-photo-title" style={{ fontSize: "1.25rem" }}>Edit Image Name</h2>
                </div>
                <button
                  type="button"
                  className="icon-btn"
                  onClick={() => setEditingMediaTarget(null)}
                  disabled={isSavingEdit}
                  aria-label="Close"
                >
                  &times;
                </button>
              </div>
              <form onSubmit={handleSaveMediaMetadata} className="modal-body" noValidate>
                {editError ? (
                  <div className="avail-banner avail-banner-error" role="alert">
                    {editError}
                  </div>
                ) : null}

                <div className="field-group">
                  <label htmlFor="edit-media-title" className="field-label">Image Name / Title *</label>
                  <input
                    id="edit-media-title"
                    type="text"
                    maxLength={120}
                    className="input"
                    value={editTitleInput}
                    onChange={(e) => setEditTitleInput(e.target.value)}
                    disabled={isSavingEdit}
                    required
                  />
                </div>

                <div className="field-group">
                  <label htmlFor="edit-media-alt" className="field-label">Alt Description (Accessibility)</label>
                  <input
                    id="edit-media-alt"
                    type="text"
                    maxLength={240}
                    className="input"
                    value={editAltInput}
                    onChange={(e) => setEditAltInput(e.target.value)}
                    disabled={isSavingEdit}
                  />
                </div>

                {editingMediaTarget.kind === "asset" && editingMediaTarget.isGallery ? (
                  <div className="field-group">
                    <label htmlFor="edit-media-category" className="field-label">Category</label>
                    <select
                      id="edit-media-category"
                      className="select"
                      value={editCategoryInput}
                      onChange={(e) =>
                        setEditCategoryInput(e.target.value as "ac" | "non_ac" | "interior")
                      }
                      disabled={isSavingEdit}
                    >
                      <option value="interior">Property / Interior &amp; Lobby</option>
                      <option value="ac">AC Room</option>
                      <option value="non_ac">Non-AC Room</option>
                    </select>
                  </div>
                ) : null}

                <div className="modal-footer">
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => setEditingMediaTarget(null)}
                    disabled={isSavingEdit}
                  >
                    Cancel
                  </Button>
                  <Button type="submit" variant="primary" disabled={isSavingEdit}>
                    {isSavingEdit ? "Saving..." : "Save Image Details"}
                  </Button>
                </div>
              </form>
            </div>
          </div>
          );
        })() : null}

        {/* Delete Photo Confirmation Modal */}
        {deleteConfirmItem ? (() => {
          const isDeletingGallery = Boolean(busyKeys[`gallery:${deleteConfirmItem.id}`]);
          return (
          <div className="modal-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget && !isDeletingGallery) setDeleteConfirmItem(null); }}>
            <div className="modal-dialog modal-dialog-md" role="dialog" aria-modal="true" aria-labelledby="delete-photo-title">
              <div className="modal-header">
                <div>
                  <span className="eyebrow">Confirm Removal</span>
                  <h2 id="delete-photo-title" style={{ fontSize: "1.25rem" }}>Delete Photo?</h2>
                </div>
                <button type="button" className="icon-btn" onClick={() => setDeleteConfirmItem(null)} disabled={isDeletingGallery} aria-label="Close">&times;</button>
              </div>
              <div className="modal-body">
                <p className="ops-status-note">
                  Are you sure you want to permanently remove <strong>{deleteConfirmItem.title || "this photo"}</strong> from the gallery?
                </p>
                <div className="modal-footer">
                  <Button type="button" variant="ghost" onClick={() => setDeleteConfirmItem(null)} disabled={isDeletingGallery}>Cancel</Button>
                  <Button type="button" variant="secondary" className="ops-btn-danger" onClick={() => void handleConfirmDeleteGallery()} disabled={isDeletingGallery}>
                    {isDeletingGallery ? "Deleting..." : "Confirm Delete Photo"}
                  </Button>
                </div>
              </div>
            </div>
          </div>
          );
        })() : null}
      </div>
    </section>
  );
}
