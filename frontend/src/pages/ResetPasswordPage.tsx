import { CheckCircle2, Eye, EyeOff, KeyRound, ShieldAlert } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Button, ButtonLink } from "../components/common/Button";
import { Card, CardBody } from "../components/common/Card";
import { completePasswordReset } from "../services/authApi";

function extractRecoveryTokenFromHash(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  const rawHash = window.location.hash.startsWith("#")
    ? window.location.hash.slice(1)
    : window.location.hash;
  if (!rawHash) {
    return null;
  }
  const params = new URLSearchParams(rawHash);
  const type = params.get("type");
  const token = params.get("access_token");
  if (token && (!type || type === "recovery")) {
    return token.trim();
  }
  return null;
}

export function ResetPasswordPage() {
  const [recoveryToken, setRecoveryToken] = useState<string | null>(null);
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  useEffect(() => {
    const token = extractRecoveryTokenFromHash();
    if (token) {
      setRecoveryToken(token);
      // Clear the recovery token from the URL fragment immediately so it doesn't linger in history.
      if (typeof window !== "undefined" && window.history?.replaceState) {
        window.history.replaceState(null, "", window.location.pathname);
      }
    }
  }, []);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!recoveryToken) {
      setError("Recovery link is missing or expired. Please request a new password reset email.");
      return;
    }
    if (newPassword.length < 8) {
      setError("Password must be at least 8 characters long.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setError("Password and confirmation do not match.");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const res = await completePasswordReset(recoveryToken, newPassword, confirmPassword);
      setSuccessMessage(res.message);
      setRecoveryToken(null);
      setNewPassword("");
      setConfirmPassword("");
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to reset password. Please request a new reset link."
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="section">
      <div className="container auth-page-wrap">
        <Card className="auth-card">
          <CardBody className="detail-card-body">
            <div className="modal-header" style={{ padding: 0, border: "none", marginBottom: "8px" }}>
              <div>
                <span className="eyebrow">Supabase Auth · Account Recovery</span>
                <h1 style={{ fontSize: "clamp(1.45rem, 2.4vw, 1.9rem)" }}>Set a New Password</h1>
              </div>
              <KeyRound size={22} aria-hidden="true" />
            </div>

            {successMessage ? (
              <div className="avail-banner avail-banner-success" role="status">
                <div className="avail-banner-title">
                  <CheckCircle2 size={16} aria-hidden="true" />
                  <span>Password updated</span>
                </div>
                <span>{successMessage}</span>
                <div className="auth-actions-row" style={{ marginTop: "var(--space-3)" }}>
                  <ButtonLink to="/owner/login" variant="primary" size="sm">
                    Owner Login
                  </ButtonLink>
                  <ButtonLink to="/manager/login" variant="secondary" size="sm">
                    Receptionist Login
                  </ButtonLink>
                </div>
              </div>
            ) : !recoveryToken ? (
              <div className="avail-banner avail-banner-warning" role="alert">
                <div className="avail-banner-title">
                  <ShieldAlert size={16} aria-hidden="true" />
                  <span>Invalid or expired recovery link</span>
                </div>
                <span>
                  Open the latest password reset link sent to your email, or request a new one from
                  the login page.
                </span>
                <div className="auth-actions-row" style={{ marginTop: "var(--space-3)" }}>
                  <ButtonLink to="/owner/login" variant="primary" size="sm">
                    Back to Owner Login
                  </ButtonLink>
                  <ButtonLink to="/manager/login" variant="secondary" size="sm">
                    Back to Receptionist Login
                  </ButtonLink>
                </div>
              </div>
            ) : (
              <form onSubmit={handleSubmit} className="ops-dashboard-stack" noValidate>
                {error ? (
                  <div className="avail-banner avail-banner-error" role="alert">
                    <span>{error}</span>
                  </div>
                ) : null}

                <div className="field-group">
                  <label htmlFor="reset-new-password" className="field-label">
                    New Password
                  </label>
                  <div className="search-input-wrap">
                    <input
                      id="reset-new-password"
                      type={showPassword ? "text" : "password"}
                      autoComplete="new-password"
                      className="input"
                      style={{ paddingRight: "44px" }}
                      value={newPassword}
                      onChange={(e) => setNewPassword(e.target.value)}
                      required
                    />
                    <button
                      type="button"
                      className="search-clear-btn"
                      onClick={() => setShowPassword((prev) => !prev)}
                      aria-label={showPassword ? "Hide password" : "Show password"}
                    >
                      {showPassword ? (
                        <EyeOff size={16} aria-hidden="true" />
                      ) : (
                        <Eye size={16} aria-hidden="true" />
                      )}
                    </button>
                  </div>
                </div>

                <div className="field-group">
                  <label htmlFor="reset-confirm-password" className="field-label">
                    Confirm New Password
                  </label>
                  <input
                    id="reset-confirm-password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="new-password"
                    className="input"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    required
                  />
                </div>

                <Button type="submit" variant="primary" disabled={submitting}>
                  <KeyRound size={16} aria-hidden="true" />
                  {submitting ? "Updating Password..." : "Update Password"}
                </Button>
              </form>
            )}
          </CardBody>
        </Card>
      </div>
    </section>
  );
}
