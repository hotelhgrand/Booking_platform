import {
  ArrowLeftRight,
  BedDouble,
  Building2,
  CalendarPlus,
  CalendarRange,
  ClipboardList,
  CreditCard,
  ExternalLink,
  Footprints,
  Image as ImageIcon,
  Layers,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Phone,
  ReceiptIndianRupee,
  Search,
  Settings,
  ShieldCheck,
  Sun,
  Users,
  Wallet,
  X,
} from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../../context/AuthContext";
import { useHotelMedia } from "../../context/MediaContext";
import { useTheme } from "../../context/ThemeContext";
import { FloatingWhatsAppButton } from "../common/FloatingWhatsAppButton";
import { Footer } from "./Footer";
import { Navbar } from "./Navbar";

const SIDEBAR_COLLAPSE_KEY = "hotelhgrand_sidebar_collapsed";

export interface SidebarNavGroup {
  label: string;
  items: Array<{ to: string; label: string; end?: boolean }>;
}

export function getSidebarGroupsForRole(isOwner: boolean): SidebarNavGroup[] {
  if (!isOwner) {
    return [
      {
        label: "Receptionist Desk",
        items: [
          { to: "/manage/operations", label: "Dashboard", end: true },
          { to: "/manage/operations?section=bookings", label: "Bookings" },
          { to: "/manage/operations?section=new-booking", label: "New Booking" },
          { to: "/manage/operations?section=walk-in", label: "Walk-in Bookings" },
          { to: "/manage/operations?section=offline", label: "Offline Bookings" },
          { to: "/manage/operations?section=checkin-checkout", label: "Check-in / Check-out" },
          { to: "/manage/operations?section=availability", label: "Room Availability" },
          { to: "/manage/operations?section=payments", label: "Payments" },
          { to: "/manage/operations?section=customers", label: "Customer Search" },
        ],
      },
      {
        label: "Account",
        items: [{ to: "/manage/security", label: "Settings & Security" }],
      },
    ];
  }
  return [
    {
      label: "Front Desk",
      items: [
        { to: "/manage/operations", label: "Dashboard", end: true },
        { to: "/manage/operations?section=bookings", label: "Bookings" },
        { to: "/manage/operations?section=new-booking", label: "New Booking" },
        { to: "/manage/operations?section=walk-in", label: "Walk-in Bookings" },
        { to: "/manage/operations?section=offline", label: "Offline Bookings" },
        { to: "/manage/operations?section=checkin-checkout", label: "Check-in / Check-out" },
        { to: "/manage/operations?section=payments", label: "Payments" },
        { to: "/manage/operations?section=customers", label: "Customer Search" },
        { to: "/manage/operations?section=queues", label: "Queues & Walk-ins" },
        { to: "/manage/rooms", label: "Rooms" },
      ],
    },
    {
      label: "Business Management",
      items: [
        { to: "/manage/branches", label: "Branches" },
        { to: "/manage/team", label: "Staff & Payroll" },
        { to: "/manage/expenses", label: "Expenses & Finance" },
        { to: "/manage/finance", label: "Revenue & P&L" },
      ],
    },
    {
      label: "Website Management",
      items: [
        { to: "/manage/media", label: "Branch Photos", end: true },
        { to: "/manage/media?section=content", label: "Website Content" },
      ],
    },
    {
      label: "Administration",
      items: [
        { to: "/manage/staff", label: "Owner & User Management" },
        { to: "/manage/settings", label: "Account Settings" },
      ],
    },
  ];
}

function SidebarIcon({ path }: { path: string }) {
  if (path === "/manage/operations") {
    return <LayoutDashboard size={17} aria-hidden="true" />;
  }
  if (path.startsWith("/manage/operations?section=bookings")) {
    return <CalendarRange size={17} aria-hidden="true" />;
  }
  if (path.startsWith("/manage/operations?section=new-booking")) {
    return <CalendarPlus size={17} aria-hidden="true" />;
  }
  if (path.startsWith("/manage/operations?section=walk-in")) {
    return <Footprints size={17} aria-hidden="true" />;
  }
  if (path.startsWith("/manage/operations?section=offline")) {
    return <Phone size={17} aria-hidden="true" />;
  }
  if (path.startsWith("/manage/operations?section=checkin-checkout")) {
    return <ArrowLeftRight size={17} aria-hidden="true" />;
  }
  if (path.startsWith("/manage/operations?section=availability")) {
    return <BedDouble size={17} aria-hidden="true" />;
  }
  if (path.startsWith("/manage/operations?section=payments")) {
    return <CreditCard size={17} aria-hidden="true" />;
  }
  if (path.startsWith("/manage/operations?section=customers")) {
    return <Search size={17} aria-hidden="true" />;
  }
  if (path.startsWith("/manage/operations?section=queues")) {
    return <Layers size={17} aria-hidden="true" />;
  }
  switch (path) {
    case "/manage/rooms":
      return <BedDouble size={17} aria-hidden="true" />;
    case "/manage/finance":
      return <Wallet size={17} aria-hidden="true" />;
    case "/manage/team":
      return <Users size={17} aria-hidden="true" />;
    case "/manage/media":
    case "/manage/media?section=content":
      return <ImageIcon size={17} aria-hidden="true" />;
    case "/manage/branches":
      return <Building2 size={17} aria-hidden="true" />;
    case "/manage/staff":
      return <ShieldCheck size={17} aria-hidden="true" />;
    case "/manage/expenses":
      return <ReceiptIndianRupee size={17} aria-hidden="true" />;
    case "/manage/settings":
    case "/manage/security":
      return <Settings size={17} aria-hidden="true" />;
    default:
      return <ClipboardList size={17} aria-hidden="true" />;
  }
}

export function Layout({ children }: { children: ReactNode }) {
  const location = useLocation();
  const navigate = useNavigate();
  const { user, isStaff, logout } = useAuth();
  const { logoUrl } = useHotelMedia();
  const { theme, toggleTheme } = useTheme();
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() => {
    if (typeof window === "undefined") {
      return false;
    }
    try {
      return window.localStorage.getItem(SIDEBAR_COLLAPSE_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState<boolean>(false);

  const isPrivateWorkspace =
    isStaff && user !== null && location.pathname.startsWith("/manage");
  const isStaffOrAdminRoute =
    location.pathname.startsWith("/manage") ||
    location.pathname.startsWith("/owner") ||
    location.pathname.startsWith("/manager") ||
    location.pathname.startsWith("/receptionist") ||
    location.pathname.startsWith("/accept-owner-invite") ||
    location.pathname.startsWith("/reset-password");
  const surfaceScope = isPrivateWorkspace || isStaffOrAdminRoute ? "staff" : "public";

  useEffect(() => {
    if (typeof document === "undefined") {
      return;
    }
    // Unified HotelHGrand palette (Natural Indigo, Orange Peach & Odious Orange) applies
    // across all routes; data-surface-scope separates public layout from staff portals.
    document.documentElement.setAttribute("data-theme", isPrivateWorkspace ? theme : "light");
    document.documentElement.setAttribute("data-surface-scope", surfaceScope);
  }, [isPrivateWorkspace, surfaceScope, theme]);

  useEffect(() => {
    setMobileDrawerOpen(false);
  }, [location.pathname, location.search]);

  useEffect(() => {
    if (!mobileDrawerOpen || typeof document === "undefined") {
      return;
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMobileDrawerOpen(false);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [mobileDrawerOpen]);

  const handleToggleSidebar = () => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(SIDEBAR_COLLAPSE_KEY, next ? "1" : "0");
      } catch {
        // Ignore storage errors
      }
      return next;
    });
  };

  if (!isPrivateWorkspace) {
    return (
      <div
        className={isStaffOrAdminRoute ? "app-shell" : "app-shell app-shell-public"}
        data-surface-scope={surfaceScope}
      >
        <Navbar />
        <main className="app-main">{children}</main>
        <Footer />
        {!isStaffOrAdminRoute ? <FloatingWhatsAppButton /> : null}
      </div>
    );
  }

  const isOwner = user.role === "owner";

  const sidebarGroups = getSidebarGroupsForRole(isOwner);

  const isSidebarItemActive = (to: string, routerActive: boolean, end?: boolean) => {
    const [basePath, searchPart] = to.split("?");
    if (searchPart) {
      return location.pathname === basePath && location.search === `?${searchPart}`;
    }
    if (end) {
      return location.pathname === basePath && !location.search;
    }
    return routerActive;
  };

  const handleSignOut = async () => {
    await logout();
    navigate("/", { replace: true });
  };

  const activeLabel =
    sidebarGroups
      .flatMap((group) => group.items)
      .find((item) => isSidebarItemActive(item.to, location.pathname === item.to, item.end))
      ?.label ?? (isOwner ? "Owner Portal" : "Receptionist Portal");

  return (
    <div
      className={`ops-shell${sidebarCollapsed ? " ops-shell-collapsed" : ""}`}
      data-surface-scope="staff"
    >
      {mobileDrawerOpen ? (
        <div
          className="ops-sidebar-backdrop"
          aria-hidden="true"
          onClick={() => setMobileDrawerOpen(false)}
        />
      ) : null}

      <aside
        id="ops-workspace-sidebar"
        className={`ops-sidebar${sidebarCollapsed ? " ops-sidebar-collapsed" : ""}${
          mobileDrawerOpen ? " ops-sidebar-drawer-open" : ""
        }`}
        aria-label="Dashboard navigation"
      >
        <div className="ops-sidebar-top-row">
          <Link
            to="/manage/operations"
            className="ops-sidebar-brand"
            onClick={() => setMobileDrawerOpen(false)}
          >
            <span className="brand-crest">
              <img
                src={logoUrl}
                alt="HotelHGrand logo"
                className="brand-crest-img"
              />
            </span>
            {!sidebarCollapsed || mobileDrawerOpen ? (
              <span>
                Hotel<span className="brand-wordmark-accent">HGrand</span>
              </span>
            ) : null}
          </Link>
          <button
            type="button"
            className="ops-sidebar-collapse-btn"
            onClick={handleToggleSidebar}
            aria-label={sidebarCollapsed ? "Expand sidebar navigation" : "Collapse sidebar navigation"}
            title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {sidebarCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
          </button>
          <button
            type="button"
            className="ops-sidebar-collapse-btn ops-sidebar-mobile-close"
            onClick={() => setMobileDrawerOpen(false)}
            aria-label="Close navigation drawer"
          >
            <X size={16} />
          </button>
        </div>

        <nav className="ops-sidebar-nav" aria-label="Workspace sections">
          {sidebarGroups.map((group) => (
            <div className="ops-sidebar-group" key={group.label}>
              {!sidebarCollapsed || mobileDrawerOpen ? (
                <div className="ops-sidebar-group-label">{group.label}</div>
              ) : null}
              {group.items.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  title={item.label}
                  onClick={() => setMobileDrawerOpen(false)}
                  className={({ isActive }) =>
                    isSidebarItemActive(item.to, isActive, item.end)
                      ? "ops-sidebar-link ops-sidebar-link-active"
                      : "ops-sidebar-link"
                  }
                >
                  <SidebarIcon path={item.to} />
                  {!sidebarCollapsed || mobileDrawerOpen ? <span>{item.label}</span> : null}
                </NavLink>
              ))}
            </div>
          ))}

          <div className="ops-sidebar-group">
            {!sidebarCollapsed || mobileDrawerOpen ? (
              <div className="ops-sidebar-group-label">Public Website</div>
            ) : null}
            <Link
              to="/"
              className="ops-sidebar-link"
              title="View Public Website"
              onClick={() => setMobileDrawerOpen(false)}
            >
              <ExternalLink size={16} aria-hidden="true" />
              {!sidebarCollapsed || mobileDrawerOpen ? <span>View Public Site</span> : null}
            </Link>
          </div>
        </nav>

        <div className="ops-sidebar-footer">
          {!sidebarCollapsed || mobileDrawerOpen ? (
            <div className="ops-sidebar-user">
              <span className="ops-sidebar-user-name">{user.full_name}</span>
              <span className="ops-sidebar-user-role">
                {isOwner
                  ? "Owner · All Branches"
                  : `Receptionist${user.branch?.code ? ` · ${user.branch.code}` : ""}`}
              </span>
            </div>
          ) : null}

          <div className="ops-sidebar-actions">
            <button
              type="button"
              className="btn btn-hero-ghost btn-sm"
              style={{ flex: 1 }}
              onClick={toggleTheme}
              aria-label={theme === "light" ? "Switch to dark theme" : "Switch to light theme"}
              title={theme === "light" ? "Switch to dark theme" : "Switch to light theme"}
            >
              {theme === "light" ? <Moon size={15} aria-hidden="true" /> : <Sun size={15} aria-hidden="true" />}
              {!sidebarCollapsed || mobileDrawerOpen ? (
                <span>{theme === "light" ? "Dark" : "Light"}</span>
              ) : null}
            </button>
            <button
              type="button"
              className="btn btn-hero-ghost btn-sm"
              style={{ flex: 1 }}
              onClick={handleSignOut}
              aria-label="Sign out"
              title="Sign out"
            >
              <LogOut size={15} aria-hidden="true" />
              {!sidebarCollapsed || mobileDrawerOpen ? <span>Sign out</span> : null}
            </button>
          </div>
        </div>
      </aside>

      <div className="ops-shell-content">
        <header className="ops-mobile-topbar">
          <div className="ops-mobile-topbar-left">
            <button
              type="button"
              className="icon-btn"
              onClick={() => setMobileDrawerOpen(true)}
              aria-label="Open navigation menu"
              aria-expanded={mobileDrawerOpen}
              aria-controls="ops-workspace-sidebar"
            >
              <Menu size={18} aria-hidden="true" />
            </button>
            <span className="ops-mobile-topbar-title">{activeLabel}</span>
          </div>
          <div className="ops-mobile-topbar-actions">
            <span className="badge badge-navy" style={{ maxWidth: "120px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {isOwner ? "Owner" : user.branch?.code ?? "Receptionist"}
            </span>
            <button
              type="button"
              className="icon-btn"
              onClick={toggleTheme}
              aria-label={theme === "light" ? "Switch to dark theme" : "Switch to light theme"}
            >
              {theme === "light" ? <Moon size={16} aria-hidden="true" /> : <Sun size={16} aria-hidden="true" />}
            </button>
          </div>
        </header>
        <main className="ops-shell-main">{children}</main>
      </div>
    </div>
  );
}
