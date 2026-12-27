import {
  AlertTriangle,
  Building2,
  Calendar,
  Check,
  Copy,
  Edit3,
  Eye,
  EyeOff,
  KeyRound,
  Mail,
  Phone,
  Power,
  ShieldCheck,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { fetchBranchManager, resetBranchManagerPassword, revokeBranchManagerSessions } from "../../services/staffApi.ts";
import type { BranchManagerRecord, PublicBranch } from "../../types/api";
import {
  formatManagerBranchLabel,
  formatManagerCreatedDate,
} from "../../utils/staffManagement.ts";
import { Button } from "../common/Button.tsx";
import { LoadingState } from "../common/StateFeedback.tsx";

export interface StaffManagerDetailModalViewProps {
  isOpen: boolean;
  manager: BranchManagerRecord | null;
  branches: readonly PublicBranch[];
  loading?: boolean;
  error?: string | null;
  onClose: () => void;
  onEdit: (manager: BranchManagerRecord) => void;
  onRequestStatusToggle: (manager: BranchManagerRecord) => void;
  onPasswordResetSuccess?: (updatedManager: BranchManagerRecord) => void;
}

export function StaffManagerDetailModalView({
  isOpen,
  manager,
  branches,
  loading = false,
  error = null,
  onClose,
  onEdit,
  onRequestStatusToggle,
  onPasswordResetSuccess,
}: StaffManagerDetailModalViewProps) {
  const [customNewPw, setCustomNewPw] = useState("");
  const [confirmNewPw, setConfirmNewPw] = useState("");
  const [showNewPw, setShowNewPw] = useState(false);
  const [confirmResetOpen, setConfirmResetOpen] = useState(false);
  const [resetBusy, setResetBusy] = useState(false);
  const [resetMessage, setResetMessage] = useState<string | null>(null);
  const [generatedTempPw, setGeneratedTempPw] = useState<string | null>(null);
  const [copiedTempPw, setCopiedTempPw] = useState(false);
  const [resetError, setResetError] = useState<string | null>(null);
  const [revokeBusy, setRevokeBusy] = useState(false);

  useEffect(() => {
    setCustomNewPw("");
    setConfirmNewPw("");
    setShowNewPw(false);
    setConfirmResetOpen(false);
    setResetMessage(null);
    setGeneratedTempPw(null);
    setCopiedTempPw(false);
    setResetError(null);
  }, [manager?.id, isOpen]);

  if (!isOpen || !manager) {
    return null;
  }

  const branchInfo = formatManagerBranchLabel(manager, branches);
  const createdLabel = formatManagerCreatedDate(manager.created_at);
  const lastLoginLabel = manager.last_login_at
    ? formatManagerCreatedDate(manager.last_login_at)
    : "Never signed in";

  const handleRequestResetPassword = () => {
    setResetError(null);
    setResetMessage(null);
    setGeneratedTempPw(null);
    setCopiedTempPw(false);

    const trimmedNew = customNewPw.trim();
    const trimmedConfirm = confirmNewPw.trim();
    if (trimmedNew || trimmedConfirm) {
      if (trimmedNew.length < 8) {
        setResetError("New password must be at least 8 characters long.");
        return;
      }
      if (trimmedNew !== trimmedConfirm) {
        setResetError("New password and confirmation do not match.");
        return;
      }
    }
    setConfirmResetOpen(true);
  };

  const handleConfirmResetPassword = async () => {
    setResetBusy(true);
    setResetError(null);
    setResetMessage(null);
    setGeneratedTempPw(null);
    setCopiedTempPw(false);
    try {
      const trimmedNew = customNewPw.trim();
      const trimmedConfirm = confirmNewPw.trim();
      const resp = await resetBranchManagerPassword(
        manager.id,
        trimmedNew
          ? {
              new_password: trimmedNew,
              confirm_password: trimmedConfirm,
              require_password_change: false,
            }
          : {
              require_password_change: false,
            }
      );
      setResetMessage(resp.message);
      setGeneratedTempPw(resp.temporary_password ?? null);
      setCustomNewPw("");
      setConfirmNewPw("");
      setConfirmResetOpen(false);
      onPasswordResetSuccess?.(resp.branch_manager);
    } catch (err) {
      setConfirmResetOpen(false);
      setResetError(err instanceof Error ? err.message : "Could not reset manager password.");
    } finally {
      setResetBusy(false);
    }
  };

  const handleCopyTempPw = async () => {
    if (!generatedTempPw || typeof navigator === "undefined" || !navigator.clipboard) {
      return;
    }
    try {
      await navigator.clipboard.writeText(generatedTempPw);
      setCopiedTempPw(true);
    } catch {
      setCopiedTempPw(false);
    }
  };

  const handleRevokeSessions = async () => {
    setRevokeBusy(true);
    setResetError(null);
    setResetMessage(null);
    try {
      const resp = await revokeBranchManagerSessions(manager.id, "Manual session revocation by Owner");
      setResetMessage(resp.message);
      onPasswordResetSuccess?.(resp.branch_manager);
    } catch (err) {
      setResetError(err instanceof Error ? err.message : "Could not revoke manager active sessions.");
    } finally {
      setRevokeBusy(false);
    }
  };

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          onClose();
        }
      }}
    >
      <div
        className="modal-dialog modal-dialog-md"
        role="dialog"
        aria-modal="true"
        aria-labelledby="staff-detail-modal-title"
      >
        <div className="modal-header">
          <div>
            <span className="eyebrow">Branch Manager Profile</span>
            <h2
              id="staff-detail-modal-title"
              style={{ fontSize: "1.35rem", marginTop: "4px" }}
            >
              {manager.full_name}
            </h2>
          </div>

          <button
            type="button"
            className="icon-btn"
            onClick={onClose}
            aria-label="Close manager details"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <div className="modal-body">
          {loading ? <LoadingState label="Refreshing manager details..." /> : null}

          {error ? (
            <div className="avail-banner avail-banner-warning" role="alert">
              <div className="avail-banner-title">Showing cached manager details</div>
              <span>{error}</span>
            </div>
          ) : null}

          <div className="detail-badges-row">
            <span className={`badge ${manager.is_active ? "badge-success" : "badge-danger"}`}>
              {manager.is_active ? "Active Account" : "Deactivated Account"}
            </span>
            <span className="badge badge-navy">Role: Branch Manager</span>
            {branchInfo.meta ? <span className="badge badge-gold">{branchInfo.meta}</span> : null}
          </div>

          <div className="booking-review-grid">
            <div className="booking-review-item">
              <span className="field-label">Email Address</span>
              <span
                className="ops-cell-mono"
                style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}
              >
                <Mail size={14} aria-hidden="true" />
                {manager.email}
              </span>
            </div>

            <div className="booking-review-item">
              <span className="field-label">Assigned Branch</span>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "6px", fontWeight: 600 }}>
                <Building2 size={14} aria-hidden="true" />
                {branchInfo.name}
              </span>
            </div>

            <div className="booking-review-item">
              <span className="field-label">Phone Number</span>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}>
                <Phone size={14} aria-hidden="true" />
                {manager.phone ?? "Not provided"}
              </span>
            </div>

            <div className="booking-review-item">
              <span className="field-label">Created &amp; Last Login</span>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}>
                <Calendar size={14} aria-hidden="true" />
                {createdLabel} · Last login: {lastLoginLabel}
              </span>
            </div>
          </div>

          <div className="booking-review-item">
            <span className="field-label">Security &amp; Scope</span>
            <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: "10px" }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "6px", fontSize: "0.875rem" }}>
                <ShieldCheck size={15} aria-hidden="true" />
                Scoped strictly to {branchInfo.name}. Session token version v{manager.token_version ?? 1}.
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={revokeBusy || resetBusy}
                onClick={() => void handleRevokeSessions()}
              >
                {revokeBusy ? "Revoking..." : "Revoke Active Sessions"}
              </Button>
            </div>
          </div>

          <div className="booking-review-item" style={{ marginTop: "var(--space-2)" }}>
            <span className="field-label">Change / Reset Password</span>
            <p className="field-hint" style={{ marginBottom: "8px" }}>
              Set a new password for this branch manager or leave blank to auto-generate one. Active
              sessions are immediately invalidated and audited.
            </p>
            {resetError ? (
              <div className="avail-banner avail-banner-error" role="alert" style={{ marginBottom: "8px" }}>
                <span>{resetError}</span>
              </div>
            ) : null}
            {resetMessage ? (
              <div className="avail-banner avail-banner-success" role="status" style={{ marginBottom: "8px" }}>
                <span>{resetMessage}</span>
                {generatedTempPw ? (
                  <div style={{ marginTop: "8px", display: "grid", gap: "6px" }}>
                    <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "8px" }}>
                      <span>One-time generated password:</span>
                      <strong className="ops-cell-mono" data-testid="generated-temp-password">
                        {generatedTempPw}
                      </strong>
                      <Button type="button" variant="secondary" size="sm" onClick={() => void handleCopyTempPw()}>
                        {copiedTempPw ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
                        {copiedTempPw ? "Copied" : "Copy"}
                      </Button>
                    </div>
                    <span className="field-hint">
                      Shown once only — copy and share securely with the manager.
                    </span>
                  </div>
                ) : null}
              </div>
            ) : null}
            <div className="form-grid-2" style={{ gap: "8px", marginBottom: "8px" }}>
              <div className="search-input-wrap">
                <input
                  type={showNewPw ? "text" : "password"}
                  className="input"
                  style={{ paddingRight: "40px" }}
                  value={customNewPw}
                  onChange={(e) => {
                    setCustomNewPw(e.target.value);
                    setConfirmResetOpen(false);
                  }}
                  placeholder="New password (blank to auto-generate)"
                  aria-label="New manager password"
                  disabled={resetBusy}
                />
                <button
                  type="button"
                  className="search-clear-btn"
                  onClick={() => setShowNewPw((prev) => !prev)}
                  aria-label={showNewPw ? "Hide password" : "Show password"}
                >
                  {showNewPw ? <EyeOff size={15} aria-hidden="true" /> : <Eye size={15} aria-hidden="true" />}
                </button>
              </div>
              <input
                type={showNewPw ? "text" : "password"}
                className="input"
                value={confirmNewPw}
                onChange={(e) => {
                  setConfirmNewPw(e.target.value);
                  setConfirmResetOpen(false);
                }}
                placeholder="Confirm new password"
                aria-label="Confirm new manager password"
                disabled={resetBusy}
              />
            </div>

            {confirmResetOpen ? (
              <div
                className="avail-banner avail-banner-warning"
                role="alertdialog"
                aria-label="Confirm manager password reset"
                style={{ marginBottom: "8px", display: "grid", gap: "8px" }}
              >
                <div className="avail-banner-title">
                  <AlertTriangle size={16} aria-hidden="true" />
                  <span>
                    Confirm password change for {manager.full_name} ({branchInfo.name})?
                  </span>
                </div>
                <span style={{ fontSize: "0.875rem" }}>
                  This immediately updates the manager&apos;s password, revokes all active sessions,
                  and records an Owner audit entry.
                </span>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "8px" }}>
                  <Button
                    type="button"
                    variant="primary"
                    size="sm"
                    disabled={resetBusy}
                    onClick={() => void handleConfirmResetPassword()}
                  >
                    <KeyRound size={14} aria-hidden="true" />
                    {resetBusy ? "Applying..." : "Confirm Password Reset"}
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={resetBusy}
                    onClick={() => setConfirmResetOpen(false)}
                  >
                    Cancel
                  </Button>
                </div>
              </div>
            ) : (
              <div>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={resetBusy}
                  onClick={handleRequestResetPassword}
                >
                  <KeyRound size={14} aria-hidden="true" />
                  Change / Reset Password
                </Button>
              </div>
            )}
          </div>

          <div className="modal-footer">
            <Button variant="ghost" onClick={onClose}>
              Close
            </Button>
            <Button
              variant="secondary"
              className={manager.is_active ? "ops-btn-danger-outline" : undefined}
              onClick={() => onRequestStatusToggle(manager)}
            >
              <Power size={15} aria-hidden="true" />
              {manager.is_active ? "Deactivate" : "Activate"}
            </Button>
            <Button variant="primary" onClick={() => onEdit(manager)}>
              <Edit3 size={15} aria-hidden="true" />
              Edit Manager
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}

export interface StaffManagerDetailModalProps {
  manager: BranchManagerRecord | null;
  branches: readonly PublicBranch[];
  onClose: () => void;
  onEdit: (manager: BranchManagerRecord) => void;
  onRequestStatusToggle: (manager: BranchManagerRecord) => void;
  onPasswordResetSuccess?: (updatedManager: BranchManagerRecord) => void;
}

export function StaffManagerDetailModal({
  manager,
  branches,
  onClose,
  onEdit,
  onRequestStatusToggle,
  onPasswordResetSuccess,
}: StaffManagerDetailModalProps) {
  const [freshManager, setFreshManager] = useState<BranchManagerRecord | null>(manager);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setFreshManager(manager);
    setError(null);
    if (!manager) {
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    setLoading(true);
    fetchBranchManager(manager.id, controller.signal)
      .then((loaded) => {
        if (!controller.signal.aborted) {
          setFreshManager(loaded);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : "Could not refresh manager profile.");
          setLoading(false);
        }
      });

    return () => {
      controller.abort();
    };
  }, [manager]);

  useEffect(() => {
    if (!manager) {
      return;
    }
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [manager, onClose]);

  return (
    <StaffManagerDetailModalView
      isOpen={Boolean(manager)}
      manager={freshManager ?? manager}
      branches={branches}
      loading={loading}
      error={error}
      onClose={onClose}
      onEdit={onEdit}
      onRequestStatusToggle={onRequestStatusToggle}
      onPasswordResetSuccess={(updated) => {
        setFreshManager(updated);
        onPasswordResetSuccess?.(updated);
      }}
    />
  );
}
