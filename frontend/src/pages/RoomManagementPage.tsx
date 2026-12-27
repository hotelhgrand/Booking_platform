import {
  AlertTriangle,
  BedDouble,
  Building2,
  Clock,
  Edit3,
  Eye,
  Layers,
  MapPin,
  Plus,
  Power,
  RotateCcw,
  Snowflake,
  Sparkles,
  Tag,
  Trash2,
  Users,
  Wind,
  X,
} from "lucide-react";
import { useCallback, useMemo, useState } from "react";
import { Button } from "../components/common/Button";
import { Card, CardBody } from "../components/common/Card";
import { EmptyState, ErrorState, LoadingState } from "../components/common/StateFeedback";
import { CategoryFormModal } from "../components/inventory/CategoryFormModal";
import { BranchPricingSection } from "../components/inventory/BranchPricingSection";
import { RoomDetailModal } from "../components/inventory/RoomDetailModal";
import { RoomFormModal } from "../components/inventory/RoomFormModal";
import { useAuth } from "../context/AuthContext";
import { useAsyncData } from "../hooks/useAsyncData";
import {
  bulkDeleteStaffRooms,
  deleteStaffRoom,
  fetchRoomInventorySummary,
  fetchStaffCategories,
  fetchStaffRoom,
  fetchStaffRooms,
  patchStaffRoomStatus,
  updateStaffRoom,
} from "../services/inventoryApi";
import { fetchPublicBranches } from "../services/publicApi";
import type {
  AcFilterValue,
  RoomCategory,
  RoomStatus,
  StaffRoom,
} from "../types/api";
import { formatOptionalInr } from "../utils/format";
import { formatBookingDateTime } from "../utils/operations";
import { acFilterToQueryParam, getAuthorizedBranchOptions } from "../utils/roomForm";

type InventoryTab = "rooms" | "categories" | "pricing";

function statusBadgeClass(status: RoomStatus): string {
  switch (status) {
    case "available":
      return "badge-success";
    case "occupied":
      return "badge-navy";
    case "cleaning":
      return "badge-gold";
    case "maintenance":
      return "badge-warning";
    case "out_of_service":
      return "badge-danger";
  }
}

function statusLabel(status: RoomStatus): string {
  switch (status) {
    case "available":
      return "Available";
    case "occupied":
      return "Occupied";
    case "cleaning":
      return "Cleaning";
    case "maintenance":
      return "Maintenance";
    case "out_of_service":
      return "Out of Service";
  }
}

export function RoomManagementPage() {
  const { user } = useAuth();
  const isOwner = user?.role === "owner";
  const fixedBranchId = !isOwner ? user?.branch_id ?? null : null;

  const [activeTab, setActiveTab] = useState<InventoryTab>("rooms");
  const [branchFilter, setBranchFilter] = useState<string>("");
  const [categoryFilter, setCategoryFilter] = useState<string>("");
  const [acFilter, setAcFilter] = useState<AcFilterValue>("all");
  const [statusFilter, setStatusFilter] = useState<RoomStatus | "">("");
  const [activeOnlyFilter, setActiveOnlyFilter] = useState<"" | "true" | "false">("");
  const [searchQuery, setSearchQuery] = useState<string>("");

  const [feedbackBanner, setFeedbackBanner] = useState<{
    type: "success" | "error";
    message: string;
  } | null>(null);
  const [busyRoomId, setBusyRoomId] = useState<number | null>(null);
  const [selectedRoomIds, setSelectedRoomIds] = useState<Set<number>>(() => new Set());
  const [bulkDeleteModalOpen, setBulkDeleteModalOpen] = useState(false);
  const [bulkDeleting, setBulkDeleting] = useState(false);
  const [bulkDeleteError, setBulkDeleteError] = useState<string | null>(null);
  const [showInactiveBranchRooms, setShowInactiveBranchRooms] = useState(false);

  const [roomModalOpen, setRoomModalOpen] = useState(false);
  const [editingRoom, setEditingRoom] = useState<StaffRoom | null>(null);
  const [preferredCategoryId, setPreferredCategoryId] = useState<number | null>(null);
  const [detailRoom, setDetailRoom] = useState<StaffRoom | null>(null);

  const [categoryModalOpen, setCategoryModalOpen] = useState(false);
  const [editingCategory, setEditingCategory] = useState<RoomCategory | null>(null);
  const [categoryDefaultBranchId, setCategoryDefaultBranchId] = useState<number | null>(null);

  const selectedBranchId = useMemo(() => {
    if (!isOwner) {
      return fixedBranchId;
    }
    const parsed = Number(branchFilter);
    return Number.isInteger(parsed) && parsed >= 1 ? parsed : null;
  }, [isOwner, fixedBranchId, branchFilter]);

  const selectedCategoryId = useMemo(() => {
    const parsed = Number(categoryFilter);
    return Number.isInteger(parsed) && parsed >= 1 ? parsed : null;
  }, [categoryFilter]);

  const isAcParam = acFilterToQueryParam(acFilter);
  const isActiveParam =
    activeOnlyFilter === "true" ? true : activeOnlyFilter === "false" ? false : null;

  const branchesState = useAsyncData((signal) => fetchPublicBranches(signal), []);
  const inventorySummaryState = useAsyncData(
    (signal) => fetchRoomInventorySummary(selectedBranchId, signal),
    [selectedBranchId]
  );
  const categoriesState = useAsyncData(
    (signal) => fetchStaffCategories({ branch_id: selectedBranchId }, signal),
    [selectedBranchId]
  );
  const roomsState = useAsyncData(
    (signal) =>
      fetchStaffRooms(
        {
          branch_id: selectedBranchId,
          category_id: selectedCategoryId,
          status: statusFilter,
          is_active: isActiveParam,
          is_ac: isAcParam,
          q: searchQuery,
        },
        signal
      ),
    [selectedBranchId, selectedCategoryId, statusFilter, isActiveParam, isAcParam, searchQuery]
  );

  const branchOptions = useMemo(() => {
    const publicBranches = branchesState.data ?? [];
    if (publicBranches.length === 0 && user?.branch) {
      return [
        {
          id: user.branch.id,
          name: user.branch.name,
          code: user.branch.code,
          address: "",
          city: user.branch.city,
          state: null,
          country: "India",
          postal_code: null,
          phone: "",
          email: null,
        },
      ];
    }
    return getAuthorizedBranchOptions(user, publicBranches);
  }, [branchesState.data, user]);

  const reloadAll = useCallback(() => {
    categoriesState.reload();
    roomsState.reload();
    inventorySummaryState.reload();
  }, [categoriesState, roomsState, inventorySummaryState]);

  const resetFilters = () => {
    if (isOwner) {
      setBranchFilter("");
    }
    setCategoryFilter("");
    setAcFilter("all");
    setStatusFilter("");
    setActiveOnlyFilter("");
    setSearchQuery("");
  };

  const openCreateRoom = () => {
    setEditingRoom(null);
    setPreferredCategoryId(null);
    setRoomModalOpen(true);
  };

  const openEditRoom = async (room: StaffRoom) => {
    setFeedbackBanner(null);
    setPreferredCategoryId(null);
    try {
      const freshRoom = await fetchStaffRoom(room.id);
      setEditingRoom(freshRoom);
      setRoomModalOpen(true);
    } catch {
      setEditingRoom(room);
      setRoomModalOpen(true);
    }
  };

  const openDetailRoom = async (room: StaffRoom) => {
    setFeedbackBanner(null);
    try {
      const freshRoom = await fetchStaffRoom(room.id);
      setDetailRoom(freshRoom);
    } catch {
      setDetailRoom(room);
    }
  };

  const handleToggleActive = async (room: StaffRoom) => {
    setFeedbackBanner(null);
    setBusyRoomId(room.id);
    try {
      const updated = await updateStaffRoom(room.id, {
        category_id: room.category_id,
        room_number: room.room_number,
        floor: room.floor,
        status: room.status,
        is_active: !room.is_active,
        is_ac: room.is_ac,
        amenities: room.amenities,
        hourly_rate: room.hourly_rate,
        full_day_rate: room.full_day_rate,
        min_booking_hours: room.min_booking_hours,
        max_occupancy: room.max_occupancy,
        notes: room.notes,
      });
      setFeedbackBanner({
        type: "success",
        message: `Room ${updated.room_number} is now ${updated.is_active ? "active" : "inactive"}.`,
      });
      roomsState.reload();
      inventorySummaryState.reload();
    } catch (err) {
      setFeedbackBanner({
        type: "error",
        message: err instanceof Error ? err.message : "Could not update room active state.",
      });
    } finally {
      setBusyRoomId(null);
    }
  };

  const handleConfirmBulkDelete = async () => {
    const ids = Array.from(selectedRoomIds);
    if (ids.length === 0) {
      return;
    }
    setBulkDeleting(true);
    setBulkDeleteError(null);
    setFeedbackBanner(null);
    try {
      const res = await bulkDeleteStaffRooms(ids);
      setBulkDeleteModalOpen(false);
      setSelectedRoomIds(new Set());
      const skippedSummary =
        res.skipped_rooms.length > 0
          ? ` Skipped: ${res.skipped_rooms.map((r) => `Room ${r.room_number}`).join(", ")}.`
          : "";
      setFeedbackBanner({
        type: "success",
        message: `${res.message}${skippedSummary}`,
      });
      roomsState.reload();
      inventorySummaryState.reload();
    } catch (err) {
      setBulkDeleteError(err instanceof Error ? err.message : "Could not delete selected rooms.");
    } finally {
      setBulkDeleting(false);
    }
  };

  const handleQuickRoomStatus = async (
    room: StaffRoom,
    targetStatus: "available" | "cleaning" | "maintenance"
  ) => {
    setFeedbackBanner(null);
    setBusyRoomId(room.id);
    try {
      const updated = await patchStaffRoomStatus(room.id, targetStatus);
      setFeedbackBanner({
        type: "success",
        message:
          room.status === "cleaning" && updated.status === "available"
            ? `Room ${updated.room_number} housekeeping cleared and marked Available.`
            : `Room ${updated.room_number} status updated to ${statusLabel(updated.status)}.`,
      });
      roomsState.reload();
      inventorySummaryState.reload();
    } catch (err) {
      setFeedbackBanner({
        type: "error",
        message: err instanceof Error ? err.message : "Could not update room status.",
      });
    } finally {
      setBusyRoomId(null);
    }
  };

  const handleDeleteRoom = async (room: StaffRoom) => {
    if (
      typeof window !== "undefined" &&
      !window.confirm(`Delete Room ${room.room_number}? This action cannot be undone.`)
    ) {
      return;
    }
    setFeedbackBanner(null);
    setBusyRoomId(room.id);
    try {
      await deleteStaffRoom(room.id);
      setFeedbackBanner({
        type: "success",
        message: `Room ${room.room_number} deleted.`,
      });
      roomsState.reload();
      inventorySummaryState.reload();
    } catch (err) {
      setFeedbackBanner({
        type: "error",
        message: err instanceof Error ? err.message : "Could not delete room.",
      });
    } finally {
      setBusyRoomId(null);
    }
  };

  const activeBranchIds = useMemo(
    () => new Set((branchesState.data ?? []).map((b) => b.id)),
    [branchesState.data]
  );
  const allRooms = roomsState.data ?? [];
  const hiddenInactiveBranchRoomsCount = useMemo(() => {
    if (!isOwner || selectedBranchId !== null || activeBranchIds.size === 0) {
      return 0;
    }
    return allRooms.filter((r) => !activeBranchIds.has(r.branch_id)).length;
  }, [isOwner, selectedBranchId, activeBranchIds, allRooms]);
  const rooms = useMemo(() => {
    if (!isOwner || selectedBranchId !== null || showInactiveBranchRooms || activeBranchIds.size === 0) {
      return allRooms;
    }
    return allRooms.filter((r) => activeBranchIds.has(r.branch_id));
  }, [isOwner, selectedBranchId, showInactiveBranchRooms, activeBranchIds, allRooms]);
  const categories = categoriesState.data ?? [];

  const summary = useMemo(() => {
    let available = 0;
    let ac = 0;
    let nonAc = 0;
    let inactive = 0;
    for (const r of rooms) {
      if (r.status === "available" && r.is_active) {
        available += 1;
      }
      if (r.is_ac) {
        ac += 1;
      } else {
        nonAc += 1;
      }
      if (!r.is_active) {
        inactive += 1;
      }
    }
    return { total: rooms.length, available, ac, nonAc, inactive };
  }, [rooms]);

  const hasActiveFilters = Boolean(
    (isOwner && branchFilter) ||
      categoryFilter ||
      acFilter !== "all" ||
      statusFilter ||
      activeOnlyFilter ||
      Boolean(searchQuery.trim())
  );

  return (
    <section className="section">
      <div className="container">
        <div className="section-header-row">
          <div className="section-header" style={{ marginBottom: 0 }}>
            <span className="eyebrow">
              {isOwner ? "Owner Inventory Console" : "Receptionist Room Readiness"}
            </span>
            <h1>{isOwner ? "Room Inventory & Management" : "Room Availability & Housekeeping"}</h1>
            <p style={{ maxWidth: "66ch" }}>
              {isOwner
                ? "Configure rooms, AC/Non-AC climate options, amenities, category defaults, and room-level pricing overrides across all HotelHGrand branches."
                : `View available, occupied, cleaning, and maintenance rooms and mark cleaned rooms as Available after housekeeping for ${
                    user?.branch?.name ?? "your assigned branch"
                  }.`}
            </p>
          </div>

          {isOwner ? (
            <div className="inventory-header-actions">
              <Button
                variant="secondary"
                onClick={() => {
                  setEditingCategory(null);
                  setCategoryDefaultBranchId(selectedBranchId);
                  setCategoryModalOpen(true);
                }}
              >
                <Tag size={16} aria-hidden="true" />
                Add Category
              </Button>
              <Button variant="primary" onClick={openCreateRoom}>
                <Plus size={16} aria-hidden="true" />
                Add Room
              </Button>
            </div>
          ) : null}
        </div>

        {/* Role & Branch Scope Banner */}
        <div className="branch-context-banner" role="region" aria-label="Workspace scope">
          <div className="branch-context-meta">
            <Building2 size={17} aria-hidden="true" />
            {isOwner ? (
              <span>
                Signed in as <strong>{user?.full_name}</strong> (Owner) &middot; Full access across{" "}
                {branchOptions.length} active branch{branchOptions.length === 1 ? "" : "es"}.
              </span>
            ) : (
              <>
                {user?.branch?.code ? (
                  <span className="badge badge-gold">{user.branch.code}</span>
                ) : null}
                <span>
                  Signed in as <strong>{user?.full_name}</strong> (Receptionist) &middot; Scoped
                  strictly to <strong>{user?.branch?.name ?? `Branch #${fixedBranchId}`}</strong>.
                </span>
              </>
            )}
          </div>

          {isOwner ? (
            <div className="segmented-control" role="tablist" aria-label="Inventory sections">
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "rooms"}
                className={`segment-btn ${activeTab === "rooms" ? "segment-btn-active" : ""}`}
                onClick={() => setActiveTab("rooms")}
              >
                Rooms ({summary.total})
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "categories"}
                className={`segment-btn ${activeTab === "categories" ? "segment-btn-active" : ""}`}
                onClick={() => setActiveTab("categories")}
              >
                Categories ({categories.length})
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "pricing"}
                className={`segment-btn ${activeTab === "pricing" ? "segment-btn-active" : ""}`}
                onClick={() => setActiveTab("pricing")}
              >
                Pricing &amp; Specials
              </button>
            </div>
          ) : null}
        </div>

        {(inventorySummaryState.data?.summary?.length ?? 0) > 0 && activeTab === "rooms" ? (
          <div
            className="grid grid-3"
            style={{ marginBottom: "var(--space-4)" }}
            aria-label="Dynamic branch and category AC/Non-AC inventory summary"
          >
            {inventorySummaryState.data!.summary.map((item) => (
              <Card key={`${item.branch_id}:${item.category_id}`}>
                <CardBody>
                  <div className="field-label">
                    {item.branch_name ?? `Branch #${item.branch_id}`} &middot;{" "}
                    {item.category_name ?? `Category #${item.category_id}`}
                  </div>
                  <div className="room-rate-value" style={{ fontSize: "1.05rem", marginTop: "4px" }}>
                    {item.active_ac_rooms} AC &middot; {item.active_non_ac_rooms} Non-AC
                  </div>
                  <div className="rate-subtext" style={{ marginTop: "4px" }}>
                    Available now: {item.available_ac_rooms} AC / {item.available_non_ac_rooms}{" "}
                    Non-AC · Reserved: {(item.reserved_ac_rooms ?? 0) + (item.reserved_non_ac_rooms ?? 0)} ({item.active_rooms_total} active total)
                  </div>
                </CardBody>
              </Card>
            ))}
          </div>
        ) : null}

        {feedbackBanner ? (
          <div
            className={`avail-banner ${
              feedbackBanner.type === "success" ? "avail-banner-success" : "avail-banner-error"
            }`}
            style={{ marginBottom: "var(--space-4)" }}
            role={feedbackBanner.type === "error" ? "alert" : "status"}
          >
            <div className="override-card-top">
              <span>{feedbackBanner.message}</span>
              <button
                type="button"
                className="inline-link-btn"
                onClick={() => setFeedbackBanner(null)}
                aria-label="Dismiss notification"
              >
                Dismiss
              </button>
            </div>
          </div>
        ) : null}

        {activeTab === "rooms" ? (
          <>
            {/* Summary Metrics */}
            <div className="inventory-stats-grid">
              <div className="pricing-tile">
                <div className="field-label">Matching Rooms</div>
                <div className="price-figure">{summary.total}</div>
              </div>
              <div className="pricing-tile">
                <div className="field-label">Operationally Available</div>
                <div className="price-figure">{summary.available}</div>
              </div>
              <div className="pricing-tile">
                <div className="field-label">Reserved Upcoming</div>
                <div className="price-figure">
                  {(inventorySummaryState.data?.totals?.reserved_ac_rooms ?? 0) +
                    (inventorySummaryState.data?.totals?.reserved_non_ac_rooms ?? 0)}
                </div>
              </div>
              <div className="pricing-tile">
                <div className="field-label">AC / Non-AC</div>
                <div className="price-figure" style={{ fontSize: "1.25rem" }}>
                  {summary.ac} AC &middot; {summary.nonAc} Non-AC
                </div>
              </div>
              <div className="pricing-tile">
                <div className="field-label">Inactive Rooms</div>
                <div className="price-figure">{summary.inactive}</div>
              </div>
            </div>

            {/* Filter Toolbar */}
            <div className="filter-bar filter-bar-inventory" role="region" aria-label="Inventory filters">
              <div className="field-group" style={{ minWidth: "200px" }}>
                <label htmlFor="inv-room-search" className="field-label">
                  Search Room Number / Floor
                </label>
                <div style={{ position: "relative" }}>
                  <input
                    id="inv-room-search"
                    type="search"
                    className="input"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="e.g. 101 or floor"
                  />
                </div>
              </div>
              {isOwner ? (
                <div className="field-group">
                  <label htmlFor="inv-branch-filter" className="field-label">
                    Branch
                  </label>
                  <select
                    id="inv-branch-filter"
                    className="select"
                    value={branchFilter}
                    onChange={(e) => {
                      setBranchFilter(e.target.value);
                      setCategoryFilter("");
                    }}
                  >
                    <option value="">All branches</option>
                    {branchOptions.map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.name} ({b.city})
                      </option>
                    ))}
                  </select>
                </div>
              ) : null}

              <div className="field-group">
                <label htmlFor="inv-cat-filter" className="field-label">
                  Category
                </label>
                <select
                  id="inv-cat-filter"
                  className="select"
                  value={categoryFilter}
                  onChange={(e) => setCategoryFilter(e.target.value)}
                >
                  <option value="">All categories</option>
                  {categories.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                      {isOwner && !selectedBranchId
                        ? ` (${
                            branchOptions.find((b) => b.id === c.branch_id)?.code ??
                            `#${c.branch_id}`
                          })`
                        : ""}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field-group">
                <span id="inv-ac-filter-label" className="field-label">
                  Climate Control
                </span>
                <div
                  className="segmented-control segmented-control-compact"
                  role="radiogroup"
                  aria-labelledby="inv-ac-filter-label"
                >
                  {(
                    [
                      { value: "all", label: "All" },
                      { value: "ac", label: "AC" },
                      { value: "non_ac", label: "Non-AC" },
                    ] as const
                  ).map((option) => (
                    <button
                      key={option.value}
                      type="button"
                      role="radio"
                      aria-checked={acFilter === option.value}
                      className={`segment-btn ${
                        acFilter === option.value ? "segment-btn-active" : ""
                      }`}
                      onClick={() => setAcFilter(option.value)}
                    >
                      {option.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="field-group">
                <label htmlFor="inv-status-filter" className="field-label">
                  Operational Status
                </label>
                <select
                  id="inv-status-filter"
                  className="select"
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value as RoomStatus | "")}
                >
                  <option value="">All statuses</option>
                  <option value="available">Available</option>
                  <option value="occupied">Occupied</option>
                  <option value="cleaning">Cleaning</option>
                  <option value="maintenance">Maintenance</option>
                  <option value="out_of_service">Out of Service</option>
                </select>
              </div>

              <div className="field-group">
                <label htmlFor="inv-active-filter" className="field-label">
                  Visibility
                </label>
                <select
                  id="inv-active-filter"
                  className="select"
                  value={activeOnlyFilter}
                  onChange={(e) =>
                    setActiveOnlyFilter(e.target.value as "" | "true" | "false")
                  }
                >
                  <option value="">All (active &amp; inactive)</option>
                  <option value="true">Active only</option>
                  <option value="false">Inactive only</option>
                </select>
              </div>

              <Button
                variant="ghost"
                onClick={resetFilters}
                disabled={!hasActiveFilters}
                aria-label="Reset inventory filters"
              >
                <RotateCcw size={16} aria-hidden="true" />
                Reset
              </Button>
              {isOwner && selectedBranchId === null && hiddenInactiveBranchRoomsCount > 0 ? (
                <label
                  className="field-hint"
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "6px",
                    cursor: "pointer",
                    margin: 0,
                    alignSelf: "center",
                  }}
                >
                  <input
                    type="checkbox"
                    checked={showInactiveBranchRooms}
                    onChange={(e) => {
                      setShowInactiveBranchRooms(e.target.checked);
                      setSelectedRoomIds(new Set());
                    }}
                  />
                  Show deactivated branch rooms ({hiddenInactiveBranchRoomsCount})
                </label>
              ) : null}
            </div>

            {roomsState.loading ? <LoadingState label="Loading room inventory..." /> : null}

            {!roomsState.loading && roomsState.error ? (
              <ErrorState
                title="Unable to load rooms"
                message={roomsState.error}
                onRetry={reloadAll}
              />
            ) : null}

            {!roomsState.loading && !roomsState.error && rooms.length === 0 ? (
              <EmptyState
                icon={<BedDouble size={24} />}
                title="No rooms match your current filters"
                message={
                  isOwner
                    ? categories.length === 0
                      ? "Create a room category (such as Standard, Deluxe, or Executive) first, then add rooms to this branch."
                      : "Try clearing filters or add a new room to populate this branch's inventory."
                    : "Try clearing filters to view rooms in your branch."
                }
                action={
                  <div className="auth-actions-row">
                    {hasActiveFilters ? (
                      <Button variant="secondary" onClick={resetFilters}>
                        Clear filters
                      </Button>
                    ) : null}
                    {isOwner ? (
                      categories.length === 0 ? (
                        <Button
                          variant="primary"
                          onClick={() => {
                            setEditingCategory(null);
                            setCategoryDefaultBranchId(selectedBranchId);
                            setCategoryModalOpen(true);
                          }}
                        >
                          <Plus size={16} aria-hidden="true" />
                          Add Room Category
                        </Button>
                      ) : (
                        <Button variant="primary" onClick={openCreateRoom}>
                          <Plus size={16} aria-hidden="true" />
                          Add Room
                        </Button>
                      )
                    ) : null}
                  </div>
                }
              />
            ) : null}

            {!roomsState.loading && !roomsState.error && rooms.length > 0 ? (
              <>
                {isOwner ? (
                <div
                  className="branch-context-banner"
                  role="region"
                  aria-label="Bulk room selection actions"
                  style={{ marginBottom: "var(--space-3)" }}
                >
                  <label
                    className="branch-context-meta"
                    style={{ cursor: "pointer", userSelect: "none" }}
                  >
                    <input
                      type="checkbox"
                      checked={rooms.length > 0 && rooms.every((r) => selectedRoomIds.has(r.id))}
                      onChange={(e) => {
                        if (e.target.checked) {
                          setSelectedRoomIds(new Set(rooms.map((r) => r.id)));
                        } else {
                          setSelectedRoomIds(new Set());
                        }
                      }}
                    />
                    <span>
                      Select All ({rooms.length})
                      {selectedRoomIds.size > 0 ? (
                        <>
                          {" · "}
                          <strong>{selectedRoomIds.size} selected</strong>
                        </>
                      ) : null}
                    </span>
                  </label>
                  {selectedRoomIds.size > 0 ? (
                    <div className="ops-inline-badges">
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setSelectedRoomIds(new Set())}
                      >
                        Clear
                      </Button>
                      <Button
                        variant="secondary"
                        size="sm"
                        className="ops-btn-danger"
                        onClick={() => {
                          setBulkDeleteError(null);
                          setBulkDeleteModalOpen(true);
                        }}
                      >
                        <Trash2 size={14} aria-hidden="true" />
                        Delete Selected ({selectedRoomIds.size})
                      </Button>
                    </div>
                  ) : null}
                </div>
                ) : null}

                <div className="grid grid-3">
                {rooms.map((room) => {
                  const hourly =
                    room.effective_hourly_rate ?? room.category?.base_hourly_rate ?? null;
                  const fullDay =
                    room.effective_full_day_rate ?? room.category?.base_full_day_rate ?? null;
                  const maxOcc =
                    room.effective_max_occupancy ?? room.category?.max_occupancy ?? 1;
                  const minHrs =
                    room.effective_min_booking_hours ?? room.category?.min_booking_hours ?? 1;
                  const hasCustomRates =
                    room.hourly_rate !== null || room.full_day_rate !== null;
                  const keyAmenities = room.amenities.slice(0, 4);
                  const extraAmenities = Math.max(0, room.amenities.length - keyAmenities.length);

                  return (
                    <Card key={room.id} className={!room.is_active ? "card-muted" : undefined}>
                      <CardBody className="room-card-body">
                        <div className="room-card-header">
                          <div className="room-card-top">
                            <div className="detail-badges-row">
                              {isOwner ? (
                              <input
                                type="checkbox"
                                checked={selectedRoomIds.has(room.id)}
                                onChange={(e) => {
                                  setSelectedRoomIds((prev) => {
                                    const next = new Set(prev);
                                    if (e.target.checked) {
                                      next.add(room.id);
                                    } else {
                                      next.delete(room.id);
                                    }
                                    return next;
                                  });
                                }}
                                aria-label={`Select Room ${room.room_number}`}
                                style={{ width: "16px", height: "16px", cursor: "pointer" }}
                              />
                              ) : null}
                              {room.category ? (
                                <span className="badge badge-gold">{room.category.name}</span>
                              ) : null}
                              <span
                                className={`badge ${room.is_ac ? "badge-ac" : "badge-non-ac"}`}
                              >
                                {room.is_ac ? (
                                  <>
                                    <Snowflake size={12} aria-hidden="true" />
                                    AC
                                  </>
                                ) : (
                                  <>
                                    <Wind size={12} aria-hidden="true" />
                                    Non-AC
                                  </>
                                )}
                              </span>
                            </div>

                            <div className="ops-inline-badges">
                              {isOwner && activeBranchIds.size > 0 && !activeBranchIds.has(room.branch_id) ? (
                                <span className="badge badge-danger">Branch Inactive</span>
                              ) : null}
                              <span className={`badge ${statusBadgeClass(room.status)}`}>
                                {statusLabel(room.status)}
                              </span>
                              {room.is_reserved ? (
                                <span className="badge badge-gold">Reserved</span>
                              ) : null}
                            </div>
                          </div>

                          <div className="override-card-top">
                            <h3>Room {room.room_number}</h3>
                            {!room.is_active ? (
                              <span className="badge badge-danger">Inactive</span>
                            ) : room.floor !== null ? (
                              <span className="rate-subtext">
                                <Layers size={13} aria-hidden="true" /> Floor {room.floor}
                              </span>
                            ) : null}
                          </div>
                        </div>

                        {room.branch ? (
                          <div className="meta-item">
                            <MapPin size={15} style={{ flexShrink: 0, marginTop: "3px" }} aria-hidden="true" />
                            <span>
                              {room.branch.name} ({room.branch.code})
                            </span>
                          </div>
                        ) : null}

                        {room.next_confirmed_booking ? (
                          <p className="field-hint" style={{ margin: 0 }}>
                            Next reservation: <strong>{room.next_confirmed_booking.booking_reference}</strong>{" "}
                            · {formatBookingDateTime(room.next_confirmed_booking.check_in_at)}
                          </p>
                        ) : null}
                        {room.active_checked_in_booking ? (
                          <p className="field-hint" style={{ margin: 0 }}>
                            Checked-in stay:{" "}
                            <strong>{room.active_checked_in_booking.booking_reference}</strong>
                          </p>
                        ) : null}

                        {keyAmenities.length > 0 ? (
                          <div className="amenities-list" aria-label="Room amenities">
                            {keyAmenities.map((item) => (
                              <span key={item} className="amenity-chip">
                                {item}
                              </span>
                            ))}
                            {extraAmenities > 0 ? (
                              <span className="amenity-chip amenity-chip-more">
                                +{extraAmenities} more
                              </span>
                            ) : null}
                          </div>
                        ) : (
                          <p className="field-hint">No amenities assigned</p>
                        )}

                        <div className="room-specs-row">
                          <span className="room-spec-item">
                            <Users size={14} aria-hidden="true" />
                            Max {maxOcc} guest{maxOcc === 1 ? "" : "s"}
                          </span>
                          <span className="room-spec-item">
                            <Clock size={14} aria-hidden="true" />
                            Min {minHrs} hr{minHrs === 1 ? "" : "s"}
                          </span>
                        </div>

                        <div className="pricing-grid">
                          <div className="pricing-tile">
                            <div className="field-label">Hourly</div>
                            <div className="room-rate-value">
                              {formatOptionalInr(hourly, "Not set")}
                            </div>
                            <div className="rate-subtext">
                              {room.hourly_rate !== null
                                ? "Custom"
                                : hourly !== null
                                  ? "Category"
                                  : "Price not configured"}
                            </div>
                          </div>
                          <div className="pricing-tile">
                            <div className="field-label">Full-Day</div>
                            <div className="room-rate-value">
                              {formatOptionalInr(fullDay, "Not set")}
                            </div>
                            <div className="rate-subtext">
                              {room.full_day_rate !== null
                                ? "Custom"
                                : fullDay !== null
                                  ? "Category"
                                  : "Price not configured"}
                            </div>
                          </div>
                        </div>

                        <div className="inventory-card-actions">
                          {room.status === "cleaning" ? (
                            <Button
                              variant="gold"
                              size="sm"
                              disabled={busyRoomId === room.id}
                              onClick={() => handleQuickRoomStatus(room, "available")}
                              aria-label={`Complete cleaning for room ${room.room_number}`}
                            >
                              <Sparkles size={14} aria-hidden="true" />
                              Complete Cleaning
                            </Button>
                          ) : room.status === "maintenance" || room.status === "out_of_service" ? (
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={busyRoomId === room.id}
                              onClick={() => handleQuickRoomStatus(room, "available")}
                              aria-label={`Mark room ${room.room_number} available`}
                            >
                              Mark Available
                            </Button>
                          ) : null}
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => openDetailRoom(room)}
                            aria-label={`View details for room ${room.room_number}`}
                          >
                            <Eye size={14} aria-hidden="true" />
                            Details
                          </Button>
                          {isOwner ? (
                            <>
                              <Button
                                variant="primary"
                                size="sm"
                                onClick={() => openEditRoom(room)}
                                aria-label={`Edit room ${room.room_number}`}
                              >
                                <Edit3 size={14} aria-hidden="true" />
                                Edit
                              </Button>
                              <Button
                                variant="ghost"
                                size="sm"
                                disabled={busyRoomId === room.id}
                                onClick={() => handleToggleActive(room)}
                                aria-label={
                                  room.is_active
                                    ? `Deactivate room ${room.room_number}`
                                    : `Activate room ${room.room_number}`
                                }
                                title={room.is_active ? "Deactivate room" : "Activate room"}
                              >
                                <Power size={14} aria-hidden="true" />
                                {room.is_active ? "Deactivate" : "Activate"}
                              </Button>
                              <Button
                                variant="ghost"
                                size="sm"
                                disabled={busyRoomId === room.id}
                                onClick={() => handleDeleteRoom(room)}
                                aria-label={`Delete room ${room.room_number}`}
                                title="Delete room"
                              >
                                <Trash2 size={14} aria-hidden="true" />
                              </Button>
                            </>
                          ) : null}
                        </div>
                        {hasCustomRates ? (
                          <div className="field-hint" style={{ fontSize: "0.75rem" }}>
                            Custom room pricing active
                          </div>
                        ) : null}
                      </CardBody>
                    </Card>
                  );
                })}
              </div>
              </>
            ) : null}
          </>
        ) : activeTab === "pricing" ? (
          <BranchPricingSection
            isOwner={isOwner}
            branches={branchOptions}
            categories={categories}
            selectedBranchId={selectedBranchId}
          />
        ) : (
          /* Categories Management Tab */
          <>
            {categoriesState.loading ? <LoadingState label="Loading room categories..." /> : null}
            {!categoriesState.loading && categoriesState.error ? (
              <ErrorState
                title="Unable to load categories"
                message={categoriesState.error}
                onRetry={reloadAll}
              />
            ) : null}
            {!categoriesState.loading && !categoriesState.error && categories.length === 0 ? (
              <EmptyState
                icon={<Tag size={24} />}
                title="No room categories configured yet"
                message="Create Standard, Deluxe, or Executive categories to define default pricing, occupancy, and minimum booking hours."
                action={
                  <Button
                    variant="primary"
                    onClick={() => {
                      setEditingCategory(null);
                      setCategoryDefaultBranchId(selectedBranchId);
                      setCategoryModalOpen(true);
                    }}
                  >
                    <Plus size={16} aria-hidden="true" />
                    Add Room Category
                  </Button>
                }
              />
            ) : null}
            {!categoriesState.loading && !categoriesState.error && categories.length > 0 ? (
              <div className="grid grid-3">
                {categories.map((cat) => {
                  const branch = branchOptions.find((b) => b.id === cat.branch_id);
                  return (
                    <Card key={cat.id} className={!cat.is_active ? "card-muted" : undefined}>
                      <CardBody className="room-card-body">
                        <div className="room-card-top">
                          <span className="badge badge-gold">
                            {branch ? branch.code : `Branch #${cat.branch_id}`}
                          </span>
                          <span
                            className={`badge ${cat.is_active ? "badge-success" : "badge-danger"}`}
                          >
                            {cat.is_active ? "Active" : "Inactive"}
                          </span>
                        </div>
                        <h3>{cat.name}</h3>
                        {cat.description ? (
                          <p className="room-card-desc">{cat.description}</p>
                        ) : null}
                        <div className="room-specs-row">
                          <span className="room-spec-item">
                            <Users size={14} aria-hidden="true" />
                            Max {cat.max_occupancy} guest{cat.max_occupancy === 1 ? "" : "s"}
                          </span>
                          <span className="room-spec-item">
                            <Clock size={14} aria-hidden="true" />
                            Min {cat.min_booking_hours} hr
                            {cat.min_booking_hours === 1 ? "" : "s"}
                          </span>
                        </div>
                        <div className="pricing-grid">
                          <div className="pricing-tile">
                            <div className="field-label">Base Hourly</div>
                            <div className="room-rate-value">
                              {formatOptionalInr(cat.base_hourly_rate, "Not set")}
                            </div>
                          </div>
                          <div className="pricing-tile">
                            <div className="field-label">Base Full-Day</div>
                            <div className="room-rate-value">
                              {formatOptionalInr(cat.base_full_day_rate, "Not set")}
                            </div>
                          </div>
                        </div>
                        <div className="room-card-footer">
                          <span className="rate-subtext">{branch ? branch.city : "Branch"}</span>
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => {
                              setEditingCategory(cat);
                              setCategoryModalOpen(true);
                            }}
                          >
                            <Edit3 size={14} aria-hidden="true" />
                            Edit Category
                          </Button>
                        </div>
                      </CardBody>
                    </Card>
                  );
                })}
              </div>
            ) : null}
          </>
        )}
      </div>

      <RoomFormModal
        isOpen={roomModalOpen}
        room={editingRoom}
        branches={branchOptions}
        categories={categories}
        isOwner={isOwner}
        fixedBranchId={fixedBranchId}
        defaultBranchId={selectedBranchId}
        preferredCategoryId={preferredCategoryId}
        onClose={() => setRoomModalOpen(false)}
        onSaved={(saved) => {
          setRoomModalOpen(false);
          setPreferredCategoryId(null);
          setFeedbackBanner({
            type: "success",
            message: `Room ${saved.room_number} saved successfully.`,
          });
          roomsState.reload();
          inventorySummaryState.reload();
        }}
        onRequestNewCategory={(targetBranchId) => {
          setEditingCategory(null);
          setCategoryDefaultBranchId(targetBranchId);
          setCategoryModalOpen(true);
        }}
      />

      <RoomDetailModal
        room={detailRoom}
        onClose={() => setDetailRoom(null)}
        onEdit={(room) => openEditRoom(room)}
      />

      <CategoryFormModal
        isOpen={categoryModalOpen}
        category={editingCategory}
        branches={branchOptions}
        isOwner={isOwner}
        fixedBranchId={fixedBranchId}
        defaultBranchId={categoryDefaultBranchId ?? selectedBranchId}
        onClose={() => setCategoryModalOpen(false)}
        onSaved={(saved) => {
          setCategoryModalOpen(false);
          if (roomModalOpen) {
            setPreferredCategoryId(saved.id);
          }
          setFeedbackBanner({
            type: "success",
            message: `Category "${saved.name}" saved. Rooms without overrides automatically reflect updated defaults.`,
          });
          reloadAll();
        }}
      />

      {bulkDeleteModalOpen ? (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="bulk-room-delete-title"
        >
          <div className="modal-dialog modal-dialog-md">
            <div className="modal-header">
              <div>
                <span className="eyebrow" style={{ color: "var(--color-danger, #C0392B)" }}>
                  Danger Zone · Bulk Delete
                </span>
                <h2 id="bulk-room-delete-title">
                  Delete {selectedRoomIds.size} selected room(s)?
                </h2>
              </div>
              <button
                type="button"
                className="icon-btn"
                onClick={() => {
                  if (!bulkDeleting) {
                    setBulkDeleteModalOpen(false);
                    setBulkDeleteError(null);
                  }
                }}
                disabled={bulkDeleting}
                aria-label="Close modal"
              >
                <X size={18} aria-hidden="true" />
              </button>
            </div>
            <div className="modal-body">
              {bulkDeleteError ? (
                <div className="avail-banner avail-banner-error" role="alert">
                  <span>{bulkDeleteError}</span>
                </div>
              ) : null}
              <div className="avail-banner avail-banner-error" role="alert">
                <div className="avail-banner-title">
                  <AlertTriangle size={16} aria-hidden="true" />
                  <span>Warning: Permanent action</span>
                </div>
                <span>
                  Selected rooms with <strong>no linked bookings</strong> will be permanently
                  deleted. Any room referenced by existing bookings will be automatically skipped to
                  preserve booking history.
                </span>
              </div>
              <p className="ops-cell-secondary" style={{ margin: 0 }}>
                Selected:{" "}
                <strong>
                  {rooms
                    .filter((r) => selectedRoomIds.has(r.id))
                    .slice(0, 15)
                    .map((r) => `Room ${r.room_number}`)
                    .join(", ")}
                  {selectedRoomIds.size > 15 ? ` + ${selectedRoomIds.size - 15} more` : ""}
                </strong>
              </p>
              <div className="modal-footer">
                <Button
                  type="button"
                  variant="secondary"
                  disabled={bulkDeleting}
                  onClick={() => {
                    setBulkDeleteModalOpen(false);
                    setBulkDeleteError(null);
                  }}
                >
                  Cancel
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  className="ops-btn-danger"
                  disabled={bulkDeleting}
                  onClick={() => {
                    void handleConfirmBulkDelete();
                  }}
                >
                  <Trash2 size={14} aria-hidden="true" />
                  {bulkDeleting ? "Deleting..." : `Delete ${selectedRoomIds.size} Room(s)`}
                </Button>
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
