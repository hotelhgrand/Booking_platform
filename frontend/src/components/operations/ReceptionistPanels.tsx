import {
  BedDouble,
  CalendarCheck2,
  CalendarClock,
  Clock,
  CreditCard,
  Footprints,
  LogIn,
  LogOut,
  Phone,
  Search,
  UserPlus,
  Users,
} from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ApiError } from "../../services/api.ts";
import {
  createWalkInCustomer,
  lookupCustomerByPhone,
  searchCustomers,
} from "../../services/operationsApi.ts";
import type {
  CustomerSummary,
  StaffBooking,
} from "../../types/api";
import { DEFAULT_PHONE_COUNTRY } from "../../utils/authValidation.ts";
import {
  MAX_CUSTOMER_SEARCH_LENGTH,
  PROPERTY_TIME_ZONE,
  formatCustomerDisplayEmail,
  getPropertyCurrentDateKey,
  validateCustomerSearchQuery,
  validateWalkInCustomerInput,
  type RoomStatusSummary,
  type StaffBookingSource,
} from "../../utils/operations.ts";
import type { WalkInCustomerFormState } from "./StaffBookingCreateModal.tsx";
import { Button } from "../common/Button.tsx";
import { PhoneNumberField } from "../common/PhoneNumberField.tsx";

export interface ReceptionistDailyMetrics {
  todaysBookings: number;
  expectedArrivals: number;
  expectedDepartures: number;
  availableRooms: number | null;
  totalRooms: number | null;
  pendingBookings: number;
  pendingPayments: number;
}

function isIsoOnPropertyDate(isoString: string | null | undefined, dateKey: string): boolean {
  if (!isoString) {
    return false;
  }
  const parsed = Date.parse(isoString);
  if (!Number.isFinite(parsed)) {
    return false;
  }
  const formatted = new Intl.DateTimeFormat("en-CA", {
    timeZone: PROPERTY_TIME_ZONE,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(parsed));
  return formatted === dateKey;
}

export function computeReceptionistDailyMetrics(params: {
  bookings: readonly StaffBooking[];
  roomSummary: RoomStatusSummary | null;
  todayCheckInsCount?: number | null;
  propertyDateKey?: string;
}): ReceptionistDailyMetrics {
  const dateKey = params.propertyDateKey ?? getPropertyCurrentDateKey();
  const activeBookings = params.bookings.filter(
    (b) => b.status !== "cancelled" && b.status !== "no_show"
  );

  const todaysBookingsCount = activeBookings.filter(
    (b) =>
      isIsoOnPropertyDate(b.check_in_at, dateKey) ||
      isIsoOnPropertyDate(b.created_at, dateKey)
  ).length;

  const expectedArrivals = activeBookings.filter((b) => b.status === "confirmed").length;
  const expectedDepartures = activeBookings.filter((b) => b.status === "checked_in").length;
  const pendingBookings = activeBookings.filter((b) => b.status === "pending").length;
  const pendingPayments = activeBookings.filter((b) => {
    const balance =
      b.outstanding_balance ?? Math.max(0, b.total_amount - (b.paid_amount ?? 0));
    return balance > 0;
  }).length;

  return {
    todaysBookings: Math.max(todaysBookingsCount, params.todayCheckInsCount ?? 0),
    expectedArrivals,
    expectedDepartures,
    availableRooms: params.roomSummary ? params.roomSummary.available : null,
    totalRooms: params.roomSummary ? params.roomSummary.activeRooms : null,
    pendingBookings,
    pendingPayments,
  };
}

export interface ReceptionistDailyOverviewProps {
  metrics: ReceptionistDailyMetrics;
  loading?: boolean;
  onNewWalkIn: () => void;
  onNewOffline: () => void;
  onQuickCheckIn: () => void;
  onQuickCheckOut: () => void;
}

export function ReceptionistDailyOverview({
  metrics,
  loading = false,
  onNewWalkIn,
  onNewOffline,
  onQuickCheckIn,
  onQuickCheckOut,
}: ReceptionistDailyOverviewProps) {
  const formatVal = (val: number | null) =>
    loading && val === null ? "..." : val === null ? "—" : String(val);

  const cards = [
    {
      id: "todays-bookings",
      label: "Today's Bookings",
      value: formatVal(metrics.todaysBookings),
      hint: "Scheduled or created today",
      icon: <CalendarCheck2 size={18} aria-hidden="true" />,
      tone: "gold",
    },
    {
      id: "expected-arrivals",
      label: "Expected Arrivals",
      value: formatVal(metrics.expectedArrivals),
      hint: "Confirmed, ready for check-in",
      icon: <LogIn size={18} aria-hidden="true" />,
      tone: "navy",
    },
    {
      id: "expected-departures",
      label: "Expected Departures",
      value: formatVal(metrics.expectedDepartures),
      hint: "Currently checked in",
      icon: <LogOut size={18} aria-hidden="true" />,
      tone: "navy",
    },
    {
      id: "available-rooms",
      label: "Available Rooms",
      value:
        metrics.availableRooms !== null && metrics.totalRooms !== null
          ? `${metrics.availableRooms} / ${metrics.totalRooms}`
          : formatVal(metrics.availableRooms),
      hint: "Ready for new guests",
      icon: <BedDouble size={18} aria-hidden="true" />,
      tone: "success",
    },
    {
      id: "pending-bookings",
      label: "Pending Bookings",
      value: formatVal(metrics.pendingBookings),
      hint: "Need desk confirmation",
      icon: <Clock size={18} aria-hidden="true" />,
      tone: "warning",
    },
    {
      id: "pending-payments",
      label: "Pending Payments",
      value: formatVal(metrics.pendingPayments),
      hint: "Unpaid or balance due",
      icon: <CreditCard size={18} aria-hidden="true" />,
      tone: "warning",
    },
  ];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-4)" }}>
      <section aria-label="Receptionist daily overview">
        <div
          className="ops-kpi-grid"
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
            gap: "12px",
          }}
        >
          {cards.map((card) => (
            <article key={card.id} className="ops-kpi-card" style={{ padding: "14px" }}>
              <div className="ops-kpi-top">
                <span className="ops-kpi-label">{card.label}</span>
                <span className="ops-kpi-icon">{card.icon}</span>
              </div>
              <div className="ops-kpi-value" style={{ fontSize: "1.45rem" }}>
                {card.value}
              </div>
              <span className="ops-cell-secondary">{card.hint}</span>
            </article>
          ))}
        </div>
      </section>

      <section
        className="ops-section-card"
        style={{ padding: "14px" }}
        aria-label="Receptionist quick actions"
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: "10px",
            marginBottom: "10px",
          }}
        >
          <div>
            <h2 style={{ fontSize: "1rem", margin: 0 }}>Quick Front-Desk Actions</h2>
            <p className="ops-cell-secondary" style={{ margin: "2px 0 0" }}>
              One-click desk shortcuts for walk-in guests, phone reservations, and arrivals.
            </p>
          </div>
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
            gap: "10px",
          }}
        >
          <Button type="button" variant="gold" onClick={onNewWalkIn}>
            <Footprints size={16} aria-hidden="true" />
            New Walk-in
          </Button>
          <Button type="button" variant="primary" onClick={onNewOffline}>
            <Phone size={16} aria-hidden="true" />
            Offline Booking
          </Button>
          <Button type="button" variant="secondary" onClick={onQuickCheckIn}>
            <LogIn size={16} aria-hidden="true" />
            Check-in
          </Button>
          <Button type="button" variant="secondary" onClick={onQuickCheckOut}>
            <LogOut size={16} aria-hidden="true" />
            Check-out
          </Button>
        </div>
      </section>
    </div>
  );
}

export interface ReceptionistNewBookingPanelProps {
  onSelectWalkIn: () => void;
  onSelectOffline: () => void;
}

export function ReceptionistNewBookingPanel({
  onSelectWalkIn,
  onSelectOffline,
}: ReceptionistNewBookingPanelProps) {
  return (
    <section
      className="ops-section-card"
      style={{ padding: "18px", display: "flex", flexDirection: "column", gap: "16px" }}
      aria-label="New booking type selection"
    >
      <div>
        <span className="eyebrow">Step 1 · Select Booking Type</span>
        <h2 style={{ margin: "4px 0 6px" }}>Create a New Room Booking</h2>
        <p className="ops-cell-secondary" style={{ margin: 0, maxWidth: "64ch" }}>
          Choose whether the guest is standing at the reception desk or booking via phone /
          WhatsApp. Each button opens a dedicated 4-step form locked to that booking type.
        </p>
      </div>

      <div className="ops-choice-list ops-choice-list-2" style={{ gap: "14px" }}>
        <button
          type="button"
          className="ops-choice-card"
          data-booking-mode="walk_in"
          style={{ padding: "20px", textAlign: "left", gap: "10px" }}
          onClick={onSelectWalkIn}
        >
          <div className="override-card-top">
            <span className="badge badge-gold">
              <Footprints size={15} aria-hidden="true" />
              <span>At Hotel Desk</span>
            </span>
          </div>
          <strong style={{ fontSize: "1.15rem" }}>WALK-IN BOOKING</strong>
          <span className="ops-cell-secondary">
            Customer is physically present at the hotel. Verify guest details, pick an available
            room, and confirm immediately.
          </span>
        </button>

        <button
          type="button"
          className="ops-choice-card"
          data-booking-mode="offline"
          style={{ padding: "20px", textAlign: "left", gap: "10px" }}
          onClick={onSelectOffline}
        >
          <div className="override-card-top">
            <span className="badge badge-navy">
              <Phone size={15} aria-hidden="true" />
              <span>Phone / WhatsApp</span>
            </span>
          </div>
          <strong style={{ fontSize: "1.15rem" }}>OFFLINE BOOKING</strong>
          <span className="ops-cell-secondary">
            Reservation via phone, WhatsApp, or direct contact. Holds the requested slot as
            offline reservation until check-in.
          </span>
        </button>
      </div>

      <div
        className="avail-banner"
        style={{ border: "1px solid var(--color-border)", margin: 0 }}
      >
        <span className="avail-banner-title">
          <CalendarClock size={16} aria-hidden="true" />
          <span>4 Simple Steps:</span>
        </span>
        <span className="ops-cell-secondary">
          1. Customer Details → 2. Booking &amp; Duration → 3. Available Room → 4. Payment &amp;
          Confirm
        </span>
      </div>
    </section>
  );
}

export interface ReceptionistCustomerSearchPanelProps {
  onStartBookingForMode: (mode: StaffBookingSource, customer?: CustomerSummary) => void;
}

export function ReceptionistCustomerSearchPanel({
  onStartBookingForMode,
}: ReceptionistCustomerSearchPanelProps) {
  const [query, setQuery] = useState<string>("");
  const [results, setResults] = useState<CustomerSummary[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState<boolean>(false);
  const [newCustomer, setNewCustomer] = useState<WalkInCustomerFormState>({
    fullName: "",
    email: "",
    phone: "",
    phoneCountry: DEFAULT_PHONE_COUNTRY,
  });
  const [creating, setCreating] = useState<boolean>(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [createSuccess, setCreateSuccess] = useState<string | null>(null);

  const runSearch = useCallback(async (searchText: string) => {
    const check = validateCustomerSearchQuery(searchText);
    if (!check.valid) {
      setError(check.error);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const response = await searchCustomers({
        q: check.value || undefined,
        page: 1,
        limit: 20,
      });
      setResults(response.customers);
      setTotal(response.pagination.total);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Failed to search customers.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void runSearch("");
  }, [runSearch]);

  const handleSearchSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void runSearch(query);
  };

  const handleCreateSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const validation = validateWalkInCustomerInput(newCustomer);
    if (!validation.valid || !validation.payload) {
      setCreateError(
        validation.errors.fullName ??
          validation.errors.phone ??
          validation.errors.email ??
          "Please enter valid full name and mobile number."
      );
      return;
    }
    setCreating(true);
    setCreateError(null);
    setCreateSuccess(null);
    try {
      try {
        const phoneMatch = await lookupCustomerByPhone(
          validation.payload.phone,
          validation.payload.phone_country ?? undefined
        );
        if (phoneMatch.customer) {
          setCreateSuccess(
            `Existing customer ${phoneMatch.customer.full_name} (${
              phoneMatch.customer.phone ?? phoneMatch.customer.email
            }) matched by mobile number — customer history preserved.`
          );
          setCreateOpen(false);
          setNewCustomer({
            fullName: "",
            email: "",
            phone: "",
            phoneCountry: DEFAULT_PHONE_COUNTRY,
          });
          await runSearch(phoneMatch.customer.phone ?? phoneMatch.customer.full_name);
          return;
        }
      } catch {
        // Proceed cleanly to POST /customers when lookup fails
      }

      const created = await createWalkInCustomer(validation.payload);
      setCreateSuccess(
        `Customer ${created.full_name} (${created.phone ?? created.email}) registered cleanly.`
      );
      setCreateOpen(false);
      setNewCustomer({
        fullName: "",
        email: "",
        phone: "",
        phoneCountry: DEFAULT_PHONE_COUNTRY,
      });
      await runSearch(created.phone ?? created.full_name);
    } catch (err) {
      const suppliedEmail = validation.payload.email?.trim().toLowerCase() ?? "";
      if (err instanceof ApiError && err.status === 409 && suppliedEmail) {
        try {
          const emailMatches = await searchCustomers({ q: suppliedEmail, page: 1, limit: 10 });
          const exactMatch = emailMatches.customers.find(
            (cust) => cust.email.trim().toLowerCase() === suppliedEmail
          );
          if (exactMatch) {
            setCreateSuccess(
              `Existing customer ${exactMatch.full_name} (${
                exactMatch.phone ?? exactMatch.email
              }) matched by email — customer history preserved.`
            );
            setCreateOpen(false);
            setNewCustomer({
              fullName: "",
              email: "",
              phone: "",
              phoneCountry: DEFAULT_PHONE_COUNTRY,
            });
            setResults(emailMatches.customers);
            setTotal(emailMatches.pagination.total);
            return;
          }
        } catch {
          // Fall through to show the backend 409 message below
        }
      }
      setCreateError(
        err instanceof Error && err.message ? err.message : "Unable to register customer."
      );
    } finally {
      setCreating(false);
    }
  };

  return (
    <section
      className="ops-section-card"
      style={{ padding: "16px", display: "flex", flexDirection: "column", gap: "14px" }}
      aria-label="Customer search"
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: "10px",
        }}
      >
        <div>
          <span className="eyebrow">Guest Directory</span>
          <h2 style={{ margin: "4px 0 4px" }}>Customer Search &amp; Registration</h2>
          <p className="ops-cell-secondary" style={{ margin: 0 }}>
            Find returning guests by name, mobile number, or email, or register a new guest.
          </p>
        </div>
        <Button
          type="button"
          variant={createOpen ? "ghost" : "gold"}
          size="sm"
          onClick={() => {
            setCreateOpen((prev) => !prev);
            setCreateError(null);
          }}
        >
          <UserPlus size={15} aria-hidden="true" />
          {createOpen ? "Cancel New Customer" : "Add New Customer"}
        </Button>
      </div>

      {createSuccess ? (
        <div className="avail-banner avail-banner-success" role="status">
          <span>{createSuccess}</span>
        </div>
      ) : null}

      {createOpen ? (
        <form
          onSubmit={handleCreateSubmit}
          className="override-field-card"
          style={{ display: "flex", flexDirection: "column", gap: "10px" }}
        >
          <strong>Register New Guest (No password required)</strong>
          {createError ? (
            <div className="avail-banner avail-banner-error" role="alert">
              <span>{createError}</span>
            </div>
          ) : null}
          <div className="form-grid-2">
            <div className="field-group">
              <label className="field-label" htmlFor="rec-new-cust-name">
                Full name *
              </label>
              <input
                id="rec-new-cust-name"
                type="text"
                className="input"
                value={newCustomer.fullName}
                onChange={(e) => setNewCustomer((prev) => ({ ...prev, fullName: e.target.value }))}
                placeholder="Guest full name"
              />
            </div>
            <div className="field-group">
              <label className="field-label" htmlFor="rec-new-cust-phone">
                Mobile number *
              </label>
              <PhoneNumberField
                id="rec-new-cust-phone"
                phone={newCustomer.phone}
                phoneCountry={newCustomer.phoneCountry ?? DEFAULT_PHONE_COUNTRY}
                onPhoneChange={(val) => setNewCustomer((prev) => ({ ...prev, phone: val }))}
                onCountryChange={(country) =>
                  setNewCustomer((prev) => ({ ...prev, phoneCountry: country }))
                }
              />
            </div>
          </div>
          <div className="field-group">
            <label className="field-label" htmlFor="rec-new-cust-email">
              Email address (Optional)
            </label>
            <input
              id="rec-new-cust-email"
              type="email"
              className="input"
              value={newCustomer.email}
              onChange={(e) => setNewCustomer((prev) => ({ ...prev, email: e.target.value }))}
              placeholder="Optional: guest@example.com"
            />
          </div>
          <div className="ops-inline-badges" style={{ justifyContent: "flex-end" }}>
            <Button type="submit" variant="primary" size="sm" disabled={creating}>
              <UserPlus size={14} aria-hidden="true" />
              {creating ? "Saving..." : "Save Customer"}
            </Button>
          </div>
        </form>
      ) : null}

      <form onSubmit={handleSearchSubmit} className="ops-search-row">
        <input
          type="search"
          className="input"
          value={query}
          maxLength={MAX_CUSTOMER_SEARCH_LENGTH}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search by customer name, 10-digit mobile number, or email..."
          aria-label="Search customers"
        />
        <Button type="submit" variant="secondary" size="sm" disabled={loading}>
          <Search size={15} aria-hidden="true" />
          {loading ? "Searching..." : "Search"}
        </Button>
      </form>

      {error ? (
        <div className="avail-banner avail-banner-error" role="alert">
          <span>{error}</span>
        </div>
      ) : null}

      {results.length === 0 && !loading ? (
        <p className="ops-cell-secondary" style={{ margin: 0 }}>
          No matching customers found. Use &ldquo;Add New Customer&rdquo; above to create one.
        </p>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
          <div className="ops-cell-secondary">
            Showing {results.length}
            {total !== null ? ` of ${total}` : ""} guests
          </div>
          <div className="ops-choice-list ops-choice-list-2">
            {results.map((cust) => {
              const displayEmail = formatCustomerDisplayEmail(cust.email, cust.has_real_email);
              return (
              <div key={cust.id} className="ops-choice-card" style={{ gap: "8px" }}>
                <div className="override-card-top">
                  <strong className="ops-cell-primary">{cust.full_name}</strong>
                  <span className="badge badge-neutral">
                    <Users size={12} aria-hidden="true" /> Guest
                  </span>
                </div>
                <span className="ops-cell-secondary">{cust.phone ?? "No phone"}</span>
                {displayEmail ? <span className="ops-cell-secondary">{displayEmail}</span> : null}
                <div className="ops-inline-badges" style={{ marginTop: "4px" }}>
                  <Button
                    type="button"
                    variant="gold"
                    size="sm"
                    onClick={() => onStartBookingForMode("walk_in", cust)}
                  >
                    <Footprints size={13} aria-hidden="true" />
                    Walk-In
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={() => onStartBookingForMode("offline", cust)}
                  >
                    <Phone size={13} aria-hidden="true" />
                    Offline
                  </Button>
                </div>
              </div>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}
