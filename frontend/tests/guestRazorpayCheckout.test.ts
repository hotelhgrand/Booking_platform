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
import type {
  CreateGuestPaymentOrderResponse,
  GuestBooking,
  GuestPaymentAttempt,
  GuestPaymentStatusResponse,
  VerifyGuestPaymentResponse,
} from "../src/types/api";
import type { RazorpayCheckoutOptions } from "../src/utils/razorpayCheckout.ts";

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

const { ApiError } = await import("../src/services/api.ts");
const {
  createPublicGuestPaymentOrder,
  fetchPublicGuestPaymentStatus,
  verifyPublicGuestPayment,
} = await import("../src/services/publicApi.ts");
const {
  RAZORPAY_CHECKOUT_SCRIPT_URL,
  loadRazorpayCheckoutScript,
  openRazorpayStandardCheckout,
  resetRazorpayCheckoutLoaderCache,
} = await import("../src/utils/razorpayCheckout.ts");
const {
  deriveGuestPaymentUiState,
  evaluateGuestRetryEligibility,
  executeGuestPaymentCheckout,
  fetchAuthoritativeGuestPaymentStateWithRetry,
  formatGuestPaymentApiError,
  pollGuestPaymentStatusWithBackoff,
} = await import("../src/utils/guestPayment.ts");
const { getPaymentMethodLabel } = await import("../src/utils/operations.ts");
const { GuestPaymentPageView } = await import("../src/pages/GuestPaymentPage.tsx");
const { GuestConfirmationPageView } = await import("../src/pages/GuestConfirmationPage.tsx");

function jsonResponse(body: unknown, status = 200, headers?: Record<string, string>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      ...headers,
    },
  });
}

function buildBooking(overrides: Partial<GuestBooking> = {}): GuestBooking {
  return {
    id: 77,
    booking_reference: "HGR-PAY77",
    branch_id: 1,
    room_id: 101,
    booking_type: "hourly",
    booking_source: "online",
    status: "confirmed",
    check_in_at: "2027-02-10T08:30:00+00:00",
    check_out_at: "2027-02-10T10:30:00+00:00",
    actual_check_in_at: null,
    actual_check_out_at: null,
    guest_count: 2,
    duration_units: 2,
    unit_rate: 600.25,
    total_amount: 1200.5,
    currency: "INR",
    payment_status: "unpaid",
    late_payment_review: false,
    paid_amount: 0,
    refunded_amount: 0,
    outstanding_balance: 1200.5,
    special_requests: null,
    cancellation_reason: null,
    created_at: "2027-02-10T06:00:00+00:00",
    updated_at: "2027-02-10T06:00:00+00:00",
    guest: {
      full_name: "Ananya Rao",
      email: "ananya@example.com",
      phone: "+91-9876500001",
    },
    branch: {
      id: 1,
      name: "HotelHGrand Vanasthalipuram",
      code: "VNS",
      address: "Plot 12",
      city: "Hyderabad",
      state: "Telangana",
      country: "India",
      postal_code: "500070",
      phone: "+91-40-24001100",
      email: null,
    },
    room: {
      id: 101,
      room_number: "101",
      floor: 1,
      is_ac: true,
      amenities: ["Wi-Fi"],
      category_id: 1,
      category_name: "Deluxe Executive",
    },
    ...overrides,
  };
}

function buildAttempt(overrides: Partial<GuestPaymentAttempt> = {}): GuestPaymentAttempt {
  return {
    id: 11,
    attempt_reference: "HGR-ATT-000111222333",
    provider: "razorpay",
    gateway_order_id: "order_Rzp001",
    gateway_payment_id: null,
    amount_paise: 120050,
    amount: 1200.5,
    currency: "INR",
    attempt_status: "pending",
    reconciliation_status: "not_needed",
    gateway_method: null,
    payment_id: null,
    failure_code: null,
    failure_reason: null,
    last_reconciled_at: null,
    created_at: "2027-02-10T06:01:00+00:00",
    updated_at: "2027-02-10T06:01:00+00:00",
    ...overrides,
  };
}

function buildPaymentStatus(
  overrides: Partial<GuestPaymentStatusResponse> = {}
): GuestPaymentStatusResponse {
  return {
    booking_reference: "HGR-PAY77",
    booking_status: "confirmed",
    currency: "INR",
    booking_total: 1200.5,
    paid_amount: 0,
    refunded_amount: 0,
    outstanding_balance: 1200.5,
    payment_status: "unpaid",
    late_payment_review: false,
    reconciliation_pending: false,
    latest_attempt: null,
    attempts: [],
    retry_policy: {
      configured: false,
      failed_attempts_count: 0,
      max_retry_count: null,
      retry_deadline_minutes: null,
      retry_deadline_at: null,
    },
    ...overrides,
  };
}

function buildCreateOrderResponse(
  overrides: Partial<CreateGuestPaymentOrderResponse> = {}
): CreateGuestPaymentOrderResponse {
  return {
    message: "Razorpay payment order created successfully.",
    resumed: false,
    reconciled: false,
    booking_reference: "HGR-PAY77",
    booking_status: "confirmed",
    payment_status: "unpaid",
    attempt: buildAttempt(),
    checkout: {
      provider: "razorpay",
      environment: "test",
      key_id: "rzp_test_HotelHGrand01",
      order_id: "order_Rzp001",
      amount_paise: 120050,
      currency: "INR",
      name: "HotelHGrand",
      description: "Booking HGR-PAY77",
      prefill: {
        name: "Ananya Rao",
        email: "ananya@example.com",
        contact: "+91-9876500001",
      },
      notes: {
        booking_reference: "HGR-PAY77",
        attempt_reference: "HGR-ATT-000111222333",
      },
    },
    ...overrides,
  };
}

function renderPaymentView(
  overrides: Partial<Parameters<typeof GuestPaymentPageView>[0]> = {}
): string {
  const props: Parameters<typeof GuestPaymentPageView>[0] = {
    bookingReference: "HGR-PAY77",
    loading: false,
    loadError: null,
    tokenMissing: false,
    booking: buildBooking(),
    paymentStatus: buildPaymentStatus(),
    localPhase: "idle",
    modalDismissedAfterAttempt: false,
    checkingStatus: false,
    actionNotice: null,
    actionError: null,
    tokenSavedWarning: false,
    onRetryLoad: () => {},
    onPayNow: () => {},
    onCheckStatus: () => {},
    ...overrides,
  };
  return renderToStaticMarkup(
    React.createElement(MemoryRouter, null, React.createElement(GuestPaymentPageView, props))
  );
}

function renderConfirmationView(
  overrides: Partial<Parameters<typeof GuestConfirmationPageView>[0]> = {}
): string {
  const props: Parameters<typeof GuestConfirmationPageView>[0] = {
    bookingReference: "HGR-PAY77",
    loading: false,
    loadError: null,
    tokenMissing: false,
    booking: buildBooking({ status: "confirmed" }),
    onRetryLoad: () => {},
    ...overrides,
  };
  return renderToStaticMarkup(
    React.createElement(MemoryRouter, null, React.createElement(GuestConfirmationPageView, props))
  );
}

test("Payment page renders authoritative booking details, locked 100% INR amount, and loading states", () => {
  const unpaidHtml = renderPaymentView();
  assert.match(unpaidHtml, /HotelHGrand Secure Checkout/);
  assert.match(unpaidHtml, /HGR-PAY77/);
  assert.match(unpaidHtml, /HotelHGrand Vanasthalipuram/);
  assert.doesNotMatch(unpaidHtml, /Room 101/);
  assert.match(unpaidHtml, /Deluxe Executive/);
  assert.match(unpaidHtml, /2 hrs/);
  assert.match(unpaidHtml, /Ananya Rao/);
  assert.match(unpaidHtml, /1,200\.5/);
  assert.match(unpaidHtml, /Payment: Payment Required/);
  assert.match(unpaidHtml, /Pay Now/);
  assert.match(unpaidHtml, /100% upfront payment in INR/);
  assert.match(unpaidHtml, /Pay at Property and online partial payments are not available/);
  assert.equal(/<input[^>]+type=["']?number/i.test(unpaidHtml), false);

  const loadingOrderHtml = renderPaymentView({ localPhase: "creating_order" });
  assert.match(loadingOrderHtml, /Preparing Razorpay Checkout\.\.\./);

  const initialLoadingHtml = renderPaymentView({ loading: true, booking: null, paymentStatus: null });
  assert.match(initialLoadingHtml, /Loading reservation and authoritative payment status/);

  const missingTokenHtml = renderPaymentView({ tokenMissing: true, booking: null, paymentStatus: null });
  assert.match(missingTokenHtml, /Guest payment session unavailable/);
  assert.equal(missingTokenHtml.includes("Pay Now"), false);
});

test("Public payment API client sends strictly X-Guest-Token header (never in URL or body) and rejects empty token", async () => {
  const originalFetch = globalThis.fetch;
  const requests: Array<{ url: string; method: string; headers: Headers; body: string | null }> = [];
  const guestToken = "secret-guest-token-xyz";

  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
    const reqUrl = String(input);
    const headers = new Headers(init?.headers);
    requests.push({
      url: reqUrl,
      method: init?.method ?? "GET",
      headers,
      body: typeof init?.body === "string" ? init.body : null,
    });
    if (reqUrl.endsWith("/payments/order")) {
      return jsonResponse(buildCreateOrderResponse(), 201);
    }
    if (reqUrl.endsWith("/payments/verify")) {
      const verifyBody: VerifyGuestPaymentResponse = {
        message: "Verified",
        booking_reference: "HGR-PAY77",
        booking_status: "confirmed",
        payment_status: "paid",
        late_payment_review: false,
        attempt: buildAttempt({ attempt_status: "succeeded", payment_id: 501 }),
        payment_id: 501,
      };
      return jsonResponse(verifyBody, 200);
    }
    return jsonResponse(buildPaymentStatus(), 200);
  }) as typeof fetch;

  try {
    await createPublicGuestPaymentOrder("hgr-pay77", guestToken);
    await verifyPublicGuestPayment("HGR-PAY77", guestToken, {
      razorpay_order_id: "order_Rzp001",
      razorpay_payment_id: "pay_Rzp001",
      razorpay_signature: "sig_001",
      attempt_reference: "HGR-ATT-000111222333",
    });
    await fetchPublicGuestPaymentStatus("HGR-PAY77", guestToken, { reconcile: true });

    assert.equal(requests.length, 3);
    for (const req of requests) {
      assert.equal(req.headers.get("X-Guest-Token"), guestToken);
      assert.equal(req.headers.get("Authorization"), null);
      assert.equal(req.url.includes(guestToken), false);
      assert.equal((req.body ?? "").includes(guestToken), false);
    }
    assert.match(requests[2].url, /\/public\/bookings\/HGR-PAY77\/payments\/status\?reconcile=true$/);

    await assert.rejects(
      () => fetchPublicGuestPaymentStatus("HGR-PAY77", "   "),
      (err: unknown) => err instanceof ApiError && err.code === "guest_token_required"
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Razorpay Standard Checkout script loader and modal opener enforce official script URL and server descriptor", async () => {
  resetRazorpayCheckoutLoaderCache();
  let appendedSrc = "";
  let createdOptions: RazorpayCheckoutOptions | null = null;
  let openCount = 0;

  const listeners = new Map<string, Array<() => void>>();
  const fakeScript = {
    src: "",
    async: false,
    crossOrigin: "",
    addEventListener(event: string, cb: () => void) {
      const list = listeners.get(event) ?? [];
      list.push(cb);
      listeners.set(event, list);
    },
  };
  const fakeWin: { Razorpay?: new (opts: RazorpayCheckoutOptions) => { open: () => void } } = {};
  const fakeDoc = {
    querySelector: () => null,
    createElement: () => fakeScript as unknown as HTMLScriptElement,
    head: {
      appendChild(el: HTMLScriptElement) {
        appendedSrc = el.src;
        fakeWin.Razorpay = class {
          constructor(opts: RazorpayCheckoutOptions) {
            createdOptions = opts;
          }
          open() {
            openCount += 1;
          }
        };
        for (const cb of listeners.get("load") ?? []) {
          cb();
        }
      },
    },
  } as unknown as Document;

  const ctor = await loadRazorpayCheckoutScript({
    windowObj: fakeWin as never,
    documentObj: fakeDoc,
  });
  assert.equal(appendedSrc, RAZORPAY_CHECKOUT_SCRIPT_URL);

  let verifiedFromCallback = false;
  await openRazorpayStandardCheckout({
    descriptor: buildCreateOrderResponse().checkout!,
    onSuccess: () => {
      verifiedFromCallback = true;
    },
    onDismiss: () => {},
    loadScriptFn: async () => ctor,
  });

  assert.equal(openCount, 1);
  assert.ok(createdOptions);
  assert.equal(createdOptions!.key, "rzp_test_HotelHGrand01");
  assert.equal(createdOptions!.order_id, "order_Rzp001");
  assert.equal(createdOptions!.amount, 120050);
  assert.equal(createdOptions!.currency, "INR");
  assert.equal(createdOptions!.theme?.color, "#16284C");
  assert.equal(createdOptions!.prefill?.email, "ananya@example.com");
  assert.equal(verifiedFromCallback, false);

  await assert.rejects(
    () =>
      openRazorpayStandardCheckout({
        descriptor: { ...buildCreateOrderResponse().checkout!, key_id: null },
        onSuccess: () => {},
        onDismiss: () => {},
        loadScriptFn: async () => ctor,
      }),
    /public key is missing/
  );
  resetRazorpayCheckoutLoaderCache();
});

test("Checkout success triggers server verification before paid confirmation and prevents duplicate Pay Now clicks", async () => {
  const inFlightRef = { current: false };
  let createOrderCalls = 0;
  let verifyCalls = 0;
  let verifiedPaidCalled = false;
  const phases: string[] = [];

  let capturedOnSuccess: ((p: { razorpay_payment_id: string; razorpay_order_id: string; razorpay_signature: string }) => void) | null = null;
  let releaseOpenGate: (() => void) | null = null;

  const firstRun = executeGuestPaymentCheckout({
    inFlightRef,
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    createOrderFn: async () => {
      createOrderCalls += 1;
      return buildCreateOrderResponse();
    },
    openCheckoutFn: async ({ onSuccess }) => {
      capturedOnSuccess = onSuccess;
      await new Promise<void>((resolve) => {
        releaseOpenGate = resolve;
      });
    },
    verifyPaymentFn: async (_ref, _tok, payload) => {
      verifyCalls += 1;
      assert.equal(payload.razorpay_payment_id, "pay_Success77");
      assert.equal(payload.razorpay_order_id, "order_Rzp001");
      assert.equal(payload.razorpay_signature, "sig_valid_77");
      // Before verify resolves, booking is NOT marked paid yet!
      assert.equal(verifiedPaidCalled, false);
      return {
        message: "Payment verified",
        booking_reference: "HGR-PAY77",
        booking_status: "confirmed",
        payment_status: "paid",
        late_payment_review: false,
        attempt: buildAttempt({ attempt_status: "succeeded", payment_id: 300 }),
        payment_id: 300,
      };
    },
    fetchStatusFn: async () =>
      buildPaymentStatus({
        payment_status: "paid",
        paid_amount: 1200.5,
        outstanding_balance: 0,
        latest_attempt: buildAttempt({ attempt_status: "succeeded", payment_id: 300 }),
      }),
    onPhaseChange: (p) => phases.push(p),
    onNoticeChange: () => {},
    onErrorChange: () => {},
    onStatusUpdated: () => {},
    onVerifiedPaid: () => {
      verifiedPaidCalled = true;
    },
  });

  // Duplicate concurrent Pay Now click MUST be blocked immediately without a 2nd createOrder call!
  const dupRun = await executeGuestPaymentCheckout({
    inFlightRef,
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    createOrderFn: async () => {
      createOrderCalls += 1;
      return buildCreateOrderResponse();
    },
    onPhaseChange: () => {},
    onNoticeChange: () => {},
    onErrorChange: () => {},
    onStatusUpdated: () => {},
    onVerifiedPaid: () => {},
  });
  assert.equal(dupRun, false);
  assert.equal(createOrderCalls, 1);

  releaseOpenGate!();
  await firstRun;

  // Trigger Razorpay Checkout handler callback -> must verify on backend BEFORE marking paid!
  assert.ok(capturedOnSuccess);
  capturedOnSuccess!({
    razorpay_order_id: "order_Rzp001",
    razorpay_payment_id: "pay_Success77",
    razorpay_signature: "sig_valid_77",
  });

  await new Promise((r) => setTimeout(r, 20));
  assert.equal(verifyCalls, 1);
  assert.equal(verifiedPaidCalled, true);
  assert.ok(phases.includes("creating_order"));
  assert.ok(phases.includes("checkout_open"));
  assert.ok(phases.includes("verifying"));
  assert.equal(inFlightRef.current, false);
});

test("Pending verification polls status with bounded backoff and recovers paid or remains pending safely", async () => {
  // 1) /verify times out (503 payment_reconciliation_required) -> bounded polling settles on 2nd poll
  let pollTicks = 0;
  let verifiedPaid = false;
  const phases: string[] = [];
  const inFlightRef = { current: false };

  await executeGuestPaymentCheckout({
    inFlightRef,
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    backoffScheduleMs: [1, 1, 1],
    sleepFn: async () => {},
    createOrderFn: async () => buildCreateOrderResponse(),
    openCheckoutFn: async ({ onSuccess }) => {
      onSuccess({
        razorpay_order_id: "order_Rzp001",
        razorpay_payment_id: "pay_Delayed01",
        razorpay_signature: "sig_01",
      });
    },
    verifyPaymentFn: async () => {
      throw new ApiError(503, "payment_reconciliation_required", "Gateway verification timed out.");
    },
    fetchStatusFn: async (_ref, _tok, opts) => {
      assert.equal(opts?.reconcile, true);
      pollTicks += 1;
      if (pollTicks === 1) {
        return buildPaymentStatus({
          payment_status: "unpaid",
          reconciliation_pending: true,
          latest_attempt: buildAttempt({ attempt_status: "reconciling", reconciliation_status: "pending_lookup" }),
        });
      }
      return buildPaymentStatus({
        payment_status: "paid",
        paid_amount: 1200.5,
        outstanding_balance: 0,
        latest_attempt: buildAttempt({ attempt_status: "succeeded", payment_id: 777 }),
      });
    },
    onPhaseChange: (p) => phases.push(p),
    onNoticeChange: () => {},
    onErrorChange: () => {},
    onStatusUpdated: () => {},
    onVerifiedPaid: () => {
      verifiedPaid = true;
    },
  });

  await new Promise((r) => setTimeout(r, 20));
  assert.equal(pollTicks, 2);
  assert.equal(verifiedPaid, true);
  assert.ok(phases.includes("polling"));
  assert.equal(inFlightRef.current, false);

  // 2) Bounded polling terminates cleanly as still_pending when capture never completes
  let boundedCalls = 0;
  const pollRes = await pollGuestPaymentStatusWithBackoff({
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    backoffScheduleMs: [1, 1, 1],
    sleepFn: async () => {},
    fetchStatusFn: async () => {
      boundedCalls += 1;
      return buildPaymentStatus({
        payment_status: "unpaid",
        reconciliation_pending: true,
        latest_attempt: buildAttempt({ attempt_status: "reconciling" }),
      });
    },
  });
  assert.equal(boundedCalls, 3);
  assert.equal(pollRes.outcome, "still_pending");
});

test("Modal dismissal and order-creation timeout recover via status reconciliation without creating a second order", async () => {
  // 1) Modal dismissed -> refreshes authoritative status with reconcile=true and invokes onModalDismissed
  const inFlight1 = { current: false };
  let dismissNotified = false;
  let reconciledFetch = false;
  let noticeText: string | null = null;

  await executeGuestPaymentCheckout({
    inFlightRef: inFlight1,
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    createOrderFn: async () => buildCreateOrderResponse(),
    openCheckoutFn: async ({ onDismiss }) => {
      onDismiss();
    },
    fetchStatusFn: async (_ref, _tok, opts) => {
      reconciledFetch = Boolean(opts?.reconcile);
      return buildPaymentStatus({
        latest_attempt: buildAttempt({ attempt_status: "pending" }),
      });
    },
    onPhaseChange: () => {},
    onNoticeChange: (n) => {
      noticeText = n;
    },
    onErrorChange: () => {},
    onStatusUpdated: () => {},
    onModalDismissed: () => {
      dismissNotified = true;
    },
    onVerifiedPaid: () => {
      assert.fail("Dismissed checkout must not mark paid when backend status is unpaid");
    },
  });

  await new Promise((r) => setTimeout(r, 15));
  assert.equal(dismissNotified, true);
  assert.equal(reconciledFetch, true);
  assert.match(noticeText ?? "", /closed before completion/);
  assert.equal(inFlight1.current, false);

  // 2) Order creation timeout (503 payment_reconciliation_required) checks status?reconcile=true and does NOT re-call createOrder
  const inFlight2 = { current: false };
  let orderCalls = 0;
  let statusErr: string | null = null;
  let updatedState: GuestPaymentStatusResponse | null = null;

  const ok = await executeGuestPaymentCheckout({
    inFlightRef: inFlight2,
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    createOrderFn: async () => {
      orderCalls += 1;
      throw new ApiError(503, "payment_reconciliation_required", "Timeout awaiting Razorpay.");
    },
    fetchStatusFn: async () =>
      buildPaymentStatus({
        reconciliation_pending: true,
        latest_attempt: buildAttempt({ attempt_status: "reconciling", reconciliation_status: "pending_lookup" }),
      }),
    onPhaseChange: () => {},
    onNoticeChange: () => {},
    onErrorChange: (e) => {
      statusErr = e;
    },
    onStatusUpdated: (st) => {
      updatedState = st;
    },
    onVerifiedPaid: () => {},
  });

  assert.equal(ok, false);
  assert.equal(orderCalls, 1);
  assert.ok(updatedState !== null);
  assert.match(statusErr ?? "", /Check Payment Status before trying again/);

  // 3) Refresh recovery view shows Resume Payment + Check Payment Status for pending attempt
  const refreshHtml = renderPaymentView({
    paymentStatus: buildPaymentStatus({
      latest_attempt: buildAttempt({ attempt_status: "pending", gateway_order_id: "order_Rzp001" }),
    }),
    modalDismissedAfterAttempt: true,
  });
  assert.match(refreshHtml, /Payment Processing/);
  assert.match(refreshHtml, /Check Payment Status/);
  assert.match(refreshHtml, /Resume Payment/);
});

test("Failed payment, retry policy rules, cancelled booking, and late-payment review states render accurately", () => {
  // 1) Failed payment with unconfigured retry policy blocks Retry Payment button
  const failedUnconfiguredStatus = buildPaymentStatus({
    latest_attempt: buildAttempt({
      attempt_status: "failed",
      failure_reason: "UPI collect expired",
    }),
    retry_policy: {
      configured: false,
      failed_attempts_count: 1,
      max_retry_count: null,
      retry_deadline_minutes: null,
      retry_deadline_at: null,
    },
  });
  const unconfiguredRetry = evaluateGuestRetryEligibility(failedUnconfiguredStatus);
  assert.equal(unconfiguredRetry.allowed, false);
  const failedBlockedHtml = renderPaymentView({ paymentStatus: failedUnconfiguredStatus });
  assert.match(failedBlockedHtml, /Payment Failed/);
  assert.match(failedBlockedHtml, /UPI collect expired/);
  assert.match(failedBlockedHtml, /retry deadline is not configured/);
  assert.equal(failedBlockedHtml.includes("Retry Payment"), false);

  // 2) Failed payment with configured retry limits allows Retry Payment
  const failedAllowedStatus = buildPaymentStatus({
    latest_attempt: buildAttempt({
      attempt_status: "failed",
      failure_reason: "Card declined",
    }),
    retry_policy: {
      configured: true,
      failed_attempts_count: 1,
      max_retry_count: 2,
      retry_deadline_minutes: 60,
      retry_deadline_at: "2099-01-01T00:00:00Z",
    },
  });
  assert.equal(evaluateGuestRetryEligibility(failedAllowedStatus).allowed, true);
  const failedRetryHtml = renderPaymentView({ paymentStatus: failedAllowedStatus });
  assert.match(failedRetryHtml, /Retry Payment/);
  assert.match(failedRetryHtml, /Remaining retry attempts permitted: 2/);

  // 3) Cancelled booking removes all payment actions
  const cancelledHtml = renderPaymentView({
    booking: buildBooking({ status: "cancelled", cancellation_reason: "No payment received in 30 mins" }),
    paymentStatus: buildPaymentStatus({ booking_status: "cancelled" }),
  });
  assert.match(cancelledHtml, /Booking Cancelled — Payment Unavailable/);
  assert.match(cancelledHtml, /No payment received in 30 mins/);
  assert.equal(cancelledHtml.includes("Pay Now"), false);
  assert.equal(cancelledHtml.includes("Retry Payment"), false);

  // 4) Late-payment review on Payment page blocks both Pay Now and Confirmation
  const lateHtml = renderPaymentView({
    booking: buildBooking({ status: "cancelled", late_payment_review: true }),
    paymentStatus: buildPaymentStatus({
      booking_status: "cancelled",
      late_payment_review: true,
      latest_attempt: buildAttempt({ attempt_status: "late_after_cancellation" }),
    }),
  });
  assert.match(lateHtml, /Late Payment Under Staff Investigation/);
  assert.equal(lateHtml.includes("Pay Now"), false);
  assert.equal(lateHtml.includes("View Booking Confirmation"), false);

  assert.equal(
    deriveGuestPaymentUiState(
      buildBooking({ status: "cancelled", late_payment_review: true }),
      null
    ),
    "late_payment_review"
  );
  assert.match(
    formatGuestPaymentApiError(new ApiError(503, "payment_reconciliation_required", "Busy")),
    /no duplicate order was created/
  );
});

test("Confirmation page displays confirmed & paid ONLY after backend verifies paid status", () => {
  // Unpaid online booking must NOT display confirmed & paid banner; offers Complete Payment CTA
  const unpaidHtml = renderConfirmationView({
    booking: buildBooking({
      status: "confirmed",
      booking_source: "online",
      payment_status: "unpaid",
      paid_amount: 0,
      outstanding_balance: 1200.5,
    }),
  });
  assert.match(unpaidHtml, /Payment Required to Complete Booking/);
  assert.match(unpaidHtml, /Complete Payment/);
  assert.match(unpaidHtml, /href="\/bookings\/HGR-PAY77\/payment"/);
  assert.equal(unpaidHtml.includes("Booking Confirmed &amp; Paid"), false);

  // Verified paid online booking displays confirmed & paid with category info and zero room numbers
  const confirmedHtml = renderConfirmationView({
    booking: buildBooking({
      status: "confirmed",
      payment_status: "paid",
      paid_amount: 1200.5,
      outstanding_balance: 0,
      total_amount: 1200.5,
    }),
    paymentStatus: buildPaymentStatus({
      payment_status: "paid",
      paid_amount: 1200.5,
      outstanding_balance: 0,
      latest_attempt: buildAttempt({ attempt_status: "succeeded", gateway_method: "netbanking", payment_id: 99 }),
    }),
  });
  assert.match(confirmedHtml, /Booking Confirmed &amp; Paid/);
  assert.match(confirmedHtml, /Payment: Paid/);
  assert.match(confirmedHtml, /NetBanking/);
  assert.match(confirmedHtml, /HGR-PAY77/);
  assert.match(confirmedHtml, /HotelHGrand Vanasthalipuram/);
  assert.doesNotMatch(confirmedHtml, /Room 101/);
  assert.match(confirmedHtml, /Booking Total:.*1,200\.5/);
  assert.equal(confirmedHtml.includes("Complete Payment"), false);
  assert.equal(confirmedHtml.includes("Cancel Booking"), false);
  assert.equal(getPaymentMethodLabel("netbanking"), "NetBanking");

  // Checked-in booking reflects authoritative booking status cleanly
  const checkedInHtml = renderConfirmationView({
    booking: buildBooking({
      status: "checked_in",
      actual_check_in_at: "2026-12-20T04:35:00+00:00",
    }),
  });
  assert.match(checkedInHtml, /Checked In/);

  // Cancelled booking renders cancellation state instead of confirmed banner
  const cancelledHtml = renderConfirmationView({
    booking: buildBooking({
      status: "cancelled",
      cancellation_reason: "Front-desk cancellation",
    }),
  });
  assert.match(cancelledHtml, /Booking Cancelled/);
  assert.match(cancelledHtml, /Front-desk cancellation/);
  assert.equal(cancelledHtml.includes("Booking Confirmed"), false);
  assert.equal(cancelledHtml.includes("Complete Payment"), false);

  // Payment-page status/verification UI assertions remain intact and never expose physical room numbers
  const paidPaymentHtml = renderPaymentView({
    booking: buildBooking({ status: "confirmed", payment_status: "paid", paid_amount: 1200.5, outstanding_balance: 0 }),
    paymentStatus: buildPaymentStatus({
      payment_status: "paid",
      paid_amount: 1200.5,
      outstanding_balance: 0,
      latest_attempt: buildAttempt({ attempt_status: "succeeded", gateway_method: "netbanking", payment_id: 99 }),
    }),
  });
  assert.match(paidPaymentHtml, /Payment Verified &amp; Completed/);
  assert.match(paidPaymentHtml, /Payment: Paid/);
  assert.doesNotMatch(paidPaymentHtml, /Room 101/);
});

test("Frontend routes and source files expose no gateway secrets and wire payment/confirmation journeys", () => {
  const appSource = fs.readFileSync(path.join(SRC_ROOT, "App.tsx"), "utf8");
  assert.match(appSource, /\/bookings\/:bookingReference\/payment/);
  assert.match(appSource, /\/bookings\/:bookingReference\/confirmation/);

  const categoryBookingSource = fs.readFileSync(
    path.join(SRC_ROOT, "pages/CategoryGuestBookingPage.tsx"),
    "utf8"
  );
  assert.match(categoryBookingSource, /navigate\(/);
  assert.match(categoryBookingSource, /\/payment/);

  // Ensure no Razorpay Key Secret or Webhook Secret references exist anywhere in frontend/src
  const walkSrc = (dir: string): string[] => {
    const out: string[] = [];
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        out.push(...walkSrc(full));
      } else if (entry.isFile() && /\.(ts|tsx)$/.test(entry.name)) {
        out.push(full);
      }
    }
    return out;
  };
  for (const file of walkSrc(SRC_ROOT)) {
    const text = fs.readFileSync(file, "utf8");
    assert.equal(text.includes("RAZORPAY_KEY_SECRET"), false, `Unexpected secret reference in ${file}`);
    assert.equal(text.includes("RAZORPAY_WEBHOOK_SECRET"), false, `Unexpected webhook secret in ${file}`);
  }
});

test("Stage 5B.2C.4C.1 audit: stale route booking never hides loadError or exposes Pay Now", () => {
  const errWithStaleBooking = renderPaymentView({
    loading: false,
    loadError: "Gateway or server temporary failure (503).",
    booking: buildBooking({ payment_status: "unpaid", outstanding_balance: 1200.5 }),
    paymentStatus: null,
  });
  assert.match(errWithStaleBooking, /Unable to load booking payment details/);
  assert.match(errWithStaleBooking, /Gateway or server temporary failure/);
  assert.match(errWithStaleBooking, /Try again/);
  assert.equal(errWithStaleBooking.includes("Pay Now"), false);
  assert.equal(errWithStaleBooking.includes("Payment: Payment Required"), false);

  const nullStatusWithoutError = renderPaymentView({
    loading: false,
    loadError: null,
    booking: buildBooking(),
    paymentStatus: null,
  });
  assert.match(nullStatusWithoutError, /Unable to load booking payment details/);
  assert.equal(nullStatusWithoutError.includes("Pay Now"), false);

  const loadingWithStaleRouteBooking = renderPaymentView({
    loading: true,
    loadError: null,
    booking: buildBooking(),
    paymentStatus: null,
  });
  assert.match(loadingWithStaleRouteBooking, /Loading reservation and authoritative payment status/);
  assert.equal(loadingWithStaleRouteBooking.includes("Pay Now"), false);

  const confirmationErrorWithStaleRoute = renderConfirmationView({
    loading: false,
    loadError: "Authoritative confirmation request failed.",
    booking: buildBooking({ status: "confirmed" }),
  });
  assert.match(confirmationErrorWithStaleRoute, /Unable to verify booking confirmation/);
  assert.equal(confirmationErrorWithStaleRoute.includes("Booking Confirmed"), false);
});

test("Stage 5B.2C.4C.1 audit: unresolved verification & uncaptured payments stay pending without Pay Now", async () => {
  // 1) Derive pending across refresh/direct navigation on /payment without ephemeral modalDismissedAfterAttempt
  const openPendingStatus = buildPaymentStatus({
    latest_attempt: buildAttempt({ attempt_status: "pending", gateway_order_id: "order_Rzp001" }),
    reconciliation_pending: false,
  });
  assert.equal(deriveGuestPaymentUiState(buildBooking(), openPendingStatus, "idle", false), "pending");

  // Refresh with active pending attempt on /payment blocks Pay Now and offers Check Payment Status
  const paymentPendingFromAttempt = renderPaymentView({
    booking: buildBooking({ payment_status: "unpaid" }),
    paymentStatus: openPendingStatus,
  });
  assert.match(paymentPendingFromAttempt, /Check Payment Status/);
  assert.equal(paymentPendingFromAttempt.includes("Pay Now"), false);

  // Unpaid online booking on /confirmation prompts Complete Payment instead of confirming paid stay
  const unpaidConfHtml = renderConfirmationView({
    booking: buildBooking({ status: "confirmed", payment_status: "unpaid" }),
    paymentStatus: openPendingStatus,
  });
  assert.match(unpaidConfHtml, /Payment Required to Complete Booking/);
  assert.match(unpaidConfHtml, /Complete Payment/);
  assert.equal(unpaidConfHtml.includes("Booking Confirmed &amp; Paid"), false);

  // 2) Verification timeout/uncaptured leaves verificationUnresolved=true -> NO Pay Now / NO Resume Payment even after bounded polling ends
  let unresolvedFlag: boolean | null = null;
  let noticeText: string | null = null;
  const inFlight = { current: false };
  await executeGuestPaymentCheckout({
    inFlightRef: inFlight,
    bookingReference: "HGR-PAY77",
    guestToken: "tok",
    createOrderFn: async () => buildCreateOrderResponse(),
    openCheckoutFn: async ({ onSuccess }) => {
      onSuccess({
        razorpay_order_id: "order_Rzp001",
        razorpay_payment_id: "pay_Uncaptured01",
        razorpay_signature: "sig_01",
      });
    },
    verifyPaymentFn: async () => {
      throw new ApiError(409, "payment_not_captured", "Payment not captured");
    },
    fetchStatusFn: async () =>
      buildPaymentStatus({
        reconciliation_pending: true,
        latest_attempt: buildAttempt({
          attempt_status: "reconciling",
          reconciliation_status: "pending_lookup",
          gateway_payment_id: "pay_Uncaptured01",
        }),
      }),
    backoffScheduleMs: [0, 0],
    sleepFn: async () => {},
    onPhaseChange: () => {},
    onNoticeChange: (n) => {
      noticeText = n;
    },
    onErrorChange: () => {},
    onStatusUpdated: () => {},
    onVerificationUnresolvedChange: (u) => {
      unresolvedFlag = u;
    },
    onVerifiedPaid: () => {
      throw new Error("Should not promote uncaptured payment to paid");
    },
  });

  await new Promise((r) => setTimeout(r, 15));
  assert.equal(unresolvedFlag, true);
  assert.match(noticeText ?? "", /still pending confirmation/);

  const unresolvedHtml = renderPaymentView({
    paymentStatus: buildPaymentStatus({
      reconciliation_pending: true,
      latest_attempt: buildAttempt({
        attempt_status: "reconciling",
        gateway_payment_id: "pay_Uncaptured01",
      }),
    }),
    verificationUnresolved: true,
  });
  assert.match(unresolvedHtml, /Payment Processing/);
  assert.match(unresolvedHtml, /Check Payment Status/);
  assert.equal(unresolvedHtml.includes("Pay Now"), false);
  assert.equal(unresolvedHtml.includes("Resume Payment"), false);

  // Also verify gateway_payment_id on a pending attempt blocks Resume Payment & Pay Now
  const submittedPendingHtml = renderPaymentView({
    paymentStatus: buildPaymentStatus({
      latest_attempt: buildAttempt({
        attempt_status: "pending",
        gateway_payment_id: "pay_InFlight99",
      }),
    }),
  });
  assert.match(submittedPendingHtml, /Payment Processing/);
  assert.equal(submittedPendingHtml.includes("Resume Payment"), false);
  assert.equal(submittedPendingHtml.includes("Pay Now"), false);
});

test("Stage 5B.2C.4C.1 audit: polling handles all outcomes and aborts cleanly on unmount", async () => {
  // 1) AbortController aborts polling immediately without trailing calls
  const controller = new AbortController();
  let calls = 0;
  const abortRes = await pollGuestPaymentStatusWithBackoff({
    bookingReference: "HGR-PAY77",
    guestToken: "tok",
    backoffScheduleMs: [0, 50, 50],
    signal: controller.signal,
    sleepFn: async () => {},
    fetchStatusFn: async () => {
      calls += 1;
      controller.abort();
      return buildPaymentStatus({ reconciliation_pending: true });
    },
  });
  assert.equal(calls, 1);
  assert.equal(abortRes.outcome, "aborted");

  // 2) Distinct cancelled outcome
  const cancelledRes = await pollGuestPaymentStatusWithBackoff({
    bookingReference: "HGR-PAY77",
    guestToken: "tok",
    backoffScheduleMs: [0],
    sleepFn: async () => {},
    fetchStatusFn: async () =>
      buildPaymentStatus({ booking_status: "cancelled", payment_status: "unpaid" }),
  });
  assert.equal(cancelledRes.outcome, "cancelled");

  // 3) Distinct late_payment_review outcome
  const lateRes = await pollGuestPaymentStatusWithBackoff({
    bookingReference: "HGR-PAY77",
    guestToken: "tok",
    backoffScheduleMs: [0],
    sleepFn: async () => {},
    fetchStatusFn: async () =>
      buildPaymentStatus({
        booking_status: "cancelled",
        late_payment_review: true,
        latest_attempt: buildAttempt({ attempt_status: "late_after_cancellation" }),
      }),
  });
  assert.equal(lateRes.outcome, "late_payment_review");

  // 4) Distinct error outcome on final poll failure
  const errRes = await pollGuestPaymentStatusWithBackoff({
    bookingReference: "HGR-PAY77",
    guestToken: "tok",
    backoffScheduleMs: [0],
    sleepFn: async () => {},
    fetchStatusFn: async () => {
      throw new ApiError(0, "network_error", "Network down");
    },
  });
  assert.equal(errRes.outcome, "error");
});

test("Stage 5B.2C.4C.1 audit: payment & confirmation pages enforce AbortController, sequential load, and ref-change reset", () => {
  const paySrc = fs.readFileSync(path.join(SRC_ROOT, "pages/GuestPaymentPage.tsx"), "utf8");
  assert.match(paySrc, /loadAbortRef\.current\?\.abort\(\)/);
  assert.match(paySrc, /pollAbortRef\.current\?\.abort\(\)/);
  assert.match(paySrc, /activeRequestIdRef\.current/);
  assert.match(paySrc, /}, \[bookingReference\]\);/);
  // Payment status reconcile must execute before fetching booking snapshot
  const statusIdx = paySrc.indexOf("fetchPublicGuestPaymentStatus(");
  const bookingIdx = paySrc.indexOf("fetchPublicGuestBooking(", statusIdx);
  assert.ok(statusIdx > 0 && bookingIdx > statusIdx);

  const confSrc = fs.readFileSync(path.join(SRC_ROOT, "pages/GuestConfirmationPage.tsx"), "utf8");
  assert.match(confSrc, /loadAbortRef\.current\?\.abort\(\)/);
  assert.match(confSrc, /activeRequestIdRef\.current/);
  assert.match(confSrc, /}, \[bookingReference\]\);/);
  assert.match(confSrc, /fetchPublicGuestBooking/);
  assert.match(confSrc, /fetchPublicGuestPaymentStatus/);
  assert.match(confSrc, /executeGuestConfirmationLoad/);
});

test("Stage 5B.2C.4C.2 approved retry policy: unlimited until check_in_at + 30m, server authoritative, deadline blocks retry", () => {
  // 1) Unlimited retries permitted while retry_deadline_at is in the future
  const unlimitedFailedStatus = buildPaymentStatus({
    latest_attempt: buildAttempt({
      attempt_status: "failed",
      failure_reason: "NetBanking bank timeout",
    }),
    retry_policy: {
      configured: true,
      unlimited_retries: true,
      failed_attempts_count: 4,
      max_retry_count: null,
      retry_deadline_minutes: 30,
      retry_deadline_anchor: "check_in_at",
      retry_deadline_at: "2099-01-01T10:30:00+00:00",
      allowed: true,
      reason_code: null,
      reason: null,
    },
  });
  const unlimitedCheck = evaluateGuestRetryEligibility(unlimitedFailedStatus);
  assert.equal(unlimitedCheck.allowed, true);
  assert.equal(unlimitedCheck.remainingRetries, null);

  const unlimitedRetryHtml = renderPaymentView({ paymentStatus: unlimitedFailedStatus });
  assert.match(unlimitedRetryHtml, /Retry Payment/);
  assert.match(unlimitedRetryHtml, /30 minutes after scheduled check-in/);
  assert.match(unlimitedRetryHtml, /\(IST\)/);

  // 2) Deadline expired (by client clock or backend authoritative allowed=false) removes Retry Payment & shows window expiry
  const pastDeadlineStatus = buildPaymentStatus({
    latest_attempt: buildAttempt({
      attempt_status: "failed",
      failure_reason: "UPI collect expired",
    }),
    retry_policy: {
      configured: true,
      unlimited_retries: true,
      failed_attempts_count: 1,
      max_retry_count: null,
      retry_deadline_minutes: 30,
      retry_deadline_anchor: "check_in_at",
      retry_deadline_at: "2020-01-01T10:30:00+00:00",
      allowed: false,
      reason_code: "payment_retry_deadline_exceeded",
      reason: "The online payment retry window (until 30 minutes after scheduled check-in) has expired.",
    },
  });
  const expiredCheck = evaluateGuestRetryEligibility(pastDeadlineStatus);
  assert.equal(expiredCheck.allowed, false);
  assert.match(expiredCheck.reason ?? "", /30 minutes after scheduled check-in.*expired/i);

  const expiredHtml = renderPaymentView({ paymentStatus: pastDeadlineStatus });
  assert.match(expiredHtml, /Payment Failed/);
  assert.match(expiredHtml, /retry window .* expired/i);
  assert.equal(expiredHtml.includes("Retry Payment"), false);

  // 3) Pending/reconciling unresolved attempts keep retry eligibility false & suppress Pay Now / Retry Payment
  const reconcilingWithPolicy = buildPaymentStatus({
    reconciliation_pending: true,
    latest_attempt: buildAttempt({ attempt_status: "reconciling" }),
    retry_policy: {
      configured: true,
      unlimited_retries: true,
      failed_attempts_count: 1,
      max_retry_count: null,
      retry_deadline_minutes: 30,
      retry_deadline_anchor: "check_in_at",
      retry_deadline_at: "2099-01-01T10:30:00+00:00",
      allowed: false,
      reason_code: "payment_reconciliation_required",
      reason: "An active payment attempt is still open or awaiting gateway verification.",
    },
  });
  assert.equal(evaluateGuestRetryEligibility(reconcilingWithPolicy).allowed, false);
  const recHtml = renderPaymentView({ paymentStatus: reconcilingWithPolicy });
  assert.match(recHtml, /Payment Processing/);
  assert.match(recHtml, /Check Payment Status/);
  assert.equal(recHtml.includes("Pay Now"), false);
  assert.equal(recHtml.includes("Retry Payment"), false);

  // 4) Paused Razorpay gateway shows honest unavailable message & hides Pay Now
  const pausedStatus = buildPaymentStatus({ gateway_configured: false });
  const pausedHtml = renderPaymentView({ paymentStatus: pausedStatus });
  assert.match(pausedHtml, /Online Payment Unavailable — Gateway Configuration Paused/);
  assert.match(pausedHtml, /No payment has been charged/);
  assert.equal(pausedHtml.includes("Pay Now"), false);
  assert.match(pausedHtml, /View Booking Summary/);

  // 5) Unpaid pending online booking never shows "Confirmed" on Payment page
  const pendingOnlineHtml = renderPaymentView({
    booking: buildBooking({ status: "pending", booking_source: "online", payment_status: "unpaid" }),
    paymentStatus: buildPaymentStatus({ booking_status: "pending", payment_status: "unpaid" }),
  });
  assert.match(pendingOnlineHtml, /Pending Payment/);
  assert.match(pendingOnlineHtml, /Payment: Payment Required/);
  assert.match(pendingOnlineHtml, /Pay Now/);
  assert.equal(pendingOnlineHtml.includes(">Confirmed<"), false);
});

test("Verified payment fast path synthesizes confirmation status without extra status round-trip", async () => {
  let statusFetchCalls = 0;
  let capturedVerified: GuestPaymentStatusResponse | unknown = null;
  let updatedStatus: GuestPaymentStatusResponse | null = null;
  const inFlightRef = { current: false };

  const ok = await executeGuestPaymentCheckout({
    inFlightRef,
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    createOrderFn: async () => buildCreateOrderResponse(),
    openCheckoutFn: async ({ onSuccess }) => {
      onSuccess({
        razorpay_order_id: "order_Rzp001",
        razorpay_payment_id: "pay_FastPath77",
        razorpay_signature: "sig_fast_77",
      });
    },
    verifyPaymentFn: async () => ({
      message: "Payment verified and booking settled successfully.",
      booking_reference: "HGR-PAY77",
      booking_status: "confirmed",
      payment_status: "paid",
      booking_total: 1200.5,
      paid_amount: 1200.5,
      outstanding_balance: 0,
      late_payment_review: false,
      attempt: buildAttempt({
        attempt_status: "succeeded",
        gateway_method: "upi",
        gateway_payment_id: "pay_FastPath77",
        payment_id: 301,
      }),
      payment_id: 301,
      verified_receipt: {
        receipt_reference: "HGR-RCP-HGR-PAY77-000301",
        payment_id: 301,
        booking_reference: "HGR-PAY77",
        transaction_id: "pay_FastPath77",
        payment_date: "2026-12-28T10:00:00+00:00",
        payment_date_ist: "28 Dec 2026, 03:30 PM IST",
        payment_method: "upi",
        amount_paid: 1200.5,
        currency: "INR",
        payment_status: "paid",
      },
    }),
    fetchStatusFn: async () => {
      statusFetchCalls += 1;
      return buildPaymentStatus({ payment_status: "paid" });
    },
    onPhaseChange: () => {},
    onNoticeChange: () => {},
    onErrorChange: () => {},
    onStatusUpdated: (st) => {
      updatedStatus = st;
    },
    onVerifiedPaid: (res) => {
      capturedVerified = res;
    },
  });

  await new Promise((r) => setTimeout(r, 20));
  assert.equal(ok, true);
  assert.equal(statusFetchCalls, 0);
  assert.ok(updatedStatus !== null);
  assert.equal((updatedStatus as GuestPaymentStatusResponse).verified_receipt?.transaction_id, "pay_FastPath77");
  assert.equal((capturedVerified as GuestPaymentStatusResponse).payment_status, "paid");
});

test("Razorpay checkout suppresses post-success payment.failed, reconciles on failure, and never leaves stale errors when paid", async () => {
  // 1) openRazorpayStandardCheckout ignores payment.failed once success handler has fired
  let failedCallbackCalled = 0;
  let successCallbackCalled = 0;
  const handlers: Record<string, (payload?: unknown) => void> = {};

  class MockRazorpay {
    private opts: { handler: (resp: { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }) => void };
    constructor(opts: { handler: (resp: { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }) => void }) {
      this.opts = opts;
    }
    on(event: string, cb: (payload?: unknown) => void) {
      handlers[event] = cb;
    }
    open() {
      this.opts.handler({
        razorpay_order_id: "order_Rzp001",
        razorpay_payment_id: "pay_OkGuard1",
        razorpay_signature: "sig_ok_1",
      });
      handlers["payment.failed"]?.({
        error: {
          description:
            "Payment could not be completed as the order is already paid. Please initiate the payment with a new order.",
        },
      });
    }
  }

  await openRazorpayStandardCheckout({
    descriptor: buildCreateOrderResponse().checkout!,
    loadScriptFn: async () => MockRazorpay as unknown as never,
    onSuccess: () => {
      successCallbackCalled += 1;
    },
    onDismiss: () => {
      assert.fail("onDismiss must not run after onSuccess");
    },
    onPaymentFailed: () => {
      failedCallbackCalled += 1;
    },
  });

  assert.equal(successCallbackCalled, 1);
  assert.equal(failedCallbackCalled, 0);

  // 2) executeGuestPaymentCheckout ignores late payment.failed after onSuccess (even from direct mock)
  const lateErrors: Array<string | null> = [];
  const inFlightLate = { current: false };
  await executeGuestPaymentCheckout({
    inFlightRef: inFlightLate,
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    createOrderFn: async () => buildCreateOrderResponse(),
    openCheckoutFn: async ({ onSuccess, onPaymentFailed }) => {
      onSuccess({
        razorpay_order_id: "order_Rzp001",
        razorpay_payment_id: "pay_OkGuard2",
        razorpay_signature: "sig_ok_2",
      });
      onPaymentFailed?.({
        error: {
          description:
            "Payment could not be completed as the order is already paid. Please initiate the payment with a new order.",
        },
      });
    },
    verifyPaymentFn: async () => ({
      message: "Payment verified",
      booking_reference: "HGR-PAY77",
      booking_status: "confirmed",
      payment_status: "paid",
      late_payment_review: false,
      attempt: buildAttempt({ attempt_status: "succeeded", payment_id: 401 }),
      payment_id: 401,
    }),
    fetchStatusFn: async () =>
      buildPaymentStatus({
        payment_status: "paid",
        paid_amount: 1200.5,
        outstanding_balance: 0,
        latest_attempt: buildAttempt({ attempt_status: "succeeded", payment_id: 401 }),
      }),
    onPhaseChange: () => {},
    onNoticeChange: () => {},
    onErrorChange: (err) => lateErrors.push(err),
    onStatusUpdated: () => {},
    onVerifiedPaid: () => {},
  });
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(lateErrors.some((e) => typeof e === "string" && e.includes("already paid")), false);
  assert.equal(inFlightLate.current, false);

  // 3) Already-paid resumed order triggering payment.failed reconciles with reconcile=true -> clears error & marks paid
  const reconcileErrors: Array<string | null> = [];
  const reconcileCalls: boolean[] = [];
  const phasesRec: string[] = [];
  let verifiedFromReconcile = false;
  const inFlightRec = { current: false };

  await executeGuestPaymentCheckout({
    inFlightRef: inFlightRec,
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    createOrderFn: async () => buildCreateOrderResponse({ resumed: true }),
    openCheckoutFn: async ({ onPaymentFailed, onDismiss }) => {
      onPaymentFailed?.({
        error: {
          description:
            "Payment could not be completed as the order is already paid. Please initiate the payment with a new order.",
        },
      });
      onDismiss();
    },
    fetchStatusFn: async (_ref, _tok, opts) => {
      reconcileCalls.push(Boolean(opts?.reconcile));
      return buildPaymentStatus({
        booking_status: "confirmed",
        payment_status: "paid",
        paid_amount: 1200.5,
        outstanding_balance: 0,
        latest_attempt: buildAttempt({ attempt_status: "succeeded", payment_id: 402 }),
      });
    },
    onPhaseChange: (p) => phasesRec.push(p),
    onNoticeChange: () => {},
    onErrorChange: (err) => reconcileErrors.push(err),
    onStatusUpdated: () => {},
    onVerifiedPaid: () => {
      verifiedFromReconcile = true;
    },
  });
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(reconcileCalls, [true]);
  assert.equal(verifiedFromReconcile, true);
  assert.equal(reconcileErrors.at(-1), null);
  assert.equal(reconcileErrors.some((e) => typeof e === "string" && e.includes("already paid")), false);
  assert.equal(phasesRec.at(-1), "idle");
  assert.equal(inFlightRec.current, false);

  // 4) Genuine payment failure (unpaid after reconcile=true) still surfaces error cleanly and resets phase & lock
  const genuineErrors: Array<string | null> = [];
  const genuinePhases: string[] = [];
  const genuineReconcileFlags: boolean[] = [];
  const inFlightFail = { current: false };
  let genuineVerified = false;

  await executeGuestPaymentCheckout({
    inFlightRef: inFlightFail,
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    createOrderFn: async () => buildCreateOrderResponse(),
    openCheckoutFn: async ({ onPaymentFailed }) => {
      onPaymentFailed?.({
        error: {
          description: "Card declined by issuing bank.",
        },
      });
    },
    fetchStatusFn: async (_ref, _tok, opts) => {
      genuineReconcileFlags.push(Boolean(opts?.reconcile));
      return buildPaymentStatus({
        payment_status: "unpaid",
        latest_attempt: buildAttempt({
          attempt_status: "failed",
          failure_reason: "Card declined by issuing bank.",
        }),
      });
    },
    onPhaseChange: (p) => genuinePhases.push(p),
    onNoticeChange: () => {},
    onErrorChange: (err) => genuineErrors.push(err),
    onStatusUpdated: () => {},
    onVerifiedPaid: () => {
      genuineVerified = true;
    },
  });
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(genuineReconcileFlags, [true]);
  assert.equal(genuineVerified, false);
  assert.equal(genuineErrors.at(-1), "Payment failed: Card declined by issuing bank.");
  assert.equal(genuinePhases.at(-1), "idle");
  assert.equal(inFlightFail.current, false);

  // 5) 409 booking_already_paid from /payments/order transitions to verified paid without error or Checkout popup
  const alreadyPaidErrors: Array<string | null> = [];
  let alreadyPaidCheckoutOpened = false;
  let alreadyPaidVerified = false;
  const okAlreadyPaid = await executeGuestPaymentCheckout({
    inFlightRef: { current: false },
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    createOrderFn: async () => {
      throw new ApiError(409, "booking_already_paid", "This booking has already been paid in full.");
    },
    openCheckoutFn: async () => {
      alreadyPaidCheckoutOpened = true;
    },
    fetchStatusFn: async () =>
      buildPaymentStatus({
        booking_status: "confirmed",
        payment_status: "paid",
        paid_amount: 1200.5,
        outstanding_balance: 0,
        latest_attempt: buildAttempt({ attempt_status: "succeeded", payment_id: 403 }),
      }),
    onPhaseChange: () => {},
    onNoticeChange: () => {},
    onErrorChange: (err) => alreadyPaidErrors.push(err),
    onStatusUpdated: () => {},
    onVerifiedPaid: () => {
      alreadyPaidVerified = true;
    },
  });
  assert.equal(okAlreadyPaid, true);
  assert.equal(alreadyPaidCheckoutOpened, false);
  assert.equal(alreadyPaidVerified, true);
  assert.equal(alreadyPaidErrors.some((e) => typeof e === "string"), false);

  // 6) GuestPaymentPageView hides stale actionError & retry prompts whenever booking is already paid
  const paidWithStaleErrorHtml = renderPaymentView({
    booking: buildBooking({ status: "confirmed", payment_status: "paid", paid_amount: 1200.5, outstanding_balance: 0 }),
    paymentStatus: buildPaymentStatus({
      booking_status: "confirmed",
      payment_status: "paid",
      paid_amount: 1200.5,
      outstanding_balance: 0,
      latest_attempt: buildAttempt({ attempt_status: "succeeded", payment_id: 404 }),
    }),
    actionError:
      "Payment failed: Payment could not be completed as the order is already paid. Please initiate the payment with a new order.",
  });
  assert.match(paidWithStaleErrorHtml, /Payment Verified/);
  assert.equal(paidWithStaleErrorHtml.includes("order is already paid"), false);
  assert.equal(paidWithStaleErrorHtml.includes("Retry Payment"), false);
  assert.equal(paidWithStaleErrorHtml.includes("Pay Now"), false);
});

test("Issue 1 regression: GuestPaymentPage shows loading during initial verification, retries transient GET failures safely, and gates autoStartCheckout on verified status", async () => {
  // 1) Loading with preloaded route booking renders LoadingState, NEVER "Unable to load booking payment details"
  const loadingPreloadedHtml = renderPaymentView({
    loading: true,
    loadError: null,
    booking: buildBooking({ payment_status: "unpaid" }),
    paymentStatus: null,
  });
  assert.match(loadingPreloadedHtml, /Loading reservation and authoritative payment status/);
  assert.match(loadingPreloadedHtml, /HGR-PAY77/);
  assert.equal(loadingPreloadedHtml.includes("Unable to load booking payment details"), false);

  // 2) GuestPaymentPage initializes loading=true even when matchingRouteBooking is present,
  // calls setLoading(true) unconditionally, and gates autoStartCheckout on !loading && !loadError && paymentStatus
  const paySrc = fs.readFileSync(path.join(SRC_ROOT, "pages/GuestPaymentPage.tsx"), "utf8");
  assert.match(paySrc, /const \[loading, setLoading\] = useState\(true\)/);
  assert.equal(paySrc.includes("if (!preloadedRouteBooking) {\n        setLoading(true);"), false);
  assert.equal(paySrc.includes("if (!preloadedRouteBooking) {\r\n        setLoading(true);"), false);
  assert.match(paySrc, /fetchAuthoritativeGuestPaymentStateWithRetry/);
  assert.match(paySrc, /loading \|\|\s*loadError \|\|\s*!booking \|\|\s*!paymentStatus/);

  // 3) Transient 503 + network_error on read-only status fetch recover via bounded retry
  let transientCalls = 0;
  let bookingCalls = 0;
  const slept: number[] = [];
  const recovered = await fetchAuthoritativeGuestPaymentStateWithRetry({
    bookingReference: "HGR-PAY77",
    guestToken: "tok-77",
    reconcile: false,
    preloadedBooking: buildBooking(),
    retryDelaysMs: [10, 20],
    sleepFn: async (ms) => {
      slept.push(ms);
    },
    fetchStatusFn: async () => {
      transientCalls += 1;
      if (transientCalls === 1) {
        throw new ApiError(503, "database_error", "Cold start DB busy.");
      }
      if (transientCalls === 2) {
        throw new ApiError(0, "network_error", "Temporary network timeout.");
      }
      return buildPaymentStatus({ payment_status: "unpaid" });
    },
    fetchBookingFn: async () => {
      bookingCalls += 1;
      return buildBooking();
    },
  });
  assert.equal(transientCalls, 3);
  assert.equal(bookingCalls, 0);
  assert.deepEqual(slept, [10, 20]);
  assert.equal(recovered.paymentStatus.payment_status, "unpaid");

  // 4) Non-transient 404/401 errors fail immediately with 0 retries (never hidden behind loading)
  let nonTransientCalls = 0;
  await assert.rejects(
    () =>
      fetchAuthoritativeGuestPaymentStateWithRetry({
        bookingReference: "HGR-PAY77",
        guestToken: "tok-77",
        reconcile: false,
        retryDelaysMs: [10, 20],
        sleepFn: async () => {},
        fetchStatusFn: async () => {
          nonTransientCalls += 1;
          throw new ApiError(404, "not_found", "Booking not found.");
        },
        fetchBookingFn: async () => buildBooking(),
      }),
    (err: unknown) => err instanceof ApiError && err.status === 404
  );
  assert.equal(nonTransientCalls, 1);

  // 5) AbortSignal stops retry loop immediately
  const abortController = new AbortController();
  let abortedCalls = 0;
  await assert.rejects(
    () =>
      fetchAuthoritativeGuestPaymentStateWithRetry({
        bookingReference: "HGR-PAY77",
        guestToken: "tok-77",
        reconcile: false,
        signal: abortController.signal,
        retryDelaysMs: [50, 50],
        sleepFn: async () => {
          abortController.abort();
        },
        fetchStatusFn: async () => {
          abortedCalls += 1;
          throw new ApiError(503, "database_error", "Busy");
        },
        fetchBookingFn: async () => buildBooking(),
      }),
    (err: unknown) => err instanceof DOMException && err.name === "AbortError"
  );
  assert.equal(abortedCalls, 1);
});

test("Payment processing loading animations render clearly across order creation, verification, polling, and status checks", () => {
  // 1) Creating order displays inline banner animation and spinning button without blocking popup
  const creatingHtml = renderPaymentView({ localPhase: "creating_order" });
  assert.match(creatingHtml, /payment-processing-banner/);
  assert.match(creatingHtml, /payment-processing-ring/);
  assert.match(creatingHtml, /payment-processing-bar/);
  assert.match(creatingHtml, /Preparing Secure Razorpay Checkout\.\.\./);
  assert.match(creatingHtml, /btn-spinner/);
  assert.equal(creatingHtml.includes("payment-processing-overlay"), false);

  // 2) Active checkout modal renders inline active notice without covering Razorpay modal
  const checkoutOpenHtml = renderPaymentView({ localPhase: "checkout_open" });
  assert.match(checkoutOpenHtml, /payment-processing-banner/);
  assert.match(checkoutOpenHtml, /Razorpay Checkout Active/);
  assert.equal(checkoutOpenHtml.includes("payment-processing-overlay"), false);

  // 3) Verifying payment renders full-focus animated processing overlay and progress steps
  const verifyingHtml = renderPaymentView({
    localPhase: "verifying",
    actionNotice: "Payment submitted. Verifying capture with HotelHGrand server...",
  });
  assert.match(verifyingHtml, /payment-processing-overlay/);
  assert.match(verifyingHtml, /payment-loader-orbit/);
  assert.match(verifyingHtml, /Processing Payment\.\.\./);
  assert.match(verifyingHtml, /aria-busy="true"/);
  assert.match(verifyingHtml, /Verifying payment with HotelHGrand/);
  assert.match(verifyingHtml, /HGR-PAY77/);
  assert.match(verifyingHtml, /1,200\.5/);

  // 4) Polling capture confirmation keeps the processing overlay active with capture messaging
  const pollingHtml = renderPaymentView({
    localPhase: "polling",
    verificationUnresolved: true,
    actionNotice: "Awaiting final capture confirmation from Razorpay. Do not initiate a second payment...",
  });
  assert.match(pollingHtml, /payment-processing-overlay/);
  assert.match(pollingHtml, /Confirming Payment Capture\.\.\./);
  assert.match(pollingHtml, /Waiting for Razorpay capture confirmation/);

  // 5) Manual Check Payment Status shows inline animated banner and spinning status button
  const checkingHtml = renderPaymentView({
    checkingStatus: true,
    paymentStatus: buildPaymentStatus({
      latest_attempt: buildAttempt({ attempt_status: "pending" }),
    }),
  });
  assert.match(checkingHtml, /payment-processing-banner/);
  assert.match(checkingHtml, /Checking Payment Status\.\.\./);
  assert.match(checkingHtml, /Checking Status\.\.\./);
  assert.match(checkingHtml, /btn-spinner/);
  assert.equal(checkingHtml.includes("payment-processing-overlay"), false);

  // 6) Idle unpaid and verified paid views never show processing overlay or processing banner
  const unpaidHtml = renderPaymentView();
  assert.equal(unpaidHtml.includes("payment-processing-overlay"), false);
  assert.equal(unpaidHtml.includes("payment-processing-banner"), false);
});
