import { apiGet, apiPatch, apiPost } from "./api.ts";
import type {
  AdminAuditLogRecord,
  BranchManagerDetailResponse,
  BranchManagerRecord,
  BranchManagersListResponse,
  CreateBranchManagerPayload,
  CreateBranchManagerResponse,
  OwnerAccountSummary,
  OwnerInvitationRecord,
  PaginationMeta,
  UpdateBranchManagerPayload,
  UpdateBranchManagerResponse,
} from "../types/api";

export interface BranchManagerListFilters {
  branch_id?: number | null;
  is_active?: boolean | null;
  q?: string;
}

/** Fetch all branch manager accounts (Owner-only). */
export async function fetchBranchManagers(
  filters?: BranchManagerListFilters,
  signal?: AbortSignal
): Promise<BranchManagerRecord[]> {
  const data = await apiGet<BranchManagersListResponse>("/auth/branch-managers", {
    params: {
      branch_id: filters?.branch_id,
      is_active: filters?.is_active,
      q: filters?.q?.trim() || undefined,
    },
    auth: true,
    signal,
  });
  return data.branch_managers;
}

/** Fetch an individual branch manager's details (Owner-only). */
export async function fetchBranchManager(
  managerId: number,
  signal?: AbortSignal
): Promise<BranchManagerRecord> {
  const data = await apiGet<BranchManagerDetailResponse>(
    `/auth/branch-managers/${managerId}`,
    {
      auth: true,
      signal,
    }
  );
  return data.branch_manager;
}

/** Provision a new branch manager account for an active branch (Owner-only). */
export async function createBranchManager(
  payload: CreateBranchManagerPayload
): Promise<CreateBranchManagerResponse> {
  return apiPost<CreateBranchManagerResponse>("/auth/branch-managers", payload, {
    auth: true,
  });
}

/** Update a branch manager's name, email, phone, or assigned branch (Owner-only). */
export async function updateBranchManager(
  managerId: number,
  payload: UpdateBranchManagerPayload
): Promise<UpdateBranchManagerResponse> {
  return apiPatch<UpdateBranchManagerResponse>(
    `/auth/branch-managers/${managerId}`,
    payload,
    { auth: true }
  );
}

/** Activate or deactivate a branch manager account (Owner-only). */
export async function updateBranchManagerStatus(
  managerId: number,
  isActive: boolean,
  options?: { reason?: string; reassign_branch_id?: number | null }
): Promise<UpdateBranchManagerResponse> {
  return apiPatch<UpdateBranchManagerResponse>(
    `/auth/branch-managers/${managerId}/status`,
    {
      is_active: isActive,
      ...(options?.reason ? { reason: options.reason } : {}),
      ...(options?.reassign_branch_id ? { reassign_branch_id: options.reassign_branch_id } : {}),
    },
    { auth: true }
  );
}

/** Explicitly revoke all active JWT sessions for a branch manager (Owner-only). */
export async function revokeBranchManagerSessions(
  managerId: number,
  reason?: string
): Promise<UpdateBranchManagerResponse> {
  return apiPost<UpdateBranchManagerResponse>(
    `/auth/branch-managers/${managerId}/revoke-sessions`,
    reason ? { reason } : {},
    { auth: true }
  );
}

export async function resetBranchManagerPassword(
  managerId: number,
  payload?: {
    new_password?: string;
    confirm_password?: string;
    temporary_password?: string;
    require_password_change?: boolean;
  }
): Promise<{
  message: string;
  branch_manager: BranchManagerRecord;
  temporary_password?: string;
  supabase_synced?: boolean;
}> {
  return apiPost<{
    message: string;
    branch_manager: BranchManagerRecord;
    temporary_password?: string;
    supabase_synced?: boolean;
  }>(`/auth/branch-managers/${managerId}/reset-password`, payload ?? {}, { auth: true });
}

export async function fetchOwnersAndInvitations(signal?: AbortSignal): Promise<{
  owners: OwnerAccountSummary[];
  invitations: OwnerInvitationRecord[];
  summary: {
    total_owners: number;
    active_owners: number;
    pending_invitations: number;
  };
}> {
  return apiGet("/auth/owners", { auth: true, signal });
}

export async function inviteOwnerAccount(payload: {
  full_name: string;
  email: string;
}): Promise<{
  message: string;
  invitation: OwnerInvitationRecord;
  email_sent: boolean;
  manual_invite_url?: string;
  delivery_note?: string;
}> {
  return apiPost("/auth/owners/invite", payload, { auth: true });
}

export async function revokeOwnerInvitation(invitationId: number): Promise<{
  message: string;
  invitation: OwnerInvitationRecord;
}> {
  return apiPost(`/auth/owners/invitations/${invitationId}/revoke`, {}, { auth: true });
}

export async function deactivateOwnerAccount(
  ownerId: number,
  reason?: string
): Promise<{ message: string; owner: OwnerAccountSummary }> {
  return apiPost(`/auth/owners/${ownerId}/deactivate`, reason ? { reason } : {}, { auth: true });
}

export async function activateOwnerAccount(
  ownerId: number
): Promise<{ message: string; owner: OwnerAccountSummary }> {
  return apiPost(`/auth/owners/${ownerId}/activate`, {}, { auth: true });
}

export async function revokeOwnerSessions(
  ownerId: number
): Promise<{ message: string; owner: OwnerAccountSummary }> {
  return apiPost(`/auth/owners/${ownerId}/revoke-sessions`, {}, { auth: true });
}

export async function validateOwnerInvitationToken(token: string): Promise<{
  valid: boolean;
  invitation: {
    email: string;
    full_name: string;
    expires_at: string | null;
  };
}> {
  return apiPost("/auth/owner-invitations/validate", { token });
}

export async function acceptOwnerInvitation(payload: {
  token: string;
  full_name?: string;
  password: string;
  confirm_password: string;
}): Promise<{ message: string; user: OwnerAccountSummary }> {
  return apiPost("/auth/owner-invitations/accept", payload);
}

export async function fetchAdminAuditLogs(
  filters?: { action_type?: string; target_type?: string; page?: number; limit?: number },
  signal?: AbortSignal
): Promise<{ audit_logs: AdminAuditLogRecord[]; pagination: PaginationMeta }> {
  return apiGet("/auth/owners/audit-logs", {
    auth: true,
    params: {
      action_type: filters?.action_type || undefined,
      target_type: filters?.target_type || undefined,
      page: filters?.page,
      limit: filters?.limit,
    },
    signal,
  });
}
