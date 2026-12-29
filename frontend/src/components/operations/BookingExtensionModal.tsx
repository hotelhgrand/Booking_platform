import { AlertTriangle, BedDouble, CalendarPlus, X } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import type { ExtendBookingPayload, StaffBooking } from "../../types/api";
import { formatInr } from "../../utils/format.ts";
import {
  buildExtendCheckOutPreview,
  formatBookingDateTime,
  formatBookingDuration,
  getBookingTypeLabel,
} from "../../utils/operations.ts";
import { Button } from "../common/Button.tsx";

export interface BookingExtensionModalProps {
  booking: StaffBooking | null;
  submitting?: boolean;
  errorMessage?: string | null;
  onDismissError?: () => void;
  onClose: () => void;
  onSubmit: (bookingId: number, payload: ExtendBookingPayload) => void | Promise<void>;
}

const HOURLY_PRESETS = [1, 2, 4, 6] as const;
const FULL_DAY_PRESETS = [1, 2, 3] as const;

export function BookingExtensionModal({
  booking,
  submitting = false,
  errorMessage = null,
  onDismissError,
  onClose,
  onSubmit,
}: BookingExtensionModalProps) {
  const [unitsInput, setUnitsInput] = useState<string>("1");
  const [reasonInput, setReasonInput] = useState<string>("");
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    setUnitsInput("1");
    setReasonInput("");
    setLocalError(null);
  }, [booking?.id]);

  if (!booking) {
    return null;
  }

  const isFullDay = booking.booking_type === "full_day";
  const unitLabel = isFullDay ? "day" : "hour";
  const presets = isFullDay ? FULL_DAY_PRESETS : HOURLY_PRESETS;
  const parsedUnits = Number(unitsInput.trim());
  const preview = buildExtendCheckOutPreview(booking, parsedUnits);
  const displayedError = localError || errorMessage;
  const roomLabel = booking.room?.room_number
    ? `Room ${booking.room.room_number}`
    : `Room #${booking.room_id}`;

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setLocalError(null);
    if (!Number.isInteger(parsedUnits) || parsedUnits < 1) {
      setLocalError(
        `Enter a valid whole number of ${unitLabel}(s) (minimum 1).`
      );
      return;
    }
    const payload: ExtendBookingPayload = {
      ...(isFullDay ? { extend_days: parsedUnits } : { extend_hours: parsedUnits }),
      ...(reasonInput.trim() ? { reason: reasonInput.trim() } : {}),
    };
    void onSubmit(booking.id, payload);
  };

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="booking-extend-modal-title"
    >
      <div className="modal-dialog">
        <div className="modal-header">
          <div>
            <span className="eyebrow">Staff Stay Extension</span>
            <h2 id="booking-extend-modal-title">
              Extend Stay &middot; {booking.booking_reference}
            </h2>
          </div>
          <button
            type="button"
            className="icon-btn"
            onClick={onClose}
            disabled={submitting}
            aria-label="Close stay extension modal"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <form className="modal-body" onSubmit={handleSubmit} noValidate>
          <div className="ops-modal-summary-grid">
            <div>
              <span className="field-label">Guest</span>
              <div className="ops-cell-primary">
                {booking.guest?.full_name || booking.customer?.full_name || `Customer #${booking.user_id}`}
              </div>
            </div>
            <div>
              <span className="field-label">Assigned Same Room</span>
              <div className="ops-cell-primary" style={{ display: "flex", alignItems: "center", gap: "6px" }}>
                <BedDouble size={15} aria-hidden="true" />
                {roomLabel}
              </div>
            </div>
            <div>
              <span className="field-label">Current Duration</span>
              <div className="ops-cell-primary">
                {formatBookingDuration(booking.booking_type, booking.duration_units)} ({getBookingTypeLabel(booking.booking_type)})
              </div>
            </div>
            <div>
              <span className="field-label">Paid / Current Total</span>
              <div className="ops-cell-primary">
                {formatInr(booking.paid_amount ?? 0)} / {formatInr(booking.total_amount)}
              </div>
            </div>
          </div>

          <div className="avail-banner" style={{ border: "1px solid var(--color-border)", marginTop: "var(--space-3)" }}>
            <div>
              <strong>Current Check-Out:</strong> {formatBookingDateTime(booking.check_out_at)}
            </div>
            {preview.newCheckOutIso ? (
              <div style={{ marginTop: "4px" }}>
                <strong>Extended Check-Out Preview:</strong>{" "}
                {formatBookingDateTime(preview.newCheckOutIso)} (
                {formatBookingDuration(booking.booking_type, preview.newDurationUnits)})
              </div>
            ) : null}
          </div>

          {displayedError ? (
            <div className="avail-banner avail-banner-error" role="alert" style={{ marginTop: "var(--space-3)" }}>
              <div className="override-card-top">
                <span className="avail-banner-title">
                  <AlertTriangle size={16} aria-hidden="true" />
                  <span>{displayedError}</span>
                </span>
                {onDismissError && errorMessage && !localError ? (
                  <button type="button" className="inline-link-btn" onClick={onDismissError}>
                    Dismiss
                  </button>
                ) : null}
              </div>
            </div>
          ) : null}

          <div className="field-group" style={{ marginTop: "var(--space-3)" }}>
            <label htmlFor="extend-units-input" className="field-label">
              {isFullDay ? "Additional Days (+24h each) *" : "Additional Hours *"}
            </label>
            <div className="detail-badges-row" style={{ marginBottom: "var(--space-2)" }}>
              {presets.map((preset) => (
                <Button
                  key={preset}
                  type="button"
                  size="sm"
                  variant={parsedUnits === preset ? "primary" : "secondary"}
                  disabled={submitting}
                  onClick={() => {
                    setUnitsInput(String(preset));
                    setLocalError(null);
                  }}
                >
                  +{preset} {unitLabel}
                  {preset === 1 ? "" : "s"}
                </Button>
              ))}
            </div>
            <input
              id="extend-units-input"
              type="number"
              min={1}
              step={1}
              className="input"
              value={unitsInput}
              disabled={submitting}
              onChange={(e) => {
                setUnitsInput(e.target.value);
                setLocalError(null);
              }}
            />
          </div>

          <div className="field-group" style={{ marginTop: "var(--space-3)" }}>
            <label htmlFor="extend-reason-input" className="field-label">
              Extension Note / Reason (optional, recorded in audit log)
            </label>
            <input
              id="extend-reason-input"
              type="text"
              maxLength={500}
              className="input"
              placeholder="e.g. Guest requested extra 24 hours stay in same room"
              value={reasonInput}
              disabled={submitting}
              onChange={(e) => setReasonInput(e.target.value)}
            />
            <span className="field-hint">
              Total is recalculated from current branch pricing rules while preserving existing payments.
              Blocked automatically if another reservation or cleaning turnaround conflicts on {roomLabel}.
            </span>
          </div>

          <div className="modal-footer" style={{ marginTop: "var(--space-4)" }}>
            <Button type="button" variant="ghost" onClick={onClose} disabled={submitting}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={submitting}>
              <CalendarPlus size={15} aria-hidden="true" />
              {submitting ? "Extending Stay..." : "Confirm Stay Extension"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
