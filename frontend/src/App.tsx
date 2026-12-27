import { Suspense, lazy, useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ProtectedRoute } from "./components/auth/ProtectedRoute";
import { LoadingState } from "./components/common/StateFeedback";
import { Layout } from "./components/layout/Layout";
import { AuthProvider } from "./context/AuthContext";
import { MediaProvider } from "./context/MediaContext";
import { ThemeProvider } from "./context/ThemeContext";
import { HomePage } from "./pages/HomePage";
import { OWNER_ROLES, STAFF_ROLES } from "./utils/access";

// Route-level code splitting: keep HomePage eager for fast LCP on "/" while loading
// secondary guest routes and all management portals on demand.
const BranchesPage = lazy(() =>
  import("./pages/BranchesPage").then((m) => ({ default: m.BranchesPage }))
);
const CategoriesPage = lazy(() =>
  import("./pages/CategoriesPage").then((m) => ({ default: m.CategoriesPage }))
);
const CategoryDetailsPage = lazy(() =>
  import("./pages/CategoryDetailsPage").then((m) => ({ default: m.CategoryDetailsPage }))
);
const CategoryGuestBookingPage = lazy(() =>
  import("./pages/CategoryGuestBookingPage").then((m) => ({ default: m.CategoryGuestBookingPage }))
);
const BookingLookupPage = lazy(() =>
  import("./pages/BookingLookupPage").then((m) => ({ default: m.BookingLookupPage }))
);
const GuestPaymentPage = lazy(() =>
  import("./pages/GuestPaymentPage").then((m) => ({ default: m.GuestPaymentPage }))
);
const GuestConfirmationPage = lazy(() =>
  import("./pages/GuestConfirmationPage").then((m) => ({ default: m.GuestConfirmationPage }))
);
const OwnerLoginPage = lazy(() =>
  import("./pages/LoginPage").then((m) => ({ default: m.OwnerLoginPage }))
);
const ManagerLoginPage = lazy(() =>
  import("./pages/LoginPage").then((m) => ({ default: m.ManagerLoginPage }))
);
const AcceptOwnerInvitePage = lazy(() =>
  import("./pages/AcceptOwnerInvitePage").then((m) => ({ default: m.AcceptOwnerInvitePage }))
);
const ResetPasswordPage = lazy(() =>
  import("./pages/ResetPasswordPage").then((m) => ({ default: m.ResetPasswordPage }))
);
const OperationsPage = lazy(() =>
  import("./pages/OperationsPage").then((m) => ({ default: m.OperationsPage }))
);
const RoomManagementPage = lazy(() =>
  import("./pages/RoomManagementPage").then((m) => ({ default: m.RoomManagementPage }))
);
const BranchFinancePage = lazy(() =>
  import("./pages/BranchFinancePage").then((m) => ({ default: m.BranchFinancePage }))
);
const TeamManagementPage = lazy(() =>
  import("./pages/TeamManagementPage").then((m) => ({ default: m.TeamManagementPage }))
);
const MediaManagementPage = lazy(() =>
  import("./pages/MediaManagementPage").then((m) => ({ default: m.MediaManagementPage }))
);
const StaffManagementPage = lazy(() =>
  import("./pages/StaffManagementPage").then((m) => ({ default: m.StaffManagementPage }))
);
const ExpenseManagementPage = lazy(() =>
  import("./pages/ExpenseManagementPage").then((m) => ({ default: m.ExpenseManagementPage }))
);
const BranchManagementPage = lazy(() =>
  import("./pages/BranchManagementPage").then((m) => ({ default: m.BranchManagementPage }))
);
const OwnerSettingsPage = lazy(() =>
  import("./pages/OwnerSettingsPage").then((m) => ({ default: m.OwnerSettingsPage }))
);
const StaffSecuritySettingsPage = lazy(() =>
  import("./pages/OwnerSettingsPage").then((m) => ({ default: m.StaffSecuritySettingsPage }))
);
const NotFoundPage = lazy(() =>
  import("./pages/NotFoundPage").then((m) => ({ default: m.NotFoundPage }))
);

function RouteLoadingFallback() {
  return (
    <div className="container section-block">
      <LoadingState label="Loading page..." />
    </div>
  );
}

function ScrollManager() {
  const { pathname, hash } = useLocation();
  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }
    if (hash) {
      const targetId = hash.slice(1);
      const element = typeof document !== "undefined" ? document.getElementById(targetId) : null;
      if (element && typeof element.scrollIntoView === "function") {
        element.scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }
    }
    if (typeof window.scrollTo === "function") {
      window.scrollTo(0, 0);
    }
  }, [pathname, hash]);
  return null;
}

export function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <MediaProvider>
          <BrowserRouter>
            <ScrollManager />
            <Layout>
              <Suspense fallback={<RouteLoadingFallback />}>
                <Routes>
              <Route path="/" element={<HomePage />} />
              <Route path="/branches" element={<BranchesPage />} />
              <Route path="/categories" element={<CategoriesPage />} />
              <Route path="/categories/:categoryId" element={<CategoryDetailsPage />} />
              <Route path="/categories/:categoryId/book" element={<CategoryGuestBookingPage />} />
              <Route path="/rooms" element={<CategoriesPage />} />
              <Route path="/rooms/:roomId" element={<Navigate to="/categories" replace />} />
              <Route path="/rooms/:roomId/book" element={<Navigate to="/categories" replace />} />
              <Route path="/bookings/lookup" element={<BookingLookupPage />} />
              <Route path="/bookings/:bookingReference/payment" element={<GuestPaymentPage />} />
              <Route
                path="/bookings/:bookingReference/confirmation"
                element={<GuestConfirmationPage />}
              />
              <Route path="/owner/login" element={<OwnerLoginPage />} />
              <Route path="/accept-owner-invite" element={<AcceptOwnerInvitePage />} />
              <Route path="/reset-password" element={<ResetPasswordPage />} />
              <Route path="/manager/login" element={<ManagerLoginPage />} />
              <Route path="/receptionist/login" element={<ManagerLoginPage />} />
              <Route
                path="/manage/operations"
                element={
                  <ProtectedRoute allowedRoles={STAFF_ROLES}>
                    <OperationsPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/manage/rooms"
                element={
                  <ProtectedRoute allowedRoles={STAFF_ROLES}>
                    <RoomManagementPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/manage/finance"
                element={
                  <ProtectedRoute allowedRoles={OWNER_ROLES}>
                    <BranchFinancePage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/manage/team"
                element={
                  <ProtectedRoute allowedRoles={OWNER_ROLES}>
                    <TeamManagementPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/manage/media"
                element={
                  <ProtectedRoute allowedRoles={OWNER_ROLES}>
                    <MediaManagementPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/manage/staff"
                element={
                  <ProtectedRoute allowedRoles={OWNER_ROLES}>
                    <StaffManagementPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/manage/expenses"
                element={
                  <ProtectedRoute allowedRoles={OWNER_ROLES}>
                    <ExpenseManagementPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/manage/branches"
                element={
                  <ProtectedRoute allowedRoles={OWNER_ROLES}>
                    <BranchManagementPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/manage/settings"
                element={
                  <ProtectedRoute allowedRoles={OWNER_ROLES}>
                    <OwnerSettingsPage />
                  </ProtectedRoute>
                }
              />
              <Route
                path="/manage/security"
                element={
                  <ProtectedRoute allowedRoles={STAFF_ROLES}>
                    <StaffSecuritySettingsPage />
                  </ProtectedRoute>
                }
              />
              <Route path="*" element={<NotFoundPage />} />
                </Routes>
              </Suspense>
            </Layout>
          </BrowserRouter>
        </MediaProvider>
      </AuthProvider>
    </ThemeProvider>
  );
}

export default App;
