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
import type { AuthUser, BranchManagerRecord, StaffBooking } from "../src/types/api";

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
          shortCircuit: true,
          source: transpiled.outputText,
        };
      }
    }
    return nextLoad(url, context);
  },
});

const { AuthContext } = await import("../src/context/AuthContext.tsx");
const { ThemeProvider } = await import("../src/context/ThemeContext.tsx");
const { Layout } = await import("../src/components/layout/Layout.tsx");
const { BookingInspectModal } = await import("../src/components/operations/BookingInspectModal.tsx");
const { StaffStatusConfirmModal } = await import("../src/components/staff/StaffStatusConfirmModal.tsx");
const { getNoShowCutoffBlockReason } = await import("../src/utils/operations.ts");

const OWNER_USER: AuthUser = {
  id: 1,
  full_name: "Primary Owner",
  email: "contact@hotelhgrand.in",
  phone: null,
  role: "owner",
  branch_id: null,
  is_active: true,
  branch: null,
};

const MANAGER_USER: AuthUser = {
  id: 2,
  full_name: "Branch Manager",
  email: "mgr1@hotelhgrand.in",
  phone: null,
  role: "branch_manager",
  branch_id: 1,
  is_active: true,
  branch: { id: 1, name: "Hastinapuram", code: "HGR-HST-01", city: "Hyderabad" },
};

function renderWithAuth(user: AuthUser, element: React.ReactElement, initialPath = "/manage/operations") {
  return renderToStaticMarkup(
    React.createElement(
      ThemeProvider,
      null,
      React.createElement(
        AuthContext.Provider,
        {
          value: {
            user,
            loading: false,
            isAuthenticated: true,
            isStaff: true,
            login: async () => user,
            logout: async () => undefined,
            updateUser: () => undefined,
            clearSession: () => undefined,
            refreshProfile: async () => undefined,
          },
        },
        React.createElement(MemoryRouter, { initialEntries: [initialPath] }, element)
      )
    )
  );
}

test("getNoShowCutoffBlockReason blocks future check-in and allows elapsed check-in", () => {
  const refNow = new Date("2026-12-25T10:00:00.000Z");
  assert.ok(
    getNoShowCutoffBlockReason({ check_in_at: "2026-12-25T11:00:00.000Z" }, refNow)
  );
  assert.equal(
    getNoShowCutoffBlockReason({ check_in_at: "2026-12-25T09:00:00.000Z" }, refNow),
    null
  );
});

test("Layout sidebar renders simplified grouped Owner navigation and restricts Admin links from Managers", () => {
  const ownerHtml = renderWithAuth(
    OWNER_USER,
    React.createElement(Layout, null, React.createElement("div", null, "Content"))
  );
  assert.match(ownerHtml, /Front Desk/);
  assert.match(ownerHtml, /Business Management/);
  assert.match(ownerHtml, /Website Management/);
  assert.match(ownerHtml, /Administration/);
  assert.match(ownerHtml, /Owner &amp; User Management/);
  assert.match(ownerHtml, /Account Settings/);
  assert.match(ownerHtml, /Branch Photos/);
  assert.match(ownerHtml, /Collapse sidebar navigation/);

  const mgrHtml = renderWithAuth(
    MANAGER_USER,
    React.createElement(Layout, null, React.createElement("div", null, "Content"))
  );
  assert.doesNotMatch(mgrHtml, /Owner &amp; User Management/);
  assert.doesNotMatch(mgrHtml, /Account Settings/);
  assert.doesNotMatch(mgrHtml, /Staff &amp; Payroll/);
  assert.doesNotMatch(mgrHtml, /Branch Photos/);
  assert.match(mgrHtml, /Receptionist Desk/);
  assert.match(mgrHtml, /Walk-in Bookings/);
  assert.match(mgrHtml, /Offline Bookings/);
});

test("BookingInspectModal renders dedicated no-show audit details separate from cancellation", () => {
  const booking: StaffBooking = {
    id: 99,
    booking_reference: "HGR-NS-99",
    branch_id: 1,
    room_id: 10,
    user_id: 5,
    booking_type: "hourly",
    booking_source: "online",
    status: "no_show",
    check_in_at: "2026-12-25T06:00:00Z",
    check_out_at: "2026-12-25T10:00:00Z",
    actual_check_in_at: null,
    actual_check_out_at: null,
    guest_count: 2,
    duration_units: 4,
    unit_rate: 700,
    total_amount: 2800,
    special_requests: null,
    cancellation_reason: null,
    no_show_reason: "Guest did not arrive or pick up phone calls.",
    no_show_initiator: "owner",
    no_show_marked_at_ist: "2026-12-25T13:15:00+05:30",
    no_show_marked_by_user: { id: 1, full_name: "Primary Owner", role: "owner" },
    created_at: "2026-12-25T04:00:00Z",
    updated_at: "2026-12-25T07:45:00Z",
  };

  const html = renderToStaticMarkup(
    React.createElement(BookingInspectModal, {
      isOpen: true,
      booking,
      onClose: () => undefined,
    })
  );
  assert.match(html, /No-Show Audit Details/);
  assert.match(html, /Guest did not arrive or pick up phone calls\./);
  assert.match(html, /Primary Owner \(Owner\)/);
  assert.doesNotMatch(html, /Cancellation Reason &amp; Audit Details/);
});

test("StaffStatusConfirmModal renders branch reassignment and audit reason controls", () => {
  const mgr: BranchManagerRecord = {
    id: 11,
    full_name: "Rohan Mgr",
    email: "rohan@hotelhgrand.in",
    phone: "+919876543210",
    role: "branch_manager",
    branch_id: 1,
    is_active: true,
    branch: { id: 1, name: "Hastinapuram", code: "HGR-HST-01", city: "Hyderabad" },
  };
  const html = renderToStaticMarkup(
    React.createElement(StaffStatusConfirmModal, {
      manager: mgr,
      branches: [
        { id: 1, name: "Hastinapuram", code: "HGR-HST-01", city: "Hyderabad", state: "Telangana", country: "India", address: "Rd 1", phone: "+919966111069", email: null, is_active: true },
        { id: 2, name: "Panjagutta", code: "HGR-PNJ-02", city: "Hyderabad", state: "Telangana", country: "India", address: "Rd 2", phone: "+919966111069", email: null, is_active: true },
      ],
      submitting: false,
      reason: "Resigned",
      reassignBranchId: "2",
      onReasonChange: () => undefined,
      onReassignBranchIdChange: () => undefined,
      onConfirm: () => undefined,
      onCancel: () => undefined,
    })
  );
  assert.match(html, /Reassign Branch Before Deactivation/);
  assert.match(html, /Deactivation Reason/);
  assert.match(html, /Panjagutta/);
});
