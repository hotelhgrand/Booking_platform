import { API_BASE_URL, apiDelete, apiGet, apiPatch, apiPost, apiPut } from "./api.ts";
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
  branchId?: number | null,
  options?: { hideDefault?: boolean }
): Promise<{ message: string }> {
  const params: Record<string, string | number> = {};
  if (branchId !== undefined && branchId !== null) {
    params.branch_id = branchId;
  }
  if (options?.hideDefault) {
    params.hide_default = "1";
  }
  return apiDelete<{ message: string }>(`/media/slots/${encodeURIComponent(slotType)}`, {
    params: Object.keys(params).length > 0 ? params : undefined,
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

export interface UpdateHotelMediaPayload {
  title?: string;
  alt?: string;
  gallery_category?: "ac" | "non_ac" | "interior";
}

export async function updateHotelMediaAsset(
  itemId: string,
  payload: UpdateHotelMediaPayload
): Promise<{ message: string; asset: HotelMediaAsset }> {
  return apiPatch<{ message: string; asset: HotelMediaAsset }>(
    `/media/${encodeURIComponent(itemId)}`,
    payload,
    { auth: true }
  );
}

export async function updateSlotMediaMetadata(
  slotType: Exclude<HotelMediaSlotType, "gallery">,
  payload: {
    branchId?: number | null;
    title: string;
    alt?: string;
    fallbackUrl: string;
  }
): Promise<{ message: string; asset: HotelMediaAsset }> {
  return apiPut<{ message: string; asset: HotelMediaAsset }>(
    `/media/slots/${encodeURIComponent(slotType)}/metadata`,
    {
      ...(payload.branchId !== undefined && payload.branchId !== null
        ? { branch_id: payload.branchId }
        : {}),
      title: payload.title,
      alt: payload.alt,
      fallback_url: payload.fallbackUrl,
    },
    { auth: true }
  );
}
