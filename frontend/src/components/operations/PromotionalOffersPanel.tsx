import { Calendar, CheckCircle2, Edit3, Megaphone, Plus, Power, Trash2, X } from "lucide-react";
import { useEffect, useId, useState, type FormEvent } from "react";
import { useAsyncData } from "../../hooks/useAsyncData";
import {
  createStaffPromotionalOffer,
  deleteStaffPromotionalOffer,
  fetchStaffPromotionalOffers,
  toggleStaffPromotionalOfferStatus,
  updateStaffPromotionalOffer,
} from "../../services/offersApi";
import type {
  CreatePromotionalOfferPayload,
  PromotionalOfferDisplayStatus,
  PromotionalOfferRecord,
} from "../../types/api";
import { Button } from "../common/Button";
import { Card, CardBody } from "../common/Card";
import { EmptyState, ErrorState, LoadingState } from "../common/StateFeedback";

export const OFFER_WEEKDAY_OPTIONS = [
  { value: 0, shortLabel: "Mon", fullLabel: "Monday" },
  { value: 1, shortLabel: "Tue", fullLabel: "Tuesday" },
  { value: 2, shortLabel: "Wed", fullLabel: "Wednesday" },
  { value: 3, shortLabel: "Thu", fullLabel: "Thursday" },
  { value: 4, shortLabel: "Fri", fullLabel: "Friday" },
  { value: 5, shortLabel: "Sat", fullLabel: "Saturday" },
  { value: 6, shortLabel: "Sun", fullLabel: "Sunday" },
] as const;

export function getOfferStatusBadge(status: PromotionalOfferDisplayStatus): {
  label: string;
  className: string;
} {
  switch (status) {
    case "active_now":
      return { label: "Live on Home Marquee", className: "badge-success" };
    case "scheduled":
      return { label: "Scheduled (Upcoming)", className: "badge-gold" };
    case "off_day":
      return { label: "Recurring (Off Today)", className: "badge-navy" };
    case "expired":
      return { label: "Expired", className: "badge-warning" };
    case "paused":
      return { label: "Paused", className: "badge-danger" };
  }
}

export function validatePromotionalOfferForm(input: {
  title: string;
  marqueeText: string;
  startDate: string;
  endDate: string;
  weekdays: number[];
}): string | null {
  if (!input.title.trim()) {
    return "Offer title is required.";
  }
  if (!input.marqueeText.trim()) {
    return "Marquee display message is required.";
  }
  if (input.startDate && input.endDate && input.endDate < input.startDate) {
    return "Offer end date must be on or after the start date.";
  }
  if (!input.startDate && !input.endDate && input.weekdays.length === 0) {
    return "Select an offer date period (start/end date) or at least one recurring day (e.g. Wed & Fri).";
  }
  return null;
}

export interface OfferBranchOption {
  id: number;
  name: string;
  code: string;
}

export interface PromotionalOffersPanelProps {
  isOwner: boolean;
  branches: readonly OfferBranchOption[];
  assignedBranchId: number | null;
  assignedBranchName?: string | null;
  selectedBranchId?: number | null;
  refreshKey?: number;
}

export interface PromotionalOfferFormProps {
  idPrefix?: string;
  isOwner: boolean;
  branches: readonly OfferBranchOption[];
  assignedBranchId: number | null;
  assignedBranchName?: string | null;
  selectedBranchId?: number | null;
  editingOffer?: PromotionalOfferRecord | null;
  onSavingChange?: (saving: boolean) => void;
  onSuccess: (offer: PromotionalOfferRecord, message: string) => void;
  onCancel: () => void;
}

export function PromotionalOfferForm({
  idPrefix,
  isOwner,
  branches,
  assignedBranchId,
  assignedBranchName,
  selectedBranchId = null,
  editingOffer = null,
  onSavingChange,
  onSuccess,
  onCancel,
}: PromotionalOfferFormProps) {
  const generatedId = useId();
  const prefix = idPrefix ?? `offer-${generatedId}`;

  const [branchIdInput, setBranchIdInput] = useState<string>(() =>
    editingOffer
      ? editingOffer.branch_id
        ? String(editingOffer.branch_id)
        : ""
      : isOwner
        ? selectedBranchId
          ? String(selectedBranchId)
          : ""
        : assignedBranchId
          ? String(assignedBranchId)
          : ""
  );
  const [titleInput, setTitleInput] = useState<string>(() => editingOffer?.title ?? "");
  const [marqueeTextInput, setMarqueeTextInput] = useState<string>(
    () => editingOffer?.marquee_text ?? ""
  );
  const [badgeTextInput, setBadgeTextInput] = useState<string>(
    () => editingOffer?.badge_text ?? ""
  );
  const [startDateInput, setStartDateInput] = useState<string>(
    () => editingOffer?.start_date ?? ""
  );
  const [endDateInput, setEndDateInput] = useState<string>(() => editingOffer?.end_date ?? "");
  const [weekdaysInput, setWeekdaysInput] = useState<number[]>(() =>
    editingOffer ? [...editingOffer.weekdays] : []
  );
  const [saving, setSaving] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const updateSaving = (next: boolean) => {
    setSaving(next);
    onSavingChange?.(next);
  };

  const toggleWeekday = (dayValue: number) => {
    setWeekdaysInput((prev) =>
      prev.includes(dayValue)
        ? prev.filter((d) => d !== dayValue)
        : [...prev, dayValue].sort((a, b) => a - b)
    );
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setErrorBanner(null);

    const validationError = validatePromotionalOfferForm({
      title: titleInput,
      marqueeText: marqueeTextInput,
      startDate: startDateInput,
      endDate: endDateInput,
      weekdays: weekdaysInput,
    });
    if (validationError) {
      setErrorBanner(validationError);
      return;
    }

    const resolvedBranchId = isOwner
      ? branchIdInput
        ? Number(branchIdInput)
        : null
      : assignedBranchId;

    if (!isOwner && !resolvedBranchId) {
      setErrorBanner("Your account is missing an assigned branch.");
      return;
    }

    const payload: CreatePromotionalOfferPayload = {
      branch_id: resolvedBranchId,
      title: titleInput.trim(),
      marquee_text: marqueeTextInput.trim(),
      badge_text: badgeTextInput.trim() || null,
      start_date: startDateInput || null,
      end_date: endDateInput || null,
      weekdays: weekdaysInput.length > 0 ? weekdaysInput : null,
    };

    updateSaving(true);
    try {
      const savedOffer = editingOffer
        ? await updateStaffPromotionalOffer(editingOffer.id, payload)
        : await createStaffPromotionalOffer(payload);
      const message = editingOffer
        ? `Offer "${payload.title}" updated. The Home page marquee reflects your schedule automatically.`
        : `Offer "${payload.title}" published. It will display on the Home page marquee during its active IST schedule.`;
      onSuccess(savedOffer, message);
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Unable to save promotional offer."
      );
    } finally {
      updateSaving(false);
    }
  };

  const titleFieldId = `${prefix}-title`;
  const badgeFieldId = `${prefix}-badge`;
  const branchFieldId = `${prefix}-branch`;
  const marqueeFieldId = `${prefix}-marquee-text`;
  const startDateFieldId = `${prefix}-start-date`;
  const endDateFieldId = `${prefix}-end-date`;

  return (
    <form onSubmit={handleSubmit} className="filters-grid">
      {errorBanner ? (
        <div
          className="avail-banner avail-banner-error"
          role="alert"
          style={{ gridColumn: "1 / -1" }}
        >
          {errorBanner}
        </div>
      ) : null}

      <div className="field-group">
        <label htmlFor={titleFieldId} className="field-label">
          Offer Title
        </label>
        <input
          id={titleFieldId}
          type="text"
          maxLength={140}
          className="input"
          placeholder="e.g. New Year Special or Midweek Saver"
          value={titleInput}
          onChange={(e) => setTitleInput(e.target.value)}
          required
        />
      </div>

      <div className="field-group">
        <label htmlFor={badgeFieldId} className="field-label">
          Tag / Badge (optional)
        </label>
        <input
          id={badgeFieldId}
          type="text"
          maxLength={40}
          className="input"
          placeholder="e.g. WED & FRI, NEW YEAR"
          value={badgeTextInput}
          onChange={(e) => setBadgeTextInput(e.target.value)}
        />
      </div>

      <div className="field-group">
        <label htmlFor={branchFieldId} className="field-label">
          Branch Scope
        </label>
        {isOwner ? (
          <select
            id={branchFieldId}
            className="select"
            value={branchIdInput}
            onChange={(e) => setBranchIdInput(e.target.value)}
          >
            <option value="">All Branches (Company-wide)</option>
            {branches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name} ({b.code})
              </option>
            ))}
          </select>
        ) : (
          <input
            id={branchFieldId}
            type="text"
            className="input"
            value={assignedBranchName ?? `Branch #${assignedBranchId ?? ""}`}
            disabled
            readOnly
          />
        )}
      </div>

      <div className="field-group" style={{ gridColumn: "1 / -1" }}>
        <label htmlFor={marqueeFieldId} className="field-label">
          Marquee Text (shown on Home page)
        </label>
        <input
          id={marqueeFieldId}
          type="text"
          maxLength={300}
          className="input"
          placeholder="e.g. Flat 20% off AC rooms · Valid 1 Jan – 2 Jan 2026"
          value={marqueeTextInput}
          onChange={(e) => setMarqueeTextInput(e.target.value)}
          required
        />
      </div>

      <div className="field-group">
        <label htmlFor={startDateFieldId} className="field-label">
          Start Date (IST, optional for recurring)
        </label>
        <input
          id={startDateFieldId}
          type="date"
          className="input"
          value={startDateInput}
          onChange={(e) => setStartDateInput(e.target.value)}
        />
      </div>

      <div className="field-group">
        <label htmlFor={endDateFieldId} className="field-label">
          End Date (IST, visible through end of day)
        </label>
        <input
          id={endDateFieldId}
          type="date"
          className="input"
          min={startDateInput || undefined}
          value={endDateInput}
          onChange={(e) => setEndDateInput(e.target.value)}
        />
      </div>

      <div className="field-group" style={{ gridColumn: "1 / -1" }}>
        <span className="field-label">
          Offering Days of Week (IST — selected days are offering days; unselected days are non-offer days)
        </span>
        <div className="offer-weekday-picker" role="group" aria-label="Offering days of week">
          {OFFER_WEEKDAY_OPTIONS.map((day) => {
            const selected = weekdaysInput.includes(day.value);
            return (
              <button
                key={day.value}
                type="button"
                aria-pressed={selected}
                className={`offer-weekday-chip ${
                  selected ? "offer-weekday-chip-active" : ""
                }`}
                onClick={() => toggleWeekday(day.value)}
              >
                {day.shortLabel}
              </button>
            );
          })}
        </div>
        <span className="field-hint">
          Selected days (e.g. Wed &amp; Fri) are offering days and all other days are
          non-offer days (while still announced daily on the Home marquee). Leave all
          unselected if every day in the date range is an offering day.
        </span>
      </div>

      <div className="inventory-card-actions" style={{ gridColumn: "1 / -1" }}>
        <Button type="submit" variant="primary" disabled={saving}>
          <CheckCircle2 size={15} aria-hidden="true" />
          {saving ? "Saving..." : editingOffer ? "Update Offer" : "Publish Offer"}
        </Button>
        <Button type="button" variant="ghost" disabled={saving} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

export interface PromotionalOfferModalProps {
  isOpen: boolean;
  isOwner: boolean;
  branches: readonly OfferBranchOption[];
  assignedBranchId: number | null;
  assignedBranchName?: string | null;
  selectedBranchId?: number | null;
  onClose: () => void;
  onCreated?: (offer: PromotionalOfferRecord, message: string) => void;
}

export function PromotionalOfferModal({
  isOpen,
  isOwner,
  branches,
  assignedBranchId,
  assignedBranchName,
  selectedBranchId = null,
  onClose,
  onCreated,
}: PromotionalOfferModalProps) {
  const headingId = useId();
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !isSaving) {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, isSaving, onClose]);

  if (!isOpen) {
    return null;
  }

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget && !isSaving) {
          onClose();
        }
      }}
    >
      <div
        className="modal-dialog modal-dialog-lg"
        role="dialog"
        aria-modal="true"
        aria-labelledby={headingId}
      >
        <div className="modal-header">
          <div>
            <span className="eyebrow">Home Screen Marquee · Asia/Kolkata (IST)</span>
            <h3 id={headingId} style={{ marginTop: "4px" }}>
              Post Promotional Offer
            </h3>
          </div>
          <button
            type="button"
            className="icon-btn"
            onClick={onClose}
            disabled={isSaving}
            aria-label="Close post offer dialog"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <div className="modal-body">
          <PromotionalOfferForm
            idPrefix="quick-offer"
            isOwner={isOwner}
            branches={branches}
            assignedBranchId={assignedBranchId}
            assignedBranchName={assignedBranchName}
            selectedBranchId={selectedBranchId}
            onSavingChange={setIsSaving}
            onSuccess={(offer, message) => {
              onCreated?.(offer, message);
              onClose();
            }}
            onCancel={onClose}
          />
        </div>
      </div>
    </div>
  );
}

export function PromotionalOffersPanel({
  isOwner,
  branches,
  assignedBranchId,
  assignedBranchName,
  selectedBranchId = null,
  refreshKey = 0,
}: PromotionalOffersPanelProps) {
  const effectiveFilterBranchId = isOwner ? selectedBranchId : assignedBranchId;

  const offersState = useAsyncData(
    (signal) =>
      fetchStaffPromotionalOffers(
        { branch_id: effectiveFilterBranchId },
        signal
      ),
    [effectiveFilterBranchId, refreshKey]
  );

  const [formOpen, setFormOpen] = useState(false);
  const [editingOffer, setEditingOffer] = useState<PromotionalOfferRecord | null>(null);
  const [busyOfferId, setBusyOfferId] = useState<number | null>(null);
  const [banner, setBanner] = useState<{ type: "success" | "error"; message: string } | null>(null);

  const openCreateForm = () => {
    setBanner(null);
    setEditingOffer(null);
    setFormOpen(true);
  };

  const openEditForm = (offer: PromotionalOfferRecord) => {
    setBanner(null);
    setEditingOffer(offer);
    setFormOpen(true);
  };

  const handleToggleStatus = async (offer: PromotionalOfferRecord) => {
    setBanner(null);
    setBusyOfferId(offer.id);
    try {
      await toggleStaffPromotionalOfferStatus(offer.id, !offer.is_active);
      setBanner({
        type: "success",
        message: `Offer "${offer.title}" is now ${!offer.is_active ? "active" : "paused"}.`,
      });
      offersState.reload();
    } catch (err) {
      setBanner({
        type: "error",
        message: err instanceof Error ? err.message : "Unable to update offer status.",
      });
    } finally {
      setBusyOfferId(null);
    }
  };

  const handleDelete = async (offer: PromotionalOfferRecord) => {
    setBanner(null);
    setBusyOfferId(offer.id);
    try {
      await deleteStaffPromotionalOffer(offer.id);
      setBanner({
        type: "success",
        message: `Offer "${offer.title}" deleted.`,
      });
      offersState.reload();
    } catch (err) {
      setBanner({
        type: "error",
        message: err instanceof Error ? err.message : "Unable to delete offer.",
      });
    } finally {
      setBusyOfferId(null);
    }
  };

  const offers = offersState.data ?? [];

  return (
    <section className="ops-section-card" aria-labelledby="home-offers-marquee-heading">
      <div className="ops-section-header">
        <div className="ops-section-title-group">
          <span className="eyebrow">Home Screen Marquee · Asia/Kolkata (IST)</span>
          <h2 id="home-offers-marquee-heading" style={{ fontSize: "1.2rem" }}>
            Promotional Offers &amp; Home Ticker
          </h2>
          <p className="ops-status-note">
            Post scheduled date-range offers (displayed through 11:59 PM IST on the end date) or
            recurring weekday offers (e.g., every Wednesday &amp; Friday, displayed daily on the Home
            page marquee while active).
          </p>
        </div>

        <Button variant="primary" size="sm" onClick={openCreateForm}>
          <Plus size={15} aria-hidden="true" />
          Post New Offer
        </Button>
      </div>

      {banner ? (
        <div
          className={`avail-banner ${
            banner.type === "success" ? "avail-banner-success" : "avail-banner-error"
          }`}
          role={banner.type === "error" ? "alert" : "status"}
          style={{ marginBottom: "14px" }}
        >
          {banner.message}
        </div>
      ) : null}

      {formOpen ? (
        <Card style={{ marginBottom: "16px" }}>
          <CardBody className="detail-card-body">
            <h3 style={{ fontSize: "1.05rem" }}>
              {editingOffer ? `Edit Offer: ${editingOffer.title}` : "Create Home Marquee Offer"}
            </h3>
            <PromotionalOfferForm
              key={editingOffer ? `edit-${editingOffer.id}` : "create-inline"}
              idPrefix="offer"
              isOwner={isOwner}
              branches={branches}
              assignedBranchId={assignedBranchId}
              assignedBranchName={assignedBranchName}
              selectedBranchId={selectedBranchId}
              editingOffer={editingOffer}
              onSuccess={(_offer, message) => {
                setBanner({ type: "success", message });
                setFormOpen(false);
                setEditingOffer(null);
                offersState.reload();
              }}
              onCancel={() => {
                setFormOpen(false);
                setEditingOffer(null);
              }}
            />
          </CardBody>
        </Card>
      ) : null}

      {offersState.loading ? <LoadingState label="Loading promotional offers..." /> : null}

      {!offersState.loading && offersState.error ? (
        <ErrorState
          title="Unable to load promotional offers"
          message={offersState.error}
          onRetry={offersState.reload}
        />
      ) : null}

      {!offersState.loading && !offersState.error && offers.length === 0 ? (
        <EmptyState
          icon={<Megaphone size={24} />}
          title="No promotional offers posted yet"
          message="Post an offer with a date range or recurring weekdays (such as Wednesday & Friday) to display it in the Home page text marquee."
          action={
            <Button variant="primary" size="sm" onClick={openCreateForm}>
              <Plus size={15} aria-hidden="true" />
              Post First Offer
            </Button>
          }
        />
      ) : null}

      {!offersState.loading && !offersState.error && offers.length > 0 ? (
        <div className="grid grid-3">
          {offers.map((offer) => {
            const statusMeta = getOfferStatusBadge(offer.display_status);
            return (
              <Card key={offer.id} className={!offer.is_active ? "card-muted" : undefined}>
                <CardBody className="room-card-body">
                  <div className="room-card-top">
                    <span className="badge badge-gold">
                      {offer.branch_name ?? "All Branches"}
                    </span>
                    <div className="detail-badges-row">
                      <span className={`badge ${statusMeta.className}`}>{statusMeta.label}</span>
                      {offer.display_status === "active_now" && offer.weekdays.length > 0 ? (
                        <span
                          className={`badge ${
                            offer.is_offering_day_today ? "badge-gold" : "badge-neutral"
                          }`}
                        >
                          {offer.is_offering_day_today
                            ? "Offering Day Today"
                            : "Non-Offer Day Today"}
                        </span>
                      ) : null}
                    </div>
                  </div>

                  <div>
                    <h3>{offer.title}</h3>
                    {offer.badge_text ? (
                      <div style={{ marginTop: "6px" }}>
                        <span className="badge badge-neutral">{offer.badge_text}</span>
                      </div>
                    ) : null}
                    <p className="rate-subtext" style={{ marginTop: "8px", color: "var(--color-text-primary)" }}>
                      {offer.marquee_text}
                    </p>
                    <p className="rate-subtext" style={{ marginTop: "6px", display: "flex", alignItems: "center", gap: "6px" }}>
                      <Calendar size={13} aria-hidden="true" />
                      <span>{offer.schedule_label}</span>
                    </p>
                  </div>

                  <div className="inventory-card-actions">
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={busyOfferId === offer.id}
                      onClick={() => openEditForm(offer)}
                    >
                      <Edit3 size={14} aria-hidden="true" />
                      Edit
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={busyOfferId === offer.id}
                      onClick={() => void handleToggleStatus(offer)}
                    >
                      <Power size={14} aria-hidden="true" />
                      {offer.is_active ? "Pause" : "Activate"}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={busyOfferId === offer.id}
                      onClick={() => void handleDelete(offer)}
                    >
                      <Trash2 size={14} aria-hidden="true" />
                      Delete
                    </Button>
                  </div>
                </CardBody>
              </Card>
            );
          })}
        </div>
      ) : null}
    </section>
  );
}
