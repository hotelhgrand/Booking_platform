import { API_BASE_URL, apiDelete, apiGet, apiPatch, apiPost } from "./api.ts";
import type {
  HotelMediaAsset,
  HotelMediaSlotType,
  PublicMediaManifest,
  StaffMediaOverview,
} from "../types/api";

const API_ORIGIN = API_BASE_URL.replace(/\/api$/, "");

export function resolveBackendMediaUrl(rawUrl: string | null | undefined): string | null {
  if (!rawUrl) {
    return null;
  }
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return null;
  }
  if (/^https?:\/\//i.test(trimmed)) {
    return trimmed;
  }
  if (trimmed.startsWith("/api/")) {
    return `${API_ORIGIN}${trimmed}`;
  }
  return trimmed;
}

const CLOUDINARY_UPLOAD_SEGMENT = "/image/upload/";

/**
 * Generate a Cloudinary responsive srcset using automatic format/quality transforms.
 * Returns undefined for non-Cloudinary URLs so local assets stay untouched.
 */
export function buildResponsiveCloudinarySrcSet(
  rawUrl: string | null | undefined,
  widths: readonly number[] = [480, 800, 1200]
): string | undefined {
  const resolved = resolveBackendMediaUrl(rawUrl);
  if (!resolved || !/^https:\/\/res\.cloudinary\.com\//i.test(resolved)) {
    return undefined;
  }
  const idx = resolved.indexOf(CLOUDINARY_UPLOAD_SEGMENT);
  if (idx === -1) {
    return undefined;
  }
  const prefix = resolved.slice(0, idx + CLOUDINARY_UPLOAD_SEGMENT.length);
  const rest = resolved.slice(idx + CLOUDINARY_UPLOAD_SEGMENT.length);
  // Skip double-injecting if a transformation segment is already present before version/public_id.
  if (rest.startsWith("f_auto") || rest.startsWith("c_")) {
    return undefined;
  }
  return widths
    .filter((w) => Number.isFinite(w) && w > 0)
    .map((w) => `${prefix}f_auto,q_auto,w_${Math.round(w)}/${rest} ${Math.round(w)}w`)
    .join(", ");
}

export async function fetchPublicMediaManifest(signal?: AbortSignal): Promise<PublicMediaManifest> {
  const data = await apiGet<{ media: PublicMediaManifest }>("/public/media", { signal });
  return data.media;
}

export async function fetchStaffMediaOverview(signal?: AbortSignal): Promise<StaffMediaOverview> {
  const data = await apiGet<{ media: StaffMediaOverview }>("/media", {
    auth: true,
    signal,
  });
  return data.media;
}

export interface UploadHotelMediaParams {
  file: File;
  slotType: HotelMediaSlotType;
  branchId?: number | null;
  title?: string;
  alt?: string;
  galleryCategory?: "ac" | "non_ac" | "interior";
}

export async function uploadHotelMediaAsset({
  file,
  slotType,
  branchId,
  title,
  alt,
  galleryCategory,
}: UploadHotelMediaParams): Promise<{ message: string; asset: HotelMediaAsset }> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("slot_type", slotType);
  if (branchId !== undefined && branchId !== null) {
    formData.append("branch_id", String(branchId));
  }
  if (title?.trim()) {
    formData.append("title", title.trim());
  }
  if (alt?.trim()) {
    formData.append("alt", alt.trim());
  }
  if (galleryCategory) {
    formData.append("gallery_category", galleryCategory);
  }
  return apiPost<{ message: string; asset: HotelMediaAsset }>("/media/upload", formData, {
    auth: true,
  });
}

export async function deleteHotelMediaSlot(
  slotType: Exclude<HotelMediaSlotType, "gallery">,
  branchId?: number | null
): Promise<{ message: string }> {
  return apiDelete<{ message: string }>(`/media/slots/${encodeURIComponent(slotType)}`, {
    params: branchId !== undefined && branchId !== null ? { branch_id: branchId } : undefined,
    auth: true,
  });
}

export async function deleteHotelGalleryItem(itemId: string): Promise<{ message: string }> {
  return apiDelete<{ message: string }>(`/media/gallery/${encodeURIComponent(itemId)}`, {
    auth: true,
  });
}

export async function uploadMultipleBranchGalleryPhotos(params: {
  files: File[];
  branchId: number;
  title?: string;
  alt?: string;
  galleryCategory?: "ac" | "non_ac" | "interior";
  isCoverFirst?: boolean;
}): Promise<{ message: string; asset: HotelMediaAsset; assets: HotelMediaAsset[] }> {
  const formData = new FormData();
  for (const file of params.files) {
    formData.append("files", file);
  }
  formData.append("slot_type", "gallery");
  formData.append("branch_id", String(params.branchId));
  if (params.title?.trim()) {
    formData.append("title", params.title.trim());
  }
  if (params.alt?.trim()) {
    formData.append("alt", params.alt.trim());
  }
  if (params.galleryCategory) {
    formData.append("gallery_category", params.galleryCategory);
  }
  if (params.isCoverFirst) {
    formData.append("is_cover", "true");
  }
  return apiPost("/media/upload", formData, { auth: true });
}

export async function setBranchGalleryCoverPhoto(
  itemId: string
): Promise<{ message: string; asset: HotelMediaAsset }> {
  return apiPatch(`/media/branch-photos/${encodeURIComponent(itemId)}/cover`, {}, { auth: true });
}

export async function reorderBranchGalleryPhotos(
  branchId: number,
  assetIds: string[]
): Promise<{ message: string; gallery: HotelMediaAsset[] }> {
  return apiPatch(
    "/media/branch-photos/reorder",
    { branch_id: branchId, asset_ids: assetIds },
    { auth: true }
  );
}

export async function replaceBranchPhotoAsset(
  itemId: string,
  file: File,
  options?: { title?: string; alt?: string }
): Promise<{ message: string; asset: HotelMediaAsset }> {
  const formData = new FormData();
  formData.append("file", file);
  if (options?.title?.trim()) {
    formData.append("title", options.title.trim());
  }
  if (options?.alt?.trim()) {
    formData.append("alt", options.alt.trim());
  }
  return apiPost(`/media/branch-photos/${encodeURIComponent(itemId)}/replace`, formData, {
    auth: true,
  });
}
