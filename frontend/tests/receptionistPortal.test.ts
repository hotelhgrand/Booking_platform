import assert from "node:assert/strict";
import fs from "node:fs";
import { registerHooks } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import ts from "typescript";
import type { AuthUser, StaffBooking } from "../src/types/api";

const TEST_DIR = path.dirname(fileURLToPath(import.meta.url));
const SRC_ROOT = path.resolve(TEST_DIR, "../src");

function resolveTsFilePath(baseFilePath: string): string | null {
  const candidates = [
    baseFilePath,
    `${baseFilePath}.tsx`,
    `${baseFilePath}.ts`,
    path.join(baseFilePath, "index.tsx"),
    path.join(baseFilePath, "index.ts"),
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
      return candidate;
    }
  }
  return null;
}

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (
      (specifier.startsWith("./") || specifier.startsWith("../")) &&
      context.parentURL?.startsWith("file:")
    ) {
      const parentPath = fileURLToPath(context.parentURL);
      if (parentPath.startsWith(SRC_ROOT) || parentPath.startsWith(TEST_DIR)) {
        const targetBase = path.resolve(path.dirname(parentPath), specifier);
        const resolvedFile = resolveTsFilePath(targetBase);
        if (resolvedFile && (resolvedFile.endsWith(".ts") || resolvedFile.endsWith(".tsx"))) {
          return {
            url: pathToFileURL(resolvedFile).href,
            shortCircuit: true,
          };
        }
      }
    }
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url.startsWith("file:") && (url.endsWith(".tsx") || url.endsWith(".ts"))) {
      const filePath = fileURLToPath(url);
      if (filePath.startsWith(SRC_ROOT)) {
        const source = fs.readFileSync(filePath, "utf8");
        const transpiled = ts.transpileModule(source, {
          fileName: filePath,
          compilerOptions: {
            module: ts.ModuleKind.ESNext,
            target: ts.ScriptTarget.ES2022,
            jsx: ts.JsxEmit.ReactJSX,
            esModuleInterop: true,
          },
        });
        return {
          format: "module",
          source: transpiled.outputText,
          shortCircuit: true,
        };
      }
    }
    return nextLoad(url, context);
  },
});

const RECEPTIONIST_USER: AuthUser = {
  id: 21,
  full_name: "Anitha Devi",
  email: "manager.hastinapuram@hotelhgrand.in",
  phone: null,
  role: "branch_manager",
  branch_id: 1,
  is_active: true,
  created_at: null,
  branch: {
    id: 1,
    code: "HGR-HYD-01",
    name: "Hastinapuram",
    city: "Hyderabad",
  },
};

const OWNER_USER: AuthUser = {
  id: 1,
  full_name: "Hotel Owner",
  email: "owner@hotelhgrand.in",
  phone: null,
  role: "owner",
  branch_id: null,
  is_active: true,
  created_at: null,
};

test("Receptionist sidebar includes 9 front-desk navigation items plus Settings & Security while hiding owner-only modules", async () => {
  const { getSidebarGroupsForRole } = await import("../src/components/layout/Layout.tsx");

  const receptionistGroups = getSidebarGroupsForRole(false);
  const receptionistItems = receptionistGroups.flatMap((g) => g.items);
  assert.deepEqual(
    receptionistItems.map((i) => i.label),
    [
      "Dashboard",
      "Bookings",
      "New Booking",
      "Walk-in Bookings",
      "Offline Bookings",
      "Check-in / Check-out",
      "Room Availability",
      "Payments",
      "Customer Search",
      "Settings & Security",
    ]
  );
  const flatUrls = receptionistItems.map((i) => i.to).join(" ");
  assert.doesNotMatch(flatUrls, /\/manage\/(team|finance|expenses|branches|staff|settings|media)/);

  const ownerItems = getSidebarGroupsForRole(true).flatMap((g) => g.items);
  const ownerLabels = ownerItems.map((i) => i.label);
  assert.ok(ownerLabels.includes("Staff & Payroll"));
  assert.ok(ownerLabels.includes("Expenses & Finance"));
  assert.ok(ownerLabels.includes("Revenue & P&L"));
  assert.ok(ownerLabels.includes("Branches"));
  assert.ok(ownerLabels.includes("Owner & User Management"));
});

test("Route protection restricts payroll, finance, media, branches, staff, and settings to Owner only", async () => {
  const { OWNER_ROLES, STAFF_ROLES, evaluateRouteAccess } = await import("../src/utils/access.ts");

  assert.equal(evaluateRouteAccess(RECEPTIONIST_USER, false, STAFF_ROLES), "authorized");
  assert.equal(evaluateRouteAccess(RECEPTIONIST_USER, false, OWNER_ROLES), "forbidden");
  assert.equal(evaluateRouteAccess(OWNER_USER, false, OWNER_ROLES), "authorized");

  const appSource = fs.readFileSync(path.join(SRC_ROOT, "App.tsx"), "utf8");
  assert.match(appSource, /path="\/receptionist\/login"/);
  for (const routePath of [
    "/manage/finance",
    "/manage/team",
    "/manage/media",
    "/manage/staff",
    "/manage/expenses",
    "/manage/branches",
    "/manage/settings",
  ]) {
    const escaped = routePath.replace(/\//g, "\\/");
    const regex = new RegExp(`path="${escaped}"[\\s\\S]{0,180}allowedRoles=\\{OWNER_ROLES\\}`);
    assert.match(appSource, regex, `${routePath} must require OWNER_ROLES`);
  }
});

test("Receptionist New Booking launcher and modal present Walk-In and Offline buttons with no source dropdown", async () => {
  const { ReceptionistNewBookingPanel } = await import(
    "../src/components/operations/ReceptionistPanels.tsx"
  );
  const {
    StaffBookingCreateModalView,
    createInitialStaffBookingCreateFormState,
    createInitialWalkInFormState,
    evaluateStaffBookingCreateForm,
  } = await import("../src/components/operations/StaffBookingCreateModal.tsx");
  const { resolveOperationsScope } = await import("../src/utils/operations.ts");

  const launcherHtml = renderToStaticMarkup(
    React.createElement(ReceptionistNewBookingPanel, {
      onSelectWalkIn: () => {},
      onSelectOffline: () => {},
    })
  );
  assert.match(launcherHtml, /WALK-IN BOOKING/);
  assert.match(launcherHtml, /OFFLINE BOOKING/);
  assert.doesNotMatch(launcherHtml, /<select/i);

  const scope = resolveOperationsScope(RECEPTIONIST_USER, 1);
  const walkInForm = createInitialStaffBookingCreateFormState(scope, []);
  const evalWalkIn = evaluateStaffBookingCreateForm({
    scope,
    form: walkInForm,
    selectedCustomer: null,
    customerSearchQuery: "",
    walkInForm: createInitialWalkInFormState(),
    availabilityResult: null,
    availabilityChecking: false,
    availabilityError: null,
  });

  const modalHtml = renderToStaticMarkup(
    React.createElement(
      MemoryRouter,
      null,
      React.createElement(StaffBookingCreateModalView, {
        isOpen: true,
        scope,
        user: RECEPTIONIST_USER,
        branches: [],
        form: walkInForm,
        evaluation: evalWalkIn,
        selectedCustomer: null,
        customerSearchQuery: "",
        customerResults: [],
        customerPaginationTotal: null,
        customerSearching: false,
        customerSearchApiError: null,
        walkInOpen: false,
        walkInForm: createInitialWalkInFormState(),
        walkInShowValidation: false,
        walkInSubmitting: false,
        walkInError: null,
        availableCategories: [],
        categoriesLoading: false,
        categoriesError: null,
        availabilityChecking: false,
        availabilityError: null,
        availabilityResult: null,
        showValidationErrors: false,
        lockBookingSource: true,
        onClose: () => {},
        onSubmit: () => {},
        onFieldChange: () => {},
        onCustomerSearchQueryChange: () => {},
        onSearchCustomersTrigger: () => {},
        onSelectCustomer: () => {},
        onClearCustomer: () => {},
        onToggleWalkIn: () => {},
        onWalkInFieldChange: () => {},
        onSubmitWalkIn: () => {},
        onRefreshAvailability: () => {},
        onFormSubmit: () => {},
      })
    )
  );
  assert.match(modalHtml, /Step 1 · Customer Profile/);
  assert.match(modalHtml, /Step 2 · Booking &amp; Stay Details/);
  assert.match(modalHtml, /Step 3 · Select Available Room/);
  assert.match(modalHtml, /Step 4 · Payment Details/);
  assert.match(modalHtml, /Confirm Walk-In Booking/);
  assert.doesNotMatch(modalHtml, /id="[^"]*-source"/);
});

test("Receptionist daily overview metrics compute all 6 counts and 4 quick actions accurately", async () => {
  const { ReceptionistDailyOverview, computeReceptionistDailyMetrics } = await import(
    "../src/components/operations/ReceptionistPanels.tsx"
  );

  const sampleBookings: StaffBooking[] = [
    {
      id: 1,
      booking_reference: "HGR-101",
      customer_id: 10,
      branch_id: 1,
      room_id: 101,
      booking_type: "hourly",
      booking_source: "walk_in",
      status: "confirmed",
      payment_status: "paid",
      check_in_at: "2026-12-25T08:00:00Z",
      check_out_at: "2026-12-25T10:00:00Z",
      duration_hours: 2,
      guest_count: 2,
      unit_rate: 600,
      base_amount: 1200,
      discount_amount: 0,
      extra_guest_fee: 0,
      total_amount: 1200,
      paid_amount: 1200,
      outstanding_balance: 0,
      created_at: "2026-12-25T07:30:00Z",
      updated_at: null,
      special_requests: null,
    },
    {
      id: 2,
      booking_reference: "HGR-102",
      customer_id: 11,
      branch_id: 1,
      room_id: 102,
      booking_type: "hourly",
      booking_source: "offline",
      status: "pending",
      payment_status: "unpaid",
      check_in_at: "2026-12-25T09:00:00Z",
      check_out_at: "2026-12-25T11:00:00Z",
      duration_hours: 2,
      guest_count: 1,
      unit_rate: 600,
      base_amount: 1200,
      discount_amount: 0,
      extra_guest_fee: 0,
      total_amount: 1200,
      paid_amount: 0,
      outstanding_balance: 1200,
      created_at: "2026-12-25T08:30:00Z",
      updated_at: null,
      special_requests: null,
    },
    {
      id: 3,
      booking_reference: "HGR-103",
      customer_id: 12,
      branch_id: 1,
      room_id: 103,
      booking_type: "full_day",
      booking_source: "online",
      status: "checked_in",
      payment_status: "paid",
      check_in_at: "2026-12-24T12:00:00Z",
      check_out_at: "2026-12-25T12:00:00Z",
      duration_hours: 24,
      guest_count: 2,
      unit_rate: 1800,
      base_amount: 1800,
      discount_amount: 0,
      extra_guest_fee: 0,
      total_amount: 1800,
      paid_amount: 1800,
      outstanding_balance: 0,
      created_at: "2026-12-24T11:00:00Z",
      updated_at: null,
      special_requests: null,
    },
  ];

  const metrics = computeReceptionistDailyMetrics({
    bookings: sampleBookings,
    roomSummary: {
      totalRooms: 10,
      activeRooms: 10,
      inactiveRooms: 0,
      available: 7,
      occupied: 1,
      cleaning: 1,
      maintenance: 1,
      out_of_service: 0,
    },
    propertyDateKey: "2026-12-25",
  });

  assert.equal(metrics.todaysBookings, 2);
  assert.equal(metrics.expectedArrivals, 1);
  assert.equal(metrics.expectedDepartures, 1);
  assert.equal(metrics.availableRooms, 7);
  assert.equal(metrics.totalRooms, 10);
  assert.equal(metrics.pendingBookings, 1);
  assert.equal(metrics.pendingPayments, 1);

  const overviewHtml = renderToStaticMarkup(
    React.createElement(ReceptionistDailyOverview, {
      metrics,
      onNewWalkIn: () => {},
      onNewOffline: () => {},
      onQuickCheckIn: () => {},
      onQuickCheckOut: () => {},
    })
  );
  for (const label of [
    "Today&#x27;s Bookings",
    "Expected Arrivals",
    "Expected Departures",
    "Available Rooms",
    "Pending Bookings",
    "Pending Payments",
    "New Walk-in",
    "Offline Booking",
    "Check-in",
    "Check-out",
  ]) {
    assert.ok(overviewHtml.includes(label), `Missing overview label: ${label}`);
  }
});
