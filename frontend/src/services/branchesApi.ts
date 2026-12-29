import { apiDelete, apiGet, apiPatch, apiPost } from "./api.ts";
import type {
  AdminBranchesListResponse,
  AdminBranchRecord,
  BranchMutationResponse,
  BranchTurnaroundSetting,
  CreateBranchPayload,
  UpdateBranchPayload,
  UpdateBranchStatusPayload,
} from "../types/api";

export interface AdminBranchListFilters {
  q?: string;
  is_active?: boolean;
}

/** List all active and inactive branches (Owner-only). */
export async function fetchAdminBranches(
  filters?: AdminBranchListFilters,
  signal?: AbortSignal
): Promise<AdminBranchRecord[]> {
  const data = await apiGet<AdminBranchesListResponse>("/branches", {
    auth: true,
    params: {
      q: filters?.q?.trim() || undefined,
      is_active: filters?.is_active !== undefined ? filters.is_active : undefined,
    },
    signal,
  });
  return data.branches;
}

/** Create a new expansion branch (Owner-only). */
export async function createAdminBranch(
  payload: CreateBranchPayload
): Promise<BranchMutationResponse> {
  return apiPost<BranchMutationResponse>("/branches", payload, { auth: true });
}

/** Update branch details while preserving core identities and IDs (Owner-only). */
export async function updateAdminBranch(
  branchId: number,
  payload: UpdateBranchPayload
): Promise<BranchMutationResponse> {
  return apiPatch<BranchMutationResponse>(`/branches/${branchId}`, payload, {
    auth: true,
  });
}

/** Activate or deactivate a branch with server-side safety guards (Owner-only). */
export async function updateAdminBranchStatus(
  branchId: number,
  payload: UpdateBranchStatusPayload
): Promise<BranchMutationResponse> {
  return apiPatch<BranchMutationResponse>(`/branches/${branchId}/status`, payload, {
    auth: true,
  });
}

/** Permanently delete an empty non-core expansion branch with strict server-side safety guards (Owner-only). */
export async function deleteAdminBranch(
  branchId: number
): Promise<{ message: string; deleted_branch_id: number }> {
  return apiDelete<{ message: string; deleted_branch_id: number }>(`/branches/${branchId}`, {
    auth: true,
  });
}

/** Fetch branch cleaning/turnaround buffer settings scoped to Owner or assigned Branch Manager. */
export async function fetchBranchTurnaroundSettings(
  branchId?: number | null,
  signal?: AbortSignal
): Promise<BranchTurnaroundSetting[]> {
  const data = await apiGet<{ branches: BranchTurnaroundSetting[] }>("/branches/turnaround", {
    auth: true,
    params: { branch_id: branchId },
    signal,
  });
  return data.branches;
}

/** Update branch cleaning/turnaround buffer in minutes (Owner: all branches; Manager: own branch). */
export async function updateBranchTurnaround(
  branchId: number,
  payload: { cleaning_buffer_minutes: number; reason?: string | null }
): Promise<{ message: string; branch: BranchTurnaroundSetting }> {
  return apiPatch<{ message: string; branch: BranchTurnaroundSetting }>(
    `/branches/${branchId}/turnaround`,
    payload,
    { auth: true }
  );
}
