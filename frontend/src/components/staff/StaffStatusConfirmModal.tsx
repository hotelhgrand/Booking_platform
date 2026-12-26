import { AlertTriangle, Power, X } from "lucide-react";
import { useEffect } from "react";
import type { BranchManagerRecord, PublicBranch } from "../../types/api";
import { formatManagerBranchLabel } from "../../utils/staffManagement.ts";
import { Button } from "../common/Button.tsx";

export interface StaffStatusConfirmModalProps {
  manager: BranchManagerRecord | null;
  branches: readonly PublicBranch[];
  submitting: boolean;
  error?: string | null;
  reason?: string;
  reassignBranchId?: string;
  onReasonChange?: (reason: string) => void;
  onReassignBranchIdChange?: (branchId: string) => void;
  onConfirm: () => void;
  onCancel: () => void;
}

export function StaffStatusConfirmModal({
  manager,
  branches,
  submitting,
  error = null,
  reason = "",
  reassignBranchId = "",
  onReasonChange,
  onReassignBranchIdChange,
  onConfirm,
  onCancel,
}: StaffStatusConfirmModalProps) {
  useEffect(() => {
    if (!manager) {
      return;
    }
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !submitting) {
        onCancel();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [manager, submitting, onCancel]);

  if (!manager) {
    return null;
  }

  const branchInfo = formatManagerBranchLabel(manager, branches);

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) {
          onCancel();
        }
      }}
    >
      <div
        className="modal-dialog modal-dialog-md"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="staff-deactivate-title"
        aria-describedby="staff-deactivate-desc"
      >
        <div className="modal-header">
          <div>
            <span className="eyebrow">Confirm Account Deactivation</span>
            <h2
              id="staff-deactivate-title"
              style={{ fontSize: "1.35rem", marginTop: "4px" }}
            >
              Deactivate {manager.full_name}?
            </h2>
          </div>

          <button
            type="button"
            className="icon-btn"
            onClick={onCancel}
            disabled={submitting}
            aria-label="Close confirmation dialog"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <div className="modal-body">
          {error ? (
            <div className="avail-banner avail-banner-error" role="alert">
              {error}
            </div>
          ) : null}

          <div className="avail-banner avail-banner-warning" id="staff-deactivate-desc">
            <div className="avail-banner-title">
              <AlertTriangle size={17} aria-hidden="true" />
              <span>Immediate access revocation</span>
            </div>
            <span>
              Deactivating <strong>{manager.full_name}</strong> ({manager.email}) for{" "}
              <strong>{branchInfo.name}</strong> immediately blocks their access to all protected
              branch APIs and prevents refresh tokens from restoring their session. You can
              You can reactivate this account later at any time.
            </span>
          </div>

          {onReassignBranchIdChange ? (
            <div className="field-group">
              <label htmlFor="mgr-deact-reassign" className="field-label">
                Reassign Branch Before Deactivation (Optional)
              </label>
              <select
                id="mgr-deact-reassign"
                className="select"
                value={reassignBranchId}
                onChange={(e) => onReassignBranchIdChange(e.target.value)}
                disabled={submitting}
              >
                <option value="">Keep current branch ({branchInfo.name})</option>
                {branches
                  .filter((b) => b.id !== manager.branch_id)
                  .map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name} ({b.code})
                    </option>
                  ))}
              </select>
            </div>
          ) : null}

          {onReasonChange ? (
            <div className="field-group">
              <label htmlFor="mgr-deact-reason" className="field-label">
                Deactivation Reason (Recorded in Audit Log)
              </label>
              <textarea
                id="mgr-deact-reason"
                className="textarea"
                rows={2}
                placeholder="Optional note for audit trail..."
                value={reason}
                onChange={(e) => onReasonChange(e.target.value)}
                disabled={submitting}
              />
            </div>
          ) : null}

          <div className="modal-footer">
            <Button
              type="button"
              variant="secondary"
              onClick={onCancel}
              disabled={submitting}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="secondary"
              className="ops-btn-danger"
              onClick={onConfirm}
              disabled={submitting}
            >
              <Power size={15} aria-hidden="true" />
              {submitting ? "Deactivating..." : "Confirm Deactivation"}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
