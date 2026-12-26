import {
  Check,
  Copy,
  History,
  KeyRound,
  MailPlus,
  Power,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  X,
} from "lucide-react";
import { useState, type FormEvent } from "react";
import { useAsyncData } from "../../hooks/useAsyncData.ts";
import {
  activateOwnerAccount,
  deactivateOwnerAccount,
  fetchAdminAuditLogs,
  fetchOwnersAndInvitations,
  inviteOwnerAccount,
  revokeOwnerInvitation,
  revokeOwnerSessions,
} from "../../services/staffApi.ts";
import type { OwnerAccountSummary } from "../../types/api";
import { formatBookingDateTime } from "../../utils/operations.ts";
import { Button } from "../common/Button.tsx";
import { EmptyState, ErrorState, LoadingState } from "../common/StateFeedback.tsx";

export function OwnerMultiOwnerSection() {
  const ownersState = useAsyncData((signal) => fetchOwnersAndInvitations(signal), []);
  const auditState = useAsyncData((signal) => fetchAdminAuditLogs({ limit: 15 }, signal), []);

  const [banner, setBanner] = useState<{ type: "success" | "warning" | "error"; text: string } | null>(null);
  const [busyOwnerId, setBusyOwnerId] = useState<number | null>(null);

  // Invite Owner Modal
  const [inviteOpen, setInviteOpen] = useState(false);
  const [invName, setInvName] = useState("");
  const [invEmail, setInvEmail] = useState("");
  const [invBusy, setInvBusy] = useState(false);
  const [manualInviteUrl, setManualInviteUrl] = useState<string | null>(null);
  const [copiedUrl, setCopiedUrl] = useState(false);

  // Deactivate Owner Confirmation
  const [deactTarget, setDeactTarget] = useState<OwnerAccountSummary | null>(null);
  const [deactReason, setDeactReason] = useState("");

  const reloadAll = () => {
    ownersState.reload();
    auditState.reload();
  };

  const handleInviteSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setBanner(null);
    setManualInviteUrl(null);
    setCopiedUrl(false);
    setInvBusy(true);
    try {
      const res = await inviteOwnerAccount({
        full_name: invName.trim(),
        email: invEmail.trim(),
      });
      setInvName("");
      setInvEmail("");
      setInviteOpen(false);
      if (!res.email_sent && res.manual_invite_url) {
        setManualInviteUrl(res.manual_invite_url);
        setBanner({
          type: "warning",
          text: res.delivery_note || res.message,
        });
      } else {
        setBanner({ type: "success", text: res.message });
      }
      reloadAll();
    } catch (err) {
      setBanner({
        type: "error",
        text: err instanceof Error ? err.message : "Could not create Owner invitation.",
      });
    } finally {
      setInvBusy(false);
    }
  };

  const handleCopyInviteUrl = async () => {
    if (!manualInviteUrl || typeof navigator === "undefined" || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(manualInviteUrl);
      setCopiedUrl(true);
    } catch {
      setCopiedUrl(false);
    }
  };

  const handleConfirmDeactivateOwner = async () => {
    if (!deactTarget) return;
    setBusyOwnerId(deactTarget.id);
    setBanner(null);
    try {
      const res = await deactivateOwnerAccount(deactTarget.id, deactReason.trim() || undefined);
      setDeactTarget(null);
      setDeactReason("");
      setBanner({ type: "success", text: res.message });
      reloadAll();
    } catch (err) {
      setBanner({
        type: "error",
        text: err instanceof Error ? err.message : "Could not deactivate Owner account.",
      });
    } finally {
      setBusyOwnerId(null);
    }
  };

  const handleReactivateOwner = async (ownerId: number) => {
    setBusyOwnerId(ownerId);
    setBanner(null);
    try {
      const res = await activateOwnerAccount(ownerId);
      setBanner({ type: "success", text: res.message });
      reloadAll();
    } catch (err) {
      setBanner({
        type: "error",
        text: err instanceof Error ? err.message : "Could not reactivate Owner account.",
      });
    } finally {
      setBusyOwnerId(null);
    }
  };

  const handleRevokeOwnerSessions = async (ownerId: number) => {
    setBusyOwnerId(ownerId);
    setBanner(null);
    try {
      const res = await revokeOwnerSessions(ownerId);
      setBanner({ type: "success", text: res.message });
      reloadAll();
    } catch (err) {
      setBanner({
        type: "error",
        text: err instanceof Error ? err.message : "Could not revoke Owner sessions.",
      });
    } finally {
      setBusyOwnerId(null);
    }
  };

  const handleRevokeInvitation = async (invitationId: number) => {
    setBanner(null);
    try {
      const res = await revokeOwnerInvitation(invitationId);
      setBanner({ type: "success", text: res.message });
      reloadAll();
    } catch (err) {
      setBanner({
        type: "error",
        text: err instanceof Error ? err.message : "Could not revoke invitation.",
      });
    }
  };

  return (
    <div style={{ display: "grid", gap: "var(--space-5)", marginTop: "var(--space-6)" }}>
      {/* Section: Owner Accounts & Multi-Owner Invitations */}
      <div className="ops-section-card">
        <div className="ops-section-header">
          <div className="ops-section-title-group">
            <span className="eyebrow">Executive Access Control</span>
            <h2 style={{ fontSize: "1.3rem" }}>Owner Accounts &amp; Invitations</h2>
            <p className="ops-status-note">
              Invite trusted co-owners via token-gated onboarding (48h expiry). The last active Owner account is protected from deactivation to prevent administrative lockout.
            </p>
          </div>
          <div className="ops-inline-badges">
            <Button type="button" variant="secondary" size="sm" onClick={reloadAll}>
              <RefreshCw size={14} aria-hidden="true" />
              Refresh
            </Button>
            <Button type="button" variant="primary" size="sm" onClick={() => setInviteOpen(true)}>
              <MailPlus size={15} aria-hidden="true" />
              Invite Co-Owner
            </Button>
          </div>
        </div>

        {banner ? (
          <div
            className={`avail-banner ${
              banner.type === "success"
                ? "avail-banner-success"
                : banner.type === "warning"
                  ? "avail-banner-warning"
                  : "avail-banner-error"
            }`}
            style={{ marginBottom: "14px" }}
            role={banner.type === "error" ? "alert" : "status"}
          >
            <span>{banner.text}</span>
          </div>
        ) : null}

        {manualInviteUrl ? (
          <div className="avail-banner avail-banner-warning" style={{ marginBottom: "14px", display: "grid", gap: "8px" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px" }}>
              <strong>One-Time Secure Invitation Link (SMTP not configured):</strong>
              <Button type="button" variant="secondary" size="sm" onClick={() => void handleCopyInviteUrl()}>
                {copiedUrl ? <Check size={13} /> : <Copy size={13} />}
                {copiedUrl ? "Copied" : "Copy Link"}
              </Button>
            </div>
            <code style={{ wordBreak: "break-all", fontSize: "0.82rem" }}>{manualInviteUrl}</code>
          </div>
        ) : null}

        {ownersState.loading && !ownersState.data ? (
          <LoadingState label="Loading Owner accounts..." />
        ) : ownersState.error ? (
          <ErrorState title="Unable to load Owner directory" message={ownersState.error} onRetry={reloadAll} />
        ) : ownersState.data ? (
          <div style={{ display: "grid", gap: "18px" }}>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Owner Name</th>
                    <th>Email</th>
                    <th>Status</th>
                    <th>Last Sign-In</th>
                    <th>Security Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {ownersState.data.owners.map((owner) => {
                    const busy = busyOwnerId === owner.id;
                    const canDeactivate =
                      !owner.is_self &&
                      owner.is_active &&
                      ownersState.data!.summary.active_owners > 1;
                    return (
                      <tr key={owner.id}>
                        <td>
                          <strong>{owner.full_name}</strong>{" "}
                          {owner.is_self ? <span className="badge badge-gold">You</span> : null}
                        </td>
                        <td className="ops-cell-mono">{owner.email}</td>
                        <td>
                          <span className={`badge ${owner.is_active ? "badge-success" : "badge-danger"}`}>
                            {owner.is_active ? "Active Owner" : "Deactivated"}
                          </span>
                        </td>
                        <td>{owner.last_login_at ? formatBookingDateTime(owner.last_login_at) : "Never"}</td>
                        <td>
                          <div className="ops-inline-badges" style={{ gap: "6px" }}>
                            {!owner.is_self ? (
                              <Button
                                type="button"
                                variant="secondary"
                                size="sm"
                                disabled={busy}
                                onClick={() => void handleRevokeOwnerSessions(owner.id)}
                              >
                                <KeyRound size={12} aria-hidden="true" />
                                Revoke Sessions
                              </Button>
                            ) : null}
                            {owner.is_active ? (
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                className="ops-btn-danger-outline"
                                disabled={busy || !canDeactivate}
                                title={
                                  owner.is_self
                                    ? "Cannot deactivate your own active session"
                                    : ownersState.data!.summary.active_owners <= 1
                                      ? "At least one active Owner must remain"
                                      : undefined
                                }
                                onClick={() => setDeactTarget(owner)}
                              >
                                <Power size={12} aria-hidden="true" />
                                Deactivate
                              </Button>
                            ) : (
                              <Button
                                type="button"
                                variant="primary"
                                size="sm"
                                disabled={busy}
                                onClick={() => void handleReactivateOwner(owner.id)}
                              >
                                Reactivate
                              </Button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {ownersState.data.invitations.length > 0 ? (
              <div>
                <h3 style={{ fontSize: "1rem", marginBottom: "8px" }}>Owner Invitations ({ownersState.data.invitations.length})</h3>
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Invitee</th>
                        <th>Email</th>
                        <th>Status</th>
                        <th>Expires</th>
                        <th>Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {ownersState.data.invitations.map((inv) => (
                        <tr key={inv.id}>
                          <td><strong>{inv.full_name}</strong></td>
                          <td className="ops-cell-mono">{inv.email}</td>
                          <td>
                            <span
                              className={`badge ${
                                inv.status === "accepted"
                                  ? "badge-success"
                                  : inv.status === "pending"
                                    ? "badge-gold"
                                    : "badge-neutral"
                              }`}
                            >
                              {inv.status}
                            </span>
                          </td>
                          <td>{formatBookingDateTime(inv.expires_at)}</td>
                          <td>
                            {inv.status === "pending" ? (
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                className="ops-btn-danger-outline"
                                onClick={() => void handleRevokeInvitation(inv.id)}
                              >
                                Revoke Invite
                              </Button>
                            ) : (
                              <span className="ops-cell-secondary">—</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : null}
          </div>
        ) : null}
      </div>

      {/* Section: Administrative Audit Trail */}
      <div className="ops-section-card">
        <div className="ops-section-header">
          <div className="ops-section-title-group">
            <span className="eyebrow">Governance &amp; Traceability</span>
            <h2 style={{ fontSize: "1.25rem" }}>Recent Administrative Audit History</h2>
          </div>
          <History size={18} aria-hidden="true" />
        </div>

        {auditState.loading && !auditState.data ? (
          <LoadingState label="Loading audit history..." />
        ) : auditState.error ? (
          <ErrorState title="Unable to load audit logs" message={auditState.error} onRetry={auditState.reload} />
        ) : (auditState.data?.audit_logs?.length ?? 0) === 0 ? (
          <EmptyState
            icon={<ShieldCheck size={20} />}
            title="No audit events recorded yet"
            message="Sensitive Owner, Manager, Staff, Payroll, Media, and No-Show actions will be logged here."
          />
        ) : (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Time (IST)</th>
                  <th>Action</th>
                  <th>Summary</th>
                  <th>Actor</th>
                  <th>Reason</th>
                </tr>
              </thead>
              <tbody>
                {auditState.data!.audit_logs.map((entry) => (
                  <tr key={entry.id}>
                    <td>{formatBookingDateTime(entry.created_at_ist ?? entry.created_at)}</td>
                    <td><span className="badge badge-navy">{entry.action}</span></td>
                    <td>{entry.summary}</td>
                    <td>{entry.actor_user?.full_name ?? entry.actor_email ?? "System"}</td>
                    <td>{entry.reason || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Invite Co-Owner Modal */}
      {inviteOpen ? (
        <div className="modal-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget && !invBusy) setInviteOpen(false); }}>
          <div className="modal-dialog modal-dialog-md" role="dialog" aria-modal="true" aria-labelledby="invite-owner-title">
            <div className="modal-header">
              <div>
                <span className="eyebrow">Executive Onboarding</span>
                <h2 id="invite-owner-title" style={{ fontSize: "1.3rem" }}>Invite New Owner</h2>
              </div>
              <button type="button" className="icon-btn" onClick={() => setInviteOpen(false)} disabled={invBusy} aria-label="Close"><X size={18} /></button>
            </div>
            <form onSubmit={(e) => void handleInviteSubmit(e)} className="modal-body">
              <div className="avail-banner avail-banner-warning" role="note">
                <span>
                  Invited Owners receive full multi-branch and financial privileges only after accepting their time-limited (48h) invitation token and setting their own password.
                </span>
              </div>
              <div className="field-group">
                <label htmlFor="inv-owner-name" className="field-label">Full Name</label>
                <input id="inv-owner-name" className="input" value={invName} onChange={(e) => setInvName(e.target.value)} required />
              </div>
              <div className="field-group">
                <label htmlFor="inv-owner-email" className="field-label">Owner Email Address</label>
                <input id="inv-owner-email" type="email" className="input" value={invEmail} onChange={(e) => setInvEmail(e.target.value)} required />
              </div>
              <div className="modal-footer">
                <Button type="button" variant="ghost" onClick={() => setInviteOpen(false)} disabled={invBusy}>Cancel</Button>
                <Button type="submit" variant="primary" disabled={invBusy}>
                  {invBusy ? "Sending Invite..." : "Create Owner Invitation"}
                </Button>
              </div>
            </form>
          </div>
        </div>
      ) : null}

      {/* Deactivate Owner Confirmation */}
      {deactTarget ? (
        <div className="modal-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget && !busyOwnerId) setDeactTarget(null); }}>
          <div className="modal-dialog modal-dialog-md" role="alertdialog" aria-modal="true" aria-labelledby="deact-owner-title">
            <div className="modal-header">
              <div>
                <span className="eyebrow">Confirm Owner Deactivation</span>
                <h2 id="deact-owner-title" style={{ fontSize: "1.3rem" }}>Deactivate {deactTarget.full_name}?</h2>
              </div>
              <button type="button" className="icon-btn" onClick={() => setDeactTarget(null)} disabled={Boolean(busyOwnerId)} aria-label="Close"><X size={18} /></button>
            </div>
            <div className="modal-body">
              <div className="avail-banner avail-banner-error">
                <ShieldAlert size={16} aria-hidden="true" />
                <span>
                  Deactivating {deactTarget.email} immediately revokes all active JWT sessions. Historical audit logs remain intact.
                </span>
              </div>
              <div className="field-group">
                <label htmlFor="deact-owner-reason" className="field-label">Reason (Recorded in Audit Log)</label>
                <textarea id="deact-owner-reason" className="textarea" rows={2} value={deactReason} onChange={(e) => setDeactReason(e.target.value)} placeholder="Optional governance reason..." />
              </div>
              <div className="modal-footer">
                <Button type="button" variant="ghost" onClick={() => setDeactTarget(null)} disabled={Boolean(busyOwnerId)}>Cancel</Button>
                <Button type="button" variant="secondary" className="ops-btn-danger" onClick={() => void handleConfirmDeactivateOwner()} disabled={Boolean(busyOwnerId)}>
                  {busyOwnerId === deactTarget.id ? "Deactivating..." : "Confirm Deactivate Owner"}
                </Button>
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
