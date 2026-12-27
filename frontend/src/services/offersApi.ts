import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from "./api";
import type {
  CreatePromotionalOfferPayload,
  PromotionalOfferRecord,
  UpdatePromotionalOfferPayload,
} from "../types/api";

export interface StaffOffersFilters {
  branch_id?: number | null;
  is_active?: boolean | null;
}

export async function fetchStaffPromotionalOffers(
  filters?: StaffOffersFilters,
  signal?: AbortSignal
): Promise<PromotionalOfferRecord[]> {
  const data = await apiGet<{ offers: PromotionalOfferRecord[] }>("/offers", {
    auth: true,
    params: {
      branch_id: filters?.branch_id,
      is_active: filters?.is_active,
    },
    signal,
  });
  return data.offers;
}

export async function createStaffPromotionalOffer(
  payload: CreatePromotionalOfferPayload
): Promise<PromotionalOfferRecord> {
  const data = await apiPost<{ message: string; offer: PromotionalOfferRecord }>(
    "/offers",
    payload,
    { auth: true }
  );
  return data.offer;
}

export async function updateStaffPromotionalOffer(
  offerId: number,
  payload: UpdatePromotionalOfferPayload
): Promise<PromotionalOfferRecord> {
  const data = await apiPut<{ message: string; offer: PromotionalOfferRecord }>(
    `/offers/${offerId}`,
    payload,
    { auth: true }
  );
  return data.offer;
}

export async function toggleStaffPromotionalOfferStatus(
  offerId: number,
  isActive: boolean
): Promise<PromotionalOfferRecord> {
  const data = await apiPatch<{ message: string; offer: PromotionalOfferRecord }>(
    `/offers/${offerId}/status`,
    { is_active: isActive },
    { auth: true }
  );
  return data.offer;
}

export async function deleteStaffPromotionalOffer(offerId: number): Promise<void> {
  await apiDelete<{ message: string }>(`/offers/${offerId}`, { auth: true });
}
