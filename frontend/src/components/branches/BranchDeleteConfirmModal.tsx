import { AlertTriangle, Trash2, X } from "lucide-react";
import { useEffect, useState } from "react";
import type { AdminBranchRecord } from "../../types/api";
import { Button } from "../common/Button.tsx";

export interface BranchDeleteConfirmModalProps {
  branch: AdminBranchRecord | null;
  submitting?: boolean;
  error?: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}

const PROTECTED_CORE_BRANCH_IDS = new Set([3, 4]); // Hayathnagar (3), LB Nagar (4)

export function BranchDeleteConfirmModal({
  branch,
  submitting = false,
  error = null,
  onConfirm,
  onCancel,
}: BranchDeleteConfirmModalProps) {
  const [confirmCode, setConfirmCode] = useState("");

  useEffect(() => {
    setConfirmCode("");
  }, [branch?.id]);

  if (!branch) {
    return null;
  }

  const isCoreBranch = PROTECTED_CORE_BRANCH_IDS.has(branch.id);
  const hasDependencies =
    branch.total_rooms_count > 0 ||
    branch.total_bookings_count > 0 ||
    branch.active_managers_count > 0;
  const isBlocked = isCoreBranch || hasDependencies;
  const expectedCode = branch.code.trim().toUpperCase();
  const codeMatches = confirmCode.trim().toUpperCase() === expectedCode;

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="branch-delete-modal-title"
    >
      <div className="modal-dialog modal-dialog-md">
        <div className="modal-header">
          <div>
            <span className="eyebrow" style={{ color: "var(--color-danger, #C0392B)" }}>
              Danger Zone · Permanent Deletion
            </span>
            <h2 id="branch-delete-modal-title">Delete {branch.name}?</h2>
          </div>
          <button
            type="button"
            className="icon-btn"
            onClick={onCancel}
            disabled={submitting}
            aria-label="Close modal"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <div className="modal-body">
          {error ? (
            <div
              className="avail-banner avail-banner-error"
              role="alert"
              style={{ marginBottom: "var(--space-3)" }}
            >
              <span>{error}</span>
            </div>
          ) : null}

          <div
            className="avail-banner avail-banner-error"
            role="alert"
            style={{ marginBottom: "var(--space-3)" }}
          >
            <div className="avail-banner-title">
              <AlertTriangle size={16} aria-hidden="true" />
              <span>Warning: This action cannot be undone</span>
            </div>
            <span>
              Permanently deleting <strong>{branch.name}</strong> ({branch.code}) will remove this
              branch record and any linked branch gallery photos forever.
            </span>
          </div>

          <div className="ops-cell-secondary" style={{ marginBottom: "var(--space-3)" }}>
            Property ID: <strong>#{branch.id}</strong> &middot; City:{" "}
            <strong>{branch.city}</strong> &middot; Rooms:{" "}
            <strong>{branch.total_rooms_count}</strong> &middot; Total Bookings:{" "}
            <strong>{branch.total_bookings_count}</strong> &middot; Active Managers:{" "}
            <strong>{branch.active_managers_count}</strong>
          </div>

          {isCoreBranch ? (
            <div className="avail-banner avail-banner-warning" role="alert">
              <div className="avail-banner-title">
                <AlertTriangle size={16} aria-hidden="true" />
                <span>Protected core branch</span>
              </div>
              <span>
                Core HotelHGrand properties cannot be permanently deleted. Use{" "}
                <strong>Deactivate</strong> instead to hide this branch while preserving historical
                records.
              </span>
            </div>
          ) : hasDependencies ? (
            <div className="avail-banner avail-banner-warning" role="alert">
              <div className="avail-banner-title">
                <AlertTriangle size={16} aria-hidden="true" />
                <span>Deletion blocked by linked records</span>
              </div>
              <span>
                This branch still has {branch.total_rooms_count} room(s),{" "}
                {branch.total_bookings_count} booking(s), and {branch.active_managers_count} active
                manager(s). Remove linked records first or use <strong>Deactivate</strong> instead.
              </span>
            </div>
          ) : (
          <div className="field-group">
              <label htmlFor="branch-delete-confirm-code" className="field-label">
                Type <strong>{expectedCode}</strong> to confirm permanent deletion:
              </label>
              <input
                id="branch-delete-confirm-code"
                type="text"
                className="input"
                value={confirmCode}
                onChange={(e) => setConfirmCode(e.target.value)}
                placeholder={expectedCode}
                autoComplete="off"
                disabled={submitting}
              />
            </div>
          )}

          <div className="modal-footer" style={{ marginTop: "var(--space-4)" }}>
            <Button type="button" variant="secondary" onClick={onCancel} disabled={submitting}>
              Cancel
            </Button>
            <Button
              type="button"
              variant="secondary"
              className="ops-btn-danger"
              disabled={submitting || isBlocked || !codeMatches}
              onClick={onConfirm}
            >
              <Trash2 size={14} aria-hidden="true" />
              {submitting ? "Deleting..." : "Delete Permanently"}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
