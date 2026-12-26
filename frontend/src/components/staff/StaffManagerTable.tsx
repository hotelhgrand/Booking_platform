import { Building2, Edit3, Eye, KeyRound, Power, UserPlus, Users } from "lucide-react";
import type { BranchManagerRecord, PublicBranch } from "../../types/api";
import {
  formatManagerBranchLabel,
  formatManagerCreatedDate,
} from "../../utils/staffManagement.ts";
import { ActionMenu } from "../common/ActionMenu.tsx";
import { Button } from "../common/Button.tsx";
import { EmptyState, ErrorState, LoadingState } from "../common/StateFeedback.tsx";

export interface StaffManagerTableProps {
  managers: readonly BranchManagerRecord[];
  branches: readonly PublicBranch[];
  loading?: boolean;
  error?: string | null;
  hasActiveFilters?: boolean;
  busyManagerId?: number | null;
  onRetry?: () => void;
  onClearFilters?: () => void;
  onCreateClick?: () => void;
  onViewDetails: (manager: BranchManagerRecord) => void;
  onResetPassword?: (manager: BranchManagerRecord) => void;
  onEdit: (manager: BranchManagerRecord) => void;
  onRequestStatusToggle: (manager: BranchManagerRecord) => void;
}

export function StaffManagerTable({
  managers,
  branches,
  loading = false,
  error = null,
  hasActiveFilters = false,
  busyManagerId = null,
  onRetry,
  onClearFilters,
  onCreateClick,
  onViewDetails,
  onResetPassword,
  onEdit,
  onRequestStatusToggle,
}: StaffManagerTableProps) {
  return (
    <section className="ops-section-card" aria-labelledby="staff-managers-heading">
      <div className="ops-section-header">
        <div className="ops-section-title-group">
          <span className="eyebrow">Branch Leadership Directory</span>
          <h2 id="staff-managers-heading" style={{ fontSize: "1.25rem" }}>
            Branch Managers
          </h2>
          <p className="ops-status-note">
            View branch assignments, update manager details, and control account access across all HotelHGrand branches.
          </p>
        </div>

        <div className="ops-inline-badges">
          <span className="badge badge-navy">
            {managers.length} manager{managers.length === 1 ? "" : "s"}
          </span>
        </div>
      </div>

      {loading ? (
        <div className="ops-state-slot">
          <LoadingState label="Loading branch managers..." />
        </div>
      ) : null}

      {!loading && error ? (
        <div className="ops-state-slot">
          <ErrorState
            title="Unable to load branch managers"
            message={error}
            onRetry={onRetry}
          />
        </div>
      ) : null}

      {!loading && !error && managers.length === 0 ? (
        <div className="ops-state-slot">
          <EmptyState
            icon={<Users size={24} />}
            title={hasActiveFilters ? "No matching branch managers" : "No branch managers yet"}
            message={
              hasActiveFilters
                ? "No branch manager accounts matched your active search, branch, or status filters."
                : "Create your first branch manager account to delegate branch operations and room status management."
            }
            action={
              hasActiveFilters && onClearFilters ? (
                <Button variant="secondary" size="sm" onClick={onClearFilters}>
                  Clear filters
                </Button>
              ) : onCreateClick ? (
                <Button variant="primary" size="sm" onClick={onCreateClick}>
                  <UserPlus size={15} aria-hidden="true" />
                  Add Branch Manager
                </Button>
              ) : undefined
            }
          />
        </div>
      ) : null}

      {!loading && !error && managers.length > 0 ? (
        <>
          {/* Desktop & Tablet Compact Table */}
          <div className="ops-table-card ops-desktop-table-only">
            <div
              className="ops-table-wrap"
              tabIndex={0}
              role="region"
              aria-label="Branch managers directory table"
            >
              <table className="ops-table ops-table-compact">
                <thead>
                  <tr>
                    <th scope="col">Name &amp; Email</th>
                    <th scope="col">Branch &amp; Role</th>
                    <th scope="col">Status</th>
                    <th scope="col">Created</th>
                    <th scope="col" className="ops-cell-num">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {managers.map((manager) => {
                    const branchInfo = formatManagerBranchLabel(manager, branches);
                    const createdLabel = formatManagerCreatedDate(manager.created_at);
                    const isBusy = busyManagerId === manager.id;
                    const menuItems = [
                      {
                        id: "view",
                        label: "View",
                        icon: <Eye size={14} />,
                        onSelect: () => onViewDetails(manager),
                      },
                      {
                        id: "edit",
                        label: "Edit",
                        icon: <Edit3 size={14} />,
                        onSelect: () => onEdit(manager),
                      },
                      {
                        id: "reset",
                        label: "Reset Password",
                        icon: <KeyRound size={14} />,
                        onSelect: () => (onResetPassword ?? onViewDetails)(manager),
                      },
                      {
                        id: "toggle-status",
                        label: isBusy
                          ? "Updating..."
                          : manager.is_active
                            ? "Deactivate"
                            : "Activate",
                        icon: <Power size={14} />,
                        danger: manager.is_active,
                        onSelect: () => onRequestStatusToggle(manager),
                      },
                    ];

                    return (
                      <tr key={manager.id}>
                        <td>
                          <div className="ops-cell-primary">{manager.full_name}</div>
                          <div className="ops-cell-secondary ops-cell-mono">{manager.email}</div>
                          {manager.phone ? (
                            <div className="ops-cell-secondary">{manager.phone}</div>
                          ) : null}
                        </td>
                        <td>
                          <div className="ops-cell-primary">{branchInfo.name}</div>
                          <div className="ops-cell-secondary">
                            Branch Manager{branchInfo.meta ? ` · ${branchInfo.meta}` : ""}
                          </div>
                        </td>
                        <td>
                          <span
                            className={`badge ${
                              manager.is_active ? "badge-success" : "badge-danger"
                            }`}
                          >
                            {manager.is_active ? "Active" : "Inactive"}
                          </span>
                        </td>
                        <td>{createdLabel}</td>
                        <td className="ops-cell-num">
                          <div
                            className="ops-inline-badges"
                            style={{ justifyContent: "flex-end", gap: "6px" }}
                          >
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={isBusy}
                              onClick={() => onViewDetails(manager)}
                              aria-label={`View details for ${manager.full_name}`}
                            >
                              <Eye size={14} aria-hidden="true" />
                              View
                            </Button>
                            <ActionMenu
                              label={`More actions for ${manager.full_name}`}
                              disabled={isBusy}
                              items={menuItems}
                            />
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {/* Mobile Responsive Compact Card List */}
          <div className="ops-mobile-list" role="list" aria-label="Branch managers list">
            {managers.map((manager) => {
              const branchInfo = formatManagerBranchLabel(manager, branches);
              const createdLabel = formatManagerCreatedDate(manager.created_at);
              const isBusy = busyManagerId === manager.id;
              const menuItems = [
                {
                  id: "view",
                  label: "View",
                  icon: <Eye size={14} />,
                  onSelect: () => onViewDetails(manager),
                },
                {
                  id: "edit",
                  label: "Edit",
                  icon: <Edit3 size={14} />,
                  onSelect: () => onEdit(manager),
                },
                {
                  id: "reset",
                  label: "Reset Password",
                  icon: <KeyRound size={14} />,
                  onSelect: () => (onResetPassword ?? onViewDetails)(manager),
                },
                {
                  id: "toggle-status",
                  label: isBusy
                    ? "Updating..."
                    : manager.is_active
                      ? "Deactivate"
                      : "Activate",
                  icon: <Power size={14} />,
                  danger: manager.is_active,
                  onSelect: () => onRequestStatusToggle(manager),
                },
              ];

              return (
                <article key={manager.id} className="ops-mobile-row-card" role="listitem">
                  <div className="ops-mobile-row-header">
                    <div style={{ minWidth: 0 }}>
                      <div className="ops-cell-primary">{manager.full_name}</div>
                      <div
                        className="ops-cell-secondary ops-cell-mono"
                        style={{ overflowWrap: "anywhere" }}
                      >
                        {manager.email}
                      </div>
                    </div>
                    <div className="ops-inline-badges" style={{ flexShrink: 0 }}>
                      <span
                        className={`badge ${manager.is_active ? "badge-success" : "badge-danger"}`}
                      >
                        {manager.is_active ? "Active" : "Inactive"}
                      </span>
                      <ActionMenu
                        label={`More actions for ${manager.full_name}`}
                        disabled={isBusy}
                        items={menuItems}
                      />
                    </div>
                  </div>

                  <div className="ops-mobile-meta-grid">
                    <div>
                      <div className="ops-cell-secondary">Branch &amp; Role</div>
                      <div
                        style={{
                          display: "inline-flex",
                          alignItems: "center",
                          gap: "5px",
                          fontWeight: 600,
                        }}
                      >
                        <Building2 size={13} aria-hidden="true" />
                        <span>{branchInfo.name}</span>
                      </div>
                      <div className="ops-cell-secondary">
                        Branch Manager{branchInfo.meta ? ` · ${branchInfo.meta}` : ""}
                      </div>
                    </div>
                    <div>
                      <div className="ops-cell-secondary">Created · Phone</div>
                      <div style={{ fontWeight: 600 }}>{createdLabel}</div>
                      {manager.phone ? (
                        <div className="ops-cell-secondary">{manager.phone}</div>
                      ) : null}
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        </>
      ) : null}
    </section>
  );
}
