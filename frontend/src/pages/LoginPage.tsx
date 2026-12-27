import { Eye, EyeOff, KeyRound, LogIn, LogOut, ShieldAlert, ShieldCheck } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { Button, ButtonLink } from "../components/common/Button";
import { Card, CardBody } from "../components/common/Card";
import { useAuth } from "../context/AuthContext";
import { requestPasswordReset } from "../services/authApi";
import type { AuthUser, StaffPortalRole } from "../types/api";
import { validateStaffLoginForm, type StaffLoginFieldErrors } from "../utils/authValidation";

interface LoginLocationState {
  from?: string;
}

export function resolvePortalPostLoginPath(
  user: AuthUser | null,
  portalRole: StaffPortalRole,
  from?: string
): string | null {
  if (!user || user.role !== portalRole) {
    return null;
  }
  if (portalRole === "branch_manager" && user.branch_id === null) {
    return null;
  }
  return from && from.startsWith("/manage") ? from : "/manage/operations";
}

interface PortalMetadata {
  eyebrow: string;
  title: string;
  description: string;
  emailPlaceholder: string;
  submitLabel: string;
  roleLabel: string;
}

const PORTAL_METADATA: Record<StaffPortalRole, PortalMetadata> = {
  owner: {
    eyebrow: "Executive Access",
    title: "Owner Portal Sign In",
    description:
      "Sign in with an authorized HotelHGrand Owner account to access operations, room inventory, and pricing across all branches.",
    emailPlaceholder: "owner@hotelhgrand.in",
    submitLabel: "Sign In as Owner",
    roleLabel: "Owner",
  },
  branch_manager: {
    eyebrow: "Receptionist Portal",
    title: "Receptionist Login",
    description:
      "Sign in with your assigned HotelHGrand Receptionist credentials to manage front-desk bookings, check-ins, check-outs, and room availability for your branch.",
    emailPlaceholder: "receptionist@hotelhgrand.in",
    submitLabel: "Sign In as Receptionist",
    roleLabel: "Receptionist",
  },
};

export function LoginPage({ portalRole }: { portalRole: StaffPortalRole }) {
  const { user, login, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const routeState = location.state as LoginLocationState | null;
  const meta = PORTAL_METADATA[portalRole];

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<StaffLoginFieldErrors>({});
  const [forgotMode, setForgotMode] = useState(false);
  const [forgotEmail, setForgotEmail] = useState("");
  const [forgotSubmitting, setForgotSubmitting] = useState(false);
  const [forgotMessage, setForgotMessage] = useState<string | null>(null);
  const [forgotError, setForgotError] = useState<string | null>(null);

  if (user) {
    const redirectTarget = resolvePortalPostLoginPath(user, portalRole, routeState?.from);
    if (redirectTarget) {
      return <Navigate to={redirectTarget} replace />;
    }

    return (
      <section className="section">
        <div className="container auth-page-wrap">
          <Card className="auth-card">
            <CardBody className="detail-card-body">
              <div className="state-panel state-panel-danger" role="alert" style={{ padding: "12px 0", border: "none", background: "transparent" }}>
                <div className="state-panel-icon" aria-hidden="true">
                  <ShieldAlert size={24} />
                </div>
                <h1 style={{ fontSize: "clamp(1.4rem, 2.4vw, 1.85rem)" }}>
                  Portal Access Denied
                </h1>
                <p style={{ maxWidth: "46ch" }}>
                  Access to the {meta.title.replace(" Sign In", "")} is restricted to authorized{" "}
                  {meta.roleLabel} accounts. Your current session ({user.email}) is not permitted
                  to access this portal.
                </p>
                <div className="auth-actions-row">
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={async () => {
                      await logout();
                    }}
                  >
                    <LogOut size={15} aria-hidden="true" />
                    Sign out
                  </Button>
                  <ButtonLink to="/" variant="ghost">
                    Return Home
                  </ButtonLink>
                </div>
              </div>
            </CardBody>
          </Card>
        </div>
      </section>
    );
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const validation = validateStaffLoginForm(email, password);
    if (!validation.ok) {
      setFieldErrors(validation.fieldErrors);
      setError(
        validation.fieldErrors.email ||
          validation.fieldErrors.password ||
          "Please enter a valid email address and password."
      );
      return;
    }

    setSubmitting(true);
    setError(null);
    setFieldErrors({});
    try {
      const signedInUser = await login(validation.email, validation.password, portalRole);
      const nextPath = resolvePortalPostLoginPath(signedInUser, portalRole, routeState?.from);
      if (!nextPath) {
        setError("You do not have permission to sign in through this portal.");
        return;
      }
      navigate(nextPath, { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to sign in. Please try again.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="section">
      <div className="container">
        <div className="login-split-grid">
          <aside className="login-editorial-panel" aria-label="Portal overview">
            <div>
              <span
                className="eyebrow"
                style={{ color: "var(--color-accent-on-dark)", marginBottom: "14px" }}
              >
                {meta.eyebrow}
              </span>
              <h2 style={{ fontSize: "clamp(1.6rem, 2.5vw, 2.1rem)" }}>
                HotelHGrand Hospitality Operations
              </h2>
              <p style={{ marginTop: "12px", fontSize: "0.95rem" }}>{meta.description}</p>
            </div>

            <div className="ops-sidebar-user" style={{ padding: "14px 16px" }}>
              <span className="ops-sidebar-user-name">Role-Scoped Access Control</span>
              <span className="ops-sidebar-user-role">
                {portalRole === "owner"
                  ? "Company-wide analytics, branches, expenses & settings"
                  : "Dedicated branch bookings, arrivals & room readiness"}
              </span>
            </div>
          </aside>

          <Card className="auth-card" style={{ maxWidth: "none" }}>
            <CardBody className="detail-card-body">
              <div className="auth-header">
                <div className="state-panel-icon" aria-hidden="true">
                  {portalRole === "owner" ? <ShieldCheck size={22} /> : <KeyRound size={22} />}
                </div>
                <div>
                  <span className="eyebrow">{meta.eyebrow}</span>
                  <h1 style={{ fontSize: "clamp(1.45rem, 2.4vw, 1.9rem)", marginTop: "6px" }}>
                    {meta.title}
                  </h1>
                </div>
              </div>

              {error ? (
                <div className="avail-banner avail-banner-error" role="alert">
                  {error}
                </div>
              ) : null}

              <form onSubmit={handleSubmit} className="avail-form" noValidate>
                <div className="field-group">
                  <label htmlFor="login-email" className="field-label">
                    Email address
                  </label>
                  <input
                    id="login-email"
                    type="email"
                    autoComplete="email"
                    className={fieldErrors.email ? "input input-invalid" : "input"}
                    placeholder={meta.emailPlaceholder}
                    value={email}
                    onChange={(e) => {
                      setEmail(e.target.value);
                      if (fieldErrors.email) {
                        setFieldErrors((prev) => ({ ...prev, email: undefined }));
                      }
                    }}
                    aria-invalid={Boolean(fieldErrors.email)}
                    aria-describedby={fieldErrors.email ? "login-email-error" : undefined}
                    required
                  />
                  {fieldErrors.email ? (
                    <span id="login-email-error" className="field-error" role="alert">
                      {fieldErrors.email}
                    </span>
                  ) : (
                    <span className="field-hint">
                      Use your assigned staff email address (e.g., branch@hotelhgrand.in).
                    </span>
                  )}
                </div>

                <div className="field-group">
                  <label htmlFor="login-password" className="field-label">
                    Password
                  </label>
                  <div className="search-input-wrap">
                    <input
                      id="login-password"
                      type={showPassword ? "text" : "password"}
                      autoComplete="current-password"
                      className={fieldErrors.password ? "input input-invalid" : "input"}
                      style={{ paddingRight: "44px" }}
                      value={password}
                      onChange={(e) => {
                        setPassword(e.target.value);
                        if (fieldErrors.password) {
                          setFieldErrors((prev) => ({ ...prev, password: undefined }));
                        }
                      }}
                      aria-invalid={Boolean(fieldErrors.password)}
                      aria-describedby={fieldErrors.password ? "login-password-error" : undefined}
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
                  {fieldErrors.password ? (
                    <span id="login-password-error" className="field-error" role="alert">
                      {fieldErrors.password}
                    </span>
                  ) : null}
                </div>

                <Button type="submit" variant="primary" disabled={submitting}>
                  <LogIn size={16} aria-hidden="true" />
                  {submitting ? "Signing in..." : meta.submitLabel}
                </Button>

                <button
                  type="button"
                  onClick={() => {
                    setForgotMode((prev) => !prev);
                    setForgotEmail(email);
                    setForgotMessage(null);
                    setForgotError(null);
                  }}
                  style={{
                    background: "none",
                    border: "none",
                    padding: "4px 0",
                    color: "var(--color-primary, #16284C)",
                    textDecoration: "underline",
                    cursor: "pointer",
                    fontSize: "0.9rem",
                    alignSelf: "flex-start",
                  }}
                >
                  {forgotMode ? "Hide password recovery" : "Forgot password?"}
                </button>
              </form>

              {forgotMode ? (
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    setForgotSubmitting(true);
                    setForgotError(null);
                    setForgotMessage(null);
                    try {
                      const res = await requestPasswordReset(forgotEmail.trim());
                      setForgotMessage(res.message);
                    } catch (err) {
                      setForgotError(
                        err instanceof Error
                          ? err.message
                          : "Unable to send password reset email right now."
                      );
                    } finally {
                      setForgotSubmitting(false);
                    }
                  }}
                  className="ops-dashboard-stack"
                  style={{
                    marginTop: "var(--space-4)",
                    paddingTop: "var(--space-3)",
                    borderTop: "1px solid var(--color-border)",
                  }}
                >
                  <p className="field-hint" style={{ margin: 0 }}>
                    Enter your authorized staff email to receive a password recovery link via
                    Supabase Auth.
                  </p>
                  {forgotMessage ? (
                    <div className="avail-banner avail-banner-success" role="status">
                      <span>{forgotMessage}</span>
                    </div>
                  ) : null}
                  {forgotError ? (
                    <div className="avail-banner avail-banner-error" role="alert">
                      <span>{forgotError}</span>
                    </div>
                  ) : null}
                  <div className="field-group">
                    <label htmlFor="forgot-password-email" className="field-label">
                      Staff Email
                    </label>
                    <input
                      id="forgot-password-email"
                      type="email"
                      className="input"
                      value={forgotEmail}
                      onChange={(e) => setForgotEmail(e.target.value)}
                      placeholder={meta.emailPlaceholder}
                      required
                    />
                  </div>
                  <Button type="submit" variant="secondary" disabled={forgotSubmitting}>
                    <KeyRound size={15} aria-hidden="true" />
                    {forgotSubmitting ? "Sending Reset Link..." : "Send Password Reset Link"}
                  </Button>
                </form>
              ) : null}
            </CardBody>
          </Card>
        </div>
      </div>
    </section>
  );
}

export function OwnerLoginPage() {
  return <LoginPage portalRole="owner" />;
}

export function ManagerLoginPage() {
  return <LoginPage portalRole="branch_manager" />;
}
