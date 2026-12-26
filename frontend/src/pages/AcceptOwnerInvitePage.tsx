import { CheckCircle2, KeyRound, ShieldCheck } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Button, ButtonLink } from "../components/common/Button.tsx";
import { ErrorState, LoadingState } from "../components/common/StateFeedback.tsx";
import { acceptOwnerInvitation, validateOwnerInvitationToken } from "../services/staffApi.ts";

export function AcceptOwnerInvitePage() {
  const [searchParams] = useSearchParams();
  const token = (searchParams.get("token") || "").trim();

  const [checking, setChecking] = useState(true);
  const [inviteError, setInviteError] = useState<string | null>(null);
  const [inviteInfo, setInviteInfo] = useState<{
    email: string;
    full_name: string;
    expires_at: string | null;
  } | null>(null);

  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [completed, setCompleted] = useState(false);

  useEffect(() => {
    if (!token) {
      setChecking(false);
      setInviteError("No invitation token was supplied in this URL.");
      return;
    }
    let cancelled = false;
    setChecking(true);
    setInviteError(null);
    validateOwnerInvitationToken(token)
      .then((res) => {
        if (!cancelled) {
          setInviteInfo(res.invitation);
          setFullName(res.invitation.full_name);
          setChecking(false);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setInviteError(
            err instanceof Error ? err.message : "This Owner invitation link is invalid or expired."
          );
          setChecking(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setSubmitError(null);
    if (!fullName.trim()) {
      setSubmitError("Full name is required.");
      return;
    }
    if (password.length < 8) {
      setSubmitError("Password must be at least 8 characters with upper, lower, and a digit or symbol.");
      return;
    }
    if (password !== confirmPassword) {
      setSubmitError("Password and confirmation do not match.");
      return;
    }
    setSubmitting(true);
    try {
      await acceptOwnerInvitation({
        token,
        full_name: fullName.trim(),
        password,
        confirm_password: confirmPassword,
      });
      setCompleted(true);
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : "Unable to complete Owner onboarding.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="section">
      <div className="container" style={{ maxWidth: "560px" }}>
        <div className="card">
          <div className="card-body">
            <span className="eyebrow">Executive Onboarding</span>
            <h1 style={{ fontSize: "1.6rem", marginTop: "6px", marginBottom: "8px" }}>
              Accept Owner Invitation
            </h1>
            <p className="ops-status-note" style={{ marginBottom: "18px" }}>
              Owner accounts cannot be self-registered publicly. Verify your invited email below and
              set your private sign-in password.
            </p>

            {checking ? (
              <LoadingState label="Validating Owner invitation token..." />
            ) : inviteError ? (
              <ErrorState
                title="Invitation Unavailable"
                message={inviteError}
              />
            ) : completed ? (
              <div style={{ display: "grid", gap: "16px" }}>
                <div className="avail-banner avail-banner-success" role="status">
                  <div className="avail-banner-title">
                    <CheckCircle2 size={16} aria-hidden="true" />
                    <span>Owner Account Activated</span>
                  </div>
                  <span>
                    Your Owner account ({inviteInfo?.email}) is active. Sign in through the Owner Portal using the password you just set.
                  </span>
                </div>
                <ButtonLink to="/owner/login" variant="primary">
                  <ShieldCheck size={16} aria-hidden="true" />
                  Continue to Owner Sign In
                </ButtonLink>
              </div>
            ) : inviteInfo ? (
              <form onSubmit={(e) => void handleSubmit(e)} style={{ display: "grid", gap: "14px" }}>
                {submitError ? (
                  <div className="avail-banner avail-banner-error" role="alert">
                    <span>{submitError}</span>
                  </div>
                ) : null}

                <div className="booking-review-item">
                  <span className="field-label">Invited Owner Email</span>
                  <strong className="ops-cell-mono">{inviteInfo.email}</strong>
                </div>

                <div className="field-group">
                  <label htmlFor="invite-full-name" className="field-label">Full Name</label>
                  <input
                    id="invite-full-name"
                    className="input"
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    required
                  />
                </div>

                <div className="field-group">
                  <label htmlFor="invite-password" className="field-label">Set Password</label>
                  <input
                    id="invite-password"
                    type="password"
                    className="input"
                    autoComplete="new-password"
                    placeholder="At least 8 chars with letters & digits"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                  />
                </div>

                <div className="field-group">
                  <label htmlFor="invite-confirm-password" className="field-label">Confirm Password</label>
                  <input
                    id="invite-confirm-password"
                    type="password"
                    className="input"
                    autoComplete="new-password"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    required
                  />
                </div>

                <Button type="submit" variant="primary" disabled={submitting}>
                  <KeyRound size={16} aria-hidden="true" />
                  {submitting ? "Activating Owner Account..." : "Activate Owner Account"}
                </Button>
                <div style={{ textAlign: "center", fontSize: "0.875rem" }}>
                  Already activated? <Link to="/owner/login">Sign in as Owner</Link>
                </div>
              </form>
            ) : null}
          </div>
        </div>
      </div>
    </section>
  );
}
