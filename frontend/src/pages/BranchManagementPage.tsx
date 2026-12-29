import {
  Building2,
  CheckCircle2,
  Edit3,
  ExternalLink,
  Lock,
  MapPin,
  Phone,
  Plus,
  Power,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import { useCallback, useMemo, useState } from "react";
import { BranchDeleteConfirmModal } from "../components/branches/BranchDeleteConfirmModal.tsx";
import { BranchFormModal } from "../components/branches/BranchFormModal.tsx";
import { BranchStatusConfirmModal } from "../components/branches/BranchStatusConfirmModal.tsx";
import { ActionMenu, type ActionMenuItem } from "../components/common/ActionMenu.tsx";
import { Button } from "../components/common/Button.tsx";
import { EmptyState, ErrorState, LoadingState } from "../components/common/StateFeedback.tsx";
import { OperationsKpiGrid, type OperationsKpiItem } from "../components/operations/OperationsKpiGrid.tsx";
import { useAuth } from "../context/AuthContext.tsx";
import { useAsyncData } from "../hooks/useAsyncData.ts";
import {
  deleteAdminBranch,
  fetchAdminBranches,
  updateAdminBranchStatus,
} from "../services/branchesApi.ts";
import type { AdminBranchRecord, AuthUser } from "../types/api";
import { filterAdminBranches, summarizeAdminBranches } from "../utils/branches.ts";

export interface BranchManagementViewProps {
  user: AuthUser | null;
  branches: readonly AdminBranchRecord[];
  loading: boolean;
  error: string | null;
  searchQuery: string;
  statusFilter: "" | "active" | "inactive";
  feedbackBanner: { type: "success" | "error"; message: string } | null;
  formModalOpen: boolean;
  editingBranch: AdminBranchRecord | null;
  statusConfirmBranch: AdminBranchRecord | null;
  statusSubmitting: boolean;
  statusError: string | null;
  deleteConfirmBranch?: AdminBranchRecord | null;
  deleteSubmitting?: boolean;
  deleteError?: string | null;
  onSearchQueryChange: (value: string) => void;
  onStatusFilterChange: (value: "" | "active" | "inactive") => void;
  onResetFilters: () => void;
  onRefresh: () => void;
  onDismissBanner: () => void;
  onOpenCreate: () => void;
  onOpenEdit: (branch: AdminBranchRecord) => void;
  onCloseFormModal: () => void;
  onFormSaved: (branch: AdminBranchRecord, message: string) => void;
  onRequestStatusToggle: (branch: AdminBranchRecord) => void;
  onConfirmStatusToggle: () => void;
  onCancelStatusToggle: () => void;
  onRequestDelete?: (branch: AdminBranchRecord) => void;
  onConfirmDelete?: () => void;
  onCancelDelete?: () => void;
}

export function BranchManagementView({
  user,
  branches,
  loading,
  error,
  searchQuery,
  statusFilter,
  feedbackBanner,
  formModalOpen,
  editingBranch,
  statusConfirmBranch,
  statusSubmitting,
  statusError,
  deleteConfirmBranch = null,
  deleteSubmitting = false,
  deleteError = null,
  onSearchQueryChange,
  onStatusFilterChange,
  onResetFilters,
  onRefresh,
  onDismissBanner,
  onOpenCreate,
  onOpenEdit,
  onCloseFormModal,
  onFormSaved,
  onRequestStatusToggle,
  onConfirmStatusToggle,
  onCancelStatusToggle,
  onRequestDelete,
  onConfirmDelete,
  onCancelDelete,
}: BranchManagementViewProps) {
  const orderedBranches = useMemo(
    () => [...branches].sort((a, b) => a.id - b.id),
    [branches]
  );

  const displayOrderById = useMemo(() => {
    const map = new Map<number, number>();
    orderedBranches.forEach((branch, index) => {
      map.set(branch.id, index + 1);
    });
    return map;
  }, [orderedBranches]);

  const filteredBranches = useMemo(
    () => filterAdminBranches(orderedBranches, { q: searchQuery, status: statusFilter }),
    [orderedBranches, searchQuery, statusFilter]
  );

  const stats = useMemo(() => summarizeAdminBranches(orderedBranches), [orderedBranches]);
  const hasFilters = Boolean(searchQuery.trim() || statusFilter);

  const buildBranchActionItems = (branch: AdminBranchRecord): ActionMenuItem[] => {
    const items: ActionMenuItem[] = [
      {
        id: "toggle-status",
        label: branch.is_active ? "Deactivate Branch" : "Activate Branch",
        icon: <Power size={14} />,
        onSelect: () => onRequestStatusToggle(branch),
      },
    ];
    if (onRequestDelete) {
      items.push({
        id: "delete",
        label: "Delete Branch",
        icon: <Trash2 size={14} />,
        danger: true,
        onSelect: () => onRequestDelete(branch),
      });
    }
    return items;
  };

  const kpis: OperationsKpiItem[] = [
    {
      id: "br-total",
      label: "Total Branches",
      value: stats.total,
      description: "All registered HotelHGrand properties",
      accent: "navy",
      icon: <Building2 size={18} aria-hidden="true" />,
    },
    {
      id: "br-active",
      label: "Active Branches",
      value: stats.active,
      description: "Open for public discovery and bookings",
      accent: "gold",
      icon: <CheckCircle2 size={18} aria-hidden="true" />,
    },
    {
      id: "br-rooms",
      label: "Active Rooms",
      value: stats.totalActiveRooms,
      description: "Total active rooms across properties",
      accent: "navy",
      icon: <MapPin size={18} aria-hidden="true" />,
    },
    {
      id: "br-managers",
      label: "Active Managers",
      value: stats.totalActiveManagers,
      description: "Assigned active branch managers",
      accent: "gold",
      icon: <Power size={18} aria-hidden="true" />,
    },
  ];

  return (
    <section className="section">
      <div className="container">
        <div className="section-header-row">
          <div className="section-header" style={{ marginBottom: 0 }}>
            <span className="eyebrow">Owner Property Administration</span>
            <h1>Branch Management</h1>
            <p className="ops-status-note">
              Manage HotelHGrand properties, contact details, Google Maps links, and safe activation
              lifecycle while preserving core branch IDs and historical records.
            </p>
            {user ? (
              <div className="ops-inline-badges" style={{ marginTop: "var(--space-2)" }}>
                <span className="badge badge-gold">
                  <ShieldCheck size={13} aria-hidden="true" />
                  Owner · {user.full_name}
                </span>
              </div>
            ) : null}
          </div>

          <div className="ops-inline-badges">
            <Button variant="secondary" size="sm" onClick={onRefresh} disabled={loading}>
              <RefreshCw size={14} aria-hidden="true" />
              Refresh
            </Button>
            <Button variant="primary" size="sm" onClick={onOpenCreate}>
              <Plus size={14} aria-hidden="true" />
              New Branch
            </Button>
          </div>
        </div>

        <div className="ops-dashboard-stack" style={{ marginTop: "var(--space-4)" }}>
          {feedbackBanner ? (
            <div
              className={`avail-banner ${
                feedbackBanner.type === "success" ? "avail-banner-success" : "avail-banner-error"
              }`}
              role={feedbackBanner.type === "error" ? "alert" : "status"}
            >
              <span>{feedbackBanner.message}</span>
              <button
                type="button"
                className="icon-btn"
                onClick={onDismissBanner}
                aria-label="Dismiss message"
              >
                <X size={15} aria-hidden="true" />
              </button>
            </div>
          ) : null}

          <OperationsKpiGrid columns={4} items={kpis} ariaLabel="Branch portfolio KPIs" />

          <section className="ops-section-card" aria-label="Branch filters and directory">
            <div className="br-filter-toolbar">
              <div className="field-group br-filter-search">
                <label htmlFor="br-search-input" className="field-label">
                  Search Branch
                </label>
                <div className="br-search-input-wrap">
                  <Search size={15} className="br-search-icon" aria-hidden="true" />
                  <input
                    id="br-search-input"
                    type="search"
                    className="input br-search-input"
                    placeholder="Search by name, code, city, or phone..."
                    value={searchQuery}
                    onChange={(e) => onSearchQueryChange(e.target.value)}
                  />
                </div>
              </div>

              <div className="field-group br-filter-status">
                <label htmlFor="br-status-filter" className="field-label">
                  Status
                </label>
                <select
                  id="br-status-filter"
                  className="select"
                  value={statusFilter}
                  onChange={(e) =>
                    onStatusFilterChange(e.target.value as "" | "active" | "inactive")
                  }
                >
                  <option value="">All statuses ({orderedBranches.length})</option>
                  <option value="active">Active only ({stats.active})</option>
                  <option value="inactive">Inactive only ({stats.inactive})</option>
                </select>
              </div>

              <div className="br-filter-meta">
                <span className="ops-status-note">
                  Showing <strong>{filteredBranches.length}</strong> of{" "}
                  <strong>{orderedBranches.length}</strong> branch
                  {orderedBranches.length === 1 ? "" : "es"}
                </span>
                {hasFilters ? (
                  <Button variant="secondary" size="sm" onClick={onResetFilters}>
                    Reset
                  </Button>
                ) : null}
              </div>
            </div>

            {loading && branches.length === 0 ? (
              <div className="ops-state-slot">
                <LoadingState label="Loading branches..." />
              </div>
            ) : error && branches.length === 0 ? (
              <div className="ops-state-slot">
                <ErrorState title="Unable to load branches" message={error} onRetry={onRefresh} />
              </div>
            ) : filteredBranches.length === 0 ? (
              <div className="ops-state-slot">
                <EmptyState
                  icon={<Building2 size={24} />}
                  title="No matching branches"
                  message="Adjust filters or create a new expansion branch."
                />
              </div>
            ) : (
              <div className="ops-table-card" style={{ marginTop: "var(--space-4)" }}>
                <div className="ops-table-wrap" tabIndex={0}>
                  <table className="ops-table ops-table-compact br-directory-table">
                    <thead>
                      <tr>
                        <th scope="col">Order &amp; Branch</th>
                        <th scope="col">Contact &amp; Location</th>
                        <th scope="col" className="ops-cell-num">Rooms</th>
                        <th scope="col" className="ops-cell-num">Active Mgrs</th>
                        <th scope="col" className="ops-cell-num">Bookings</th>
                        <th scope="col">Status</th>
                        <th scope="col" className="ops-cell-num">Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredBranches.map((branch, idx) => {
                        const displayOrder = displayOrderById.get(branch.id) ?? idx + 1;
                        const locationText = [branch.address, branch.city, branch.state]
                          .filter(Boolean)
                          .join(", ");
                        return (
                          <tr key={branch.id}>
                            <th scope="row" style={{ fontWeight: 500 }}>
                              <div className="br-branch-title-row">
                                <span className="ops-cell-primary">
                                  #{displayOrder} · {branch.name}
                                </span>
                              </div>
                              <div className="br-branch-meta-row">
                                <span className="br-code-pill">{branch.code}</span>
                                {branch.id !== displayOrder ? (
                                  <span className="ops-cell-secondary">ID #{branch.id}</span>
                                ) : null}
                                {branch.identity_locked ? (
                                  <span className="br-lock-note" title="Core branch identity protected">
                                    <Lock size={11} aria-hidden="true" />
                                    Identity Protected
                                  </span>
                                ) : null}
                                <span className="badge badge-neutral" title="Cleaning turnaround buffer between bookings">
                                  Turnaround: {branch.cleaning_buffer_minutes ?? 0} min
                                </span>
                              </div>
                            </th>
                            <td>
                              <div className="br-contact-line">
                                <Phone size={12} aria-hidden="true" />
                                <span>{branch.phone}</span>
                                {branch.whatsapp ? (
                                  <span className="br-wa-tag">WA: {branch.whatsapp}</span>
                                ) : null}
                              </div>
                              <div className="br-location-line">
                                <span className="br-address-text" title={locationText}>
                                  {locationText || "Location not set"}
                                </span>
                                {branch.google_maps_url ? (
                                  <a
                                    href={branch.google_maps_url}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="br-map-link"
                                  >
                                    Map <ExternalLink size={11} aria-hidden="true" />
                                  </a>
                                ) : null}
                              </div>
                            </td>
                            <td className="ops-cell-num">
                              <span className="br-metric-strong">{branch.active_rooms_count}</span>
                              <span className="br-metric-sub"> / {branch.total_rooms_count}</span>
                            </td>
                            <td className="ops-cell-num">
                              <span className="br-metric-strong">{branch.active_managers_count}</span>
                            </td>
                            <td className="ops-cell-num">
                              <span className="br-metric-strong">{branch.active_bookings_count}</span>
                            </td>
                            <td>
                              <span
                                className={`badge ${branch.is_active ? "badge-success" : "badge-neutral"}`}
                              >
                                {branch.is_active ? "Active" : "Inactive"}
                              </span>
                            </td>
                            <td className="ops-cell-num">
                              <div className="br-table-actions">
                                <Button
                                  variant="secondary"
                                  size="sm"
                                  onClick={() => onOpenEdit(branch)}
                                >
                                  <Edit3 size={13} aria-hidden="true" />
                                  Edit
                                </Button>
                                <ActionMenu
                                  label={`More actions for ${branch.name}`}
                                  items={buildBranchActionItems(branch)}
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
            )}
          </section>
        </div>
      </div>

      <BranchFormModal
        isOpen={formModalOpen}
        branch={editingBranch}
        onClose={onCloseFormModal}
        onSaved={onFormSaved}
      />

      <BranchStatusConfirmModal
        branch={statusConfirmBranch}
        submitting={statusSubmitting}
        error={statusError}
        onConfirm={onConfirmStatusToggle}
        onCancel={onCancelStatusToggle}
      />

      <BranchDeleteConfirmModal
        branch={deleteConfirmBranch}
        submitting={deleteSubmitting}
        error={deleteError}
        onConfirm={onConfirmDelete ?? (() => undefined)}
        onCancel={onCancelDelete ?? (() => undefined)}
      />
    </section>
  );
}

export function BranchManagementPage() {
  const { user } = useAuth();
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | "active" | "inactive">("");
  const [feedbackBanner, setFeedbackBanner] = useState<{
    type: "success" | "error";
    message: string;
  } | null>(null);
  const [formModalOpen, setFormModalOpen] = useState(false);
  const [editingBranch, setEditingBranch] = useState<AdminBranchRecord | null>(null);
  const [statusConfirmBranch, setStatusConfirmBranch] = useState<AdminBranchRecord | null>(null);
  const [statusSubmitting, setStatusSubmitting] = useState(false);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [deleteConfirmBranch, setDeleteConfirmBranch] = useState<AdminBranchRecord | null>(null);
  const [deleteSubmitting, setDeleteSubmitting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const branchesState = useAsyncData((signal) => fetchAdminBranches(undefined, signal), []);

  const handleSaved = useCallback(
    (_saved: AdminBranchRecord, message: string) => {
      setFormModalOpen(false);
      setEditingBranch(null);
      setFeedbackBanner({ type: "success", message });
      branchesState.reload();
    },
    [branchesState]
  );

  const handleConfirmStatusToggle = useCallback(async () => {
    if (!statusConfirmBranch) {
      return;
    }
    setStatusSubmitting(true);
    setStatusError(null);
    try {
      const res = await updateAdminBranchStatus(statusConfirmBranch.id, {
        is_active: !statusConfirmBranch.is_active,
      });
      setStatusConfirmBranch(null);
      setFeedbackBanner({ type: "success", message: res.message });
      branchesState.reload();
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Unable to update branch status.");
    } finally {
      setStatusSubmitting(false);
    }
  }, [statusConfirmBranch, branchesState]);

  const handleConfirmDelete = useCallback(async () => {
    if (!deleteConfirmBranch) {
      return;
    }
    setDeleteSubmitting(true);
    setDeleteError(null);
    try {
      const res = await deleteAdminBranch(deleteConfirmBranch.id);
      setDeleteConfirmBranch(null);
      setFeedbackBanner({ type: "success", message: res.message });
      branchesState.reload();
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : "Unable to delete branch.");
    } finally {
      setDeleteSubmitting(false);
    }
  }, [deleteConfirmBranch, branchesState]);

  return (
    <BranchManagementView
      user={user}
      branches={branchesState.data ?? []}
      loading={branchesState.loading}
      error={branchesState.error}
      searchQuery={searchQuery}
      statusFilter={statusFilter}
      feedbackBanner={feedbackBanner}
      formModalOpen={formModalOpen}
      editingBranch={editingBranch}
      statusConfirmBranch={statusConfirmBranch}
      statusSubmitting={statusSubmitting}
      statusError={statusError}
      deleteConfirmBranch={deleteConfirmBranch}
      deleteSubmitting={deleteSubmitting}
      deleteError={deleteError}
      onSearchQueryChange={setSearchQuery}
      onStatusFilterChange={setStatusFilter}
      onResetFilters={() => {
        setSearchQuery("");
        setStatusFilter("");
      }}
      onRefresh={() => branchesState.reload()}
      onDismissBanner={() => setFeedbackBanner(null)}
      onOpenCreate={() => {
        setEditingBranch(null);
        setFormModalOpen(true);
      }}
      onOpenEdit={(branch) => {
        setEditingBranch(branch);
        setFormModalOpen(true);
      }}
      onCloseFormModal={() => {
        setFormModalOpen(false);
        setEditingBranch(null);
      }}
      onFormSaved={handleSaved}
      onRequestStatusToggle={(branch) => {
        setStatusError(null);
        setStatusConfirmBranch(branch);
      }}
      onConfirmStatusToggle={() => {
        void handleConfirmStatusToggle();
      }}
      onCancelStatusToggle={() => {
        setStatusConfirmBranch(null);
        setStatusError(null);
      }}
      onRequestDelete={(branch) => {
        setDeleteError(null);
        setDeleteConfirmBranch(branch);
      }}
      onConfirmDelete={() => {
        void handleConfirmDelete();
      }}
      onCancelDelete={() => {
        if (!deleteSubmitting) {
          setDeleteConfirmBranch(null);
          setDeleteError(null);
        }
      }}
    />
  );
}
