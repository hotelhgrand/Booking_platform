import {
  AlertTriangle,
  ArrowLeft,
  BedDouble,
  CalendarPlus,
  CheckCircle2,
  Footprints,
  Phone,
  Printer,
  RefreshCw,
  Search,
  UserCheck,
  UserPlus,
  Wallet,
  X,
} from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState, type FormEvent } from "react";
import { ApiError } from "../../services/api.ts";
import {
  fetchStaffAvailability,
  fetchStaffCategories,
  type StaffAvailabilityParams,
} from "../../services/inventoryApi.ts";
import {
  createWalkInCustomer,
  lookupCustomerByPhone,
  searchCustomers,
  type CustomerSearchParams,
} from "../../services/operationsApi.ts";
import type {
  AcFilterValue,
  AuthUser,
  BookingType,
  CreateBookingPayload,
  CreateCustomerPayload,
  CustomerPhoneLookupResponse,
  CustomersListResponse,
  CustomerSummary,
  PaymentMethod,
  PublicAvailabilityResponse,
  PublicAvailableRoom,
  PublicBranch,
  RoomCategory,
  StaffBooking,
} from "../../types/api";
import {
  MAX_CUSTOMER_SEARCH_LENGTH,
  MAX_SPECIAL_REQUESTS_LENGTH,
  PROPERTY_TIME_ZONE,
  STAFF_BOOKING_SOURCES,
  STAFF_INITIAL_PAYMENT_METHODS,
  buildCreateStaffBookingPayload,
  evaluateStaffInitialPaymentInput,
  extractSelectableAvailableRooms,
  formatAvailableRoomEstimateSummary,
  formatBookingDateTime,
  formatCustomerDisplayEmail,
  getBookingSourceLabel,
  getBookingTypeLabel,
  getPaymentMethodLabel,
  isAvailableRoomPricedForBookingType,
  isoToPropertyDateTimeLocal,
  propertyDateTimeLocalToIsoUtc,
  validateCustomerSearchQuery,
  validateSpecialRequests,
  validateStaffAvailabilitySearchInput,
  validateWalkInCustomerInput,
  type AvailableRoomEstimateSummary,
  type CreateStaffBookingBuildResult,
  type OperationsRoleScope,
  type StaffAvailabilitySearchValidationResult,
  type StaffBookingSource,
  type StaffInitialPaymentEvaluation,
  type WalkInCustomerValidationResult,
} from "../../utils/operations.ts";
import { formatInr } from "../../utils/format.ts";
import { DEFAULT_PHONE_COUNTRY } from "../../utils/authValidation.ts";
import { Button } from "../common/Button.tsx";
import { PhoneNumberField } from "../common/PhoneNumberField.tsx";

export const STAFF_BOOKING_PENDING_DISCLOSURE =
  "New staff bookings are created in Pending status and do not collect payments automatically. Pending bookings do not block room slots until confirmed — confirm the reservation after creation to lock the slot, and collect payments separately in the Payments panel.";

export const STAFF_BOOKING_ESTIMATE_DISCLOSURE =
  "Server availability preview estimate shown. Final unit rate, duration, and total amount are calculated authoritatively on creation.";

export const STAFF_BOOKING_WALKIN_NO_PASSWORD_NOTE =
  "Walk-in guest profiles are created without a password and cannot sign in via customer password login.";

export interface StaffBookingCreateFormState {
  branchId: string;
  bookingSource: StaffBookingSource;
  bookingType: BookingType;
  checkInLocal: string;
  checkOutLocal: string;
  guestCount: string;
  categoryId: string;
  acFilter: AcFilterValue;
  selectedRoomId: number | null;
  specialRequests: string;
  confirmImmediately?: boolean;
  offlinePaymentMethod?: PaymentMethod | "";
  offlineAmountPaid?: string;
  offlinePaymentReference?: string;
  offlinePaymentNotes?: string;
}

export interface WalkInCustomerFormState {
  fullName: string;
  email: string;
  phone: string;
  phoneCountry?: string;
}

export interface StaffBookingCreateFieldErrors {
  customer?: string;
  branchId?: string;
  bookingSource?: string;
  bookingType?: string;
  checkInLocal?: string;
  checkOutLocal?: string;
  guestCount?: string;
  roomId?: string;
  specialRequests?: string;
  offlinePayment?: string;
}

export interface StaffBookingCreateEvaluation {
  resolvedBranchId: number | null;
  customerSearchError: string | null;
  walkInValidation: WalkInCustomerValidationResult;
  availabilityValidation: StaffAvailabilitySearchValidationResult;
  availabilityStale: boolean;
  availableRooms: PublicAvailableRoom[];
  selectedRoom: PublicAvailableRoom | null;
  estimateSummary: AvailableRoomEstimateSummary | null;
  specialRequestsError: string | null;
  initialPaymentEvaluation?: StaffInitialPaymentEvaluation;
  buildResult: CreateStaffBookingBuildResult;
  fieldErrors: StaffBookingCreateFieldErrors;
  isReadyToSubmit: boolean;
}

export interface StaffBookingCreateModalProps {
  isOpen: boolean;
  scope: OperationsRoleScope;
  user?: AuthUser | null;
  branches?: readonly PublicBranch[];
  categories?: readonly RoomCategory[];
  initialBookingSource?: StaffBookingSource | null;
  initialCustomer?: CustomerSummary | null;
  lockBookingSource?: boolean;
  isSubmitting?: boolean;
  serverError?: string | null;
  createdBookingReceipt?: StaffBooking | null;
  confirmingCreatedBooking?: boolean;
  availabilityInvalidationKey?: number;
  onDismissServerError?: () => void;
  onClose: () => void;
  onDoneReceipt?: () => void;
  onConfirmCreatedBooking?: (bookingId: number) => void | Promise<void>;
  onSubmit: (payload: CreateBookingPayload, idempotencyKey?: string | null) => void | Promise<void>;
  onLookupCustomerByPhone?: (
    phone: string,
    phoneCountry?: string,
    signal?: AbortSignal
  ) => Promise<CustomerPhoneLookupResponse>;
  onSearchCustomers?: (
    params?: CustomerSearchParams,
    signal?: AbortSignal
  ) => Promise<CustomersListResponse>;
  onCreateCustomer?: (payload: CreateCustomerPayload) => Promise<CustomerSummary>;
  onCheckAvailability?: (
    params: StaffAvailabilityParams,
    signal?: AbortSignal
  ) => Promise<PublicAvailabilityResponse>;
  onLoadCategories?: (branchId: number, signal?: AbortSignal) => Promise<RoomCategory[]>;
}

export interface StaffBookingCreateModalViewProps extends StaffBookingCreateModalProps {
  idPrefix?: string;
  form: StaffBookingCreateFormState;
  evaluation: StaffBookingCreateEvaluation;
  selectedCustomer: CustomerSummary | null;
  customerSearchQuery: string;
  customerResults: readonly CustomerSummary[];
  customerPaginationTotal: number | null;
  customerSearching: boolean;
  customerSearchApiError: string | null;
  walkInOpen: boolean;
  walkInForm: WalkInCustomerFormState;
  walkInShowValidation: boolean;
  walkInSubmitting: boolean;
  walkInError: string | null;
  availableCategories: readonly RoomCategory[];
  categoriesLoading: boolean;
  categoriesError: string | null;
  availabilityChecking: boolean;
  availabilityError: string | null;
  availabilityResult: PublicAvailabilityResponse | null;
  availabilityStale?: boolean;
  availabilityConflictInvalidated?: boolean;
  showValidationErrors: boolean;
  localSubmitting?: boolean;
  phoneLookupNotice?: string | null;
  bookingSourceChooserOpen?: boolean;
  onSelectBookingMode?: (source: StaffBookingSource) => void;
  onSwitchBookingMode?: () => void;
  onFieldChange: <K extends keyof StaffBookingCreateFormState>(
    field: K,
    value: StaffBookingCreateFormState[K]
  ) => void;
  onCustomerSearchQueryChange: (query: string) => void;
  onSearchCustomersTrigger: () => void;
  onSelectCustomer: (customer: CustomerSummary) => void;
  onClearCustomer: () => void;
  onToggleWalkIn: (open: boolean) => void;
  onWalkInFieldChange: <K extends keyof WalkInCustomerFormState>(
    field: K,
    value: WalkInCustomerFormState[K]
  ) => void;
  onSubmitWalkIn: () => void;
  onRefreshAvailability: () => void;
  onFormSubmit: (event: FormEvent<HTMLFormElement>) => void;
}

const HOUR_MS = 60 * 60 * 1000;
const IST_OFFSET_MS = 5.5 * HOUR_MS;

/**
 * Build default IST check-in (next whole IST hour) and check-out (+2 hours) datetime-local values.
 */
export function createDefaultStaffScheduleLocal(referenceNowMs: number = Date.now()): {
  checkInLocal: string;
  checkOutLocal: string;
} {
  const safeNow = Number.isFinite(referenceNowMs) ? referenceNowMs : Date.now();
  const nextIstHourUtcMs =
    Math.ceil((safeNow + IST_OFFSET_MS) / HOUR_MS) * HOUR_MS - IST_OFFSET_MS;
  const checkInLocal = isoToPropertyDateTimeLocal(new Date(nextIstHourUtcMs).toISOString());
  const checkOutLocal = isoToPropertyDateTimeLocal(
    new Date(nextIstHourUtcMs + 2 * HOUR_MS).toISOString()
  );
  return { checkInLocal, checkOutLocal };
}

export function createInitialWalkInFormState(): WalkInCustomerFormState {
  return {
    fullName: "",
    email: "",
    phone: "",
    phoneCountry: DEFAULT_PHONE_COUNTRY,
  };
}

export function createInitialStaffBookingCreateFormState(
  scope: OperationsRoleScope,
  branches: readonly PublicBranch[] = [],
  referenceNowMs: number = Date.now()
): StaffBookingCreateFormState {
  let defaultBranchId = "";
  if (scope.isBranchManager && scope.effectiveBranchId !== null) {
    defaultBranchId = String(scope.effectiveBranchId);
  } else if (scope.isOwner) {
    if (scope.effectiveBranchId !== null) {
      defaultBranchId = String(scope.effectiveBranchId);
    } else if (branches.length === 1) {
      defaultBranchId = String(branches[0].id);
    }
  }

  const defaultSchedule = createDefaultStaffScheduleLocal(referenceNowMs);
  return {
    branchId: defaultBranchId,
    bookingSource: "walk_in",
    bookingType: "hourly",
    checkInLocal: defaultSchedule.checkInLocal,
    checkOutLocal: defaultSchedule.checkOutLocal,
    guestCount: "1",
    categoryId: "",
    acFilter: "all",
    selectedRoomId: null,
    specialRequests: "",
    offlineAmountPaid: "0",
    offlinePaymentMethod: "cash",
    offlinePaymentReference: "",
    offlinePaymentNotes: "",
  };
}

function snapCheckOutForBookingType(
  checkInLocal: string,
  nextType: BookingType
): string | null {
  const ciIso = propertyDateTimeLocalToIsoUtc(checkInLocal);
  if (!ciIso) {
    return null;
  }
  const ciMs = Date.parse(ciIso);
  if (!Number.isFinite(ciMs)) {
    return null;
  }
  const durationHours = nextType === "full_day" ? 24 : 2;
  return isoToPropertyDateTimeLocal(new Date(ciMs + durationHours * HOUR_MS).toISOString()) || null;
}

function parseBranchIdNumber(rawBranchId: string): number | null {
  const trimmed = rawBranchId.trim();
  if (!trimmed) {
    return null;
  }
  const parsed = Number(trimmed);
  return Number.isSafeInteger(parsed) && parsed >= 1 ? parsed : null;
}

function acFilterToApiParam(acFilter: AcFilterValue): boolean | null {
  if (acFilter === "ac") {
    return true;
  }
  if (acFilter === "non_ac") {
    return false;
  }
  return null;
}

const AVAILABILITY_CRITERION_FIELDS: ReadonlySet<keyof StaffBookingCreateFormState> = new Set([
  "branchId",
  "bookingType",
  "checkInLocal",
  "checkOutLocal",
  "guestCount",
  "categoryId",
  "acFilter",
]);

/**
 * Return true only when editing `field` alters room availability search criteria.
 */
export function isAvailabilityCriterionField(field: keyof StaffBookingCreateFormState): boolean {
  return AVAILABILITY_CRITERION_FIELDS.has(field);
}

/**
 * Resolve the effective branch ID for staff booking creation without letting branch managers override scope.
 */
export function resolveEffectiveStaffBookingBranchId(
  scope: OperationsRoleScope,
  rawBranchId: string
): number | null {
  return scope.isBranchManager
    ? scope.effectiveBranchId ?? null
    : parseBranchIdNumber(rawBranchId);
}

/**
 * Canonical cache/comparison key over only the fields that affect room availability and pricing.
 */
export function buildAvailabilityCriteriaKey(params: {
  resolvedBranchId: number | null;
  bookingType: BookingType;
  checkInLocal: string;
  checkOutLocal: string;
  guestCount: string;
  categoryId: string;
  acFilter: AcFilterValue;
}): string {
  return JSON.stringify([
    params.resolvedBranchId,
    params.bookingType,
    params.checkInLocal.trim(),
    params.checkOutLocal.trim(),
    params.guestCount.trim(),
    params.categoryId.trim(),
    params.acFilter,
  ]);
}

/**
 * Pure form transition helper that invalidates selectedRoomId only when availability criteria change.
 */
export function applyStaffBookingCreateFieldChange<K extends keyof StaffBookingCreateFormState>(
  prev: StaffBookingCreateFormState,
  field: K,
  value: StaffBookingCreateFormState[K]
): { nextForm: StaffBookingCreateFormState; availabilityInvalidated: boolean } {
  if (prev[field] === value) {
    return { nextForm: prev, availabilityInvalidated: false };
  }

  const next: StaffBookingCreateFormState = { ...prev, [field]: value };
  if (field === "branchId") {
    next.categoryId = "";
    next.selectedRoomId = null;
  } else if (field === "bookingType") {
    const snapped = snapCheckOutForBookingType(prev.checkInLocal, value as BookingType);
    if (snapped) {
      next.checkOutLocal = snapped;
    }
    next.selectedRoomId = null;
  } else if (isAvailabilityCriterionField(field)) {
    next.selectedRoomId = null;
  }

  return {
    nextForm: next,
    availabilityInvalidated: isAvailabilityCriterionField(field),
  };
}

/**
 * Pure form transition helper that clears selectedRoomId after a server availability conflict
 * while preserving the entered guest selection, branch, schedule, and booking details.
 */
export function invalidateStaffBookingAvailabilitySelection(
  prev: StaffBookingCreateFormState
): StaffBookingCreateFormState {
  return prev.selectedRoomId === null ? prev : { ...prev, selectedRoomId: null };
}

/**
 * Pure validation & derivation for StaffBookingCreateModal so controller and tests share one rule set.
 */
export function evaluateStaffBookingCreateForm(params: {
  scope: OperationsRoleScope;
  form: StaffBookingCreateFormState;
  selectedCustomer: CustomerSummary | null;
  customerSearchQuery: string;
  walkInForm: WalkInCustomerFormState;
  availabilityResult: PublicAvailabilityResponse | null;
  availabilityChecking: boolean;
  availabilityError: string | null;
  availabilityStale?: boolean;
  availabilityConflictInvalidated?: boolean;
  availabilityValidation?: StaffAvailabilitySearchValidationResult;
}): StaffBookingCreateEvaluation {
  const {
    scope,
    form,
    selectedCustomer,
    customerSearchQuery,
    walkInForm,
    availabilityResult,
    availabilityChecking,
    availabilityError,
    availabilityStale = false,
    availabilityConflictInvalidated = false,
  } = params;

  const resolvedBranchId = resolveEffectiveStaffBookingBranchId(scope, form.branchId);

  const searchValidation = validateCustomerSearchQuery(customerSearchQuery);
  const walkInValidation = validateWalkInCustomerInput({
    fullName: walkInForm.fullName,
    email: walkInForm.email,
    phone: walkInForm.phone,
    phoneCountry: walkInForm.phoneCountry,
  });

  const fieldErrors: StaffBookingCreateFieldErrors = {};

  if (!selectedCustomer) {
    fieldErrors.customer =
      "Please select an existing customer or register a new customer to continue.";
  }

  if (scope.missingAssignedBranch || (!scope.isOwner && !scope.isBranchManager)) {
    fieldErrors.branchId = "Your account does not have an authorized branch scope.";
  } else if (resolvedBranchId === null) {
    fieldErrors.branchId = "Select a branch before searching available rooms.";
  }

  if (!STAFF_BOOKING_SOURCES.includes(form.bookingSource)) {
    fieldErrors.bookingSource = "Booking source must be Walk-In or Offline.";
  }

  if (form.bookingType !== "hourly" && form.bookingType !== "full_day") {
    fieldErrors.bookingType = "Booking type must be Hourly or Full-Day.";
  }

  const ciUtc = propertyDateTimeLocalToIsoUtc(form.checkInLocal);
  const coUtc = propertyDateTimeLocalToIsoUtc(form.checkOutLocal);
  if (!ciUtc) {
    fieldErrors.checkInLocal = "Enter a valid check-in date and time (Asia/Kolkata).";
  }
  if (!coUtc) {
    fieldErrors.checkOutLocal = "Enter a valid check-out date and time (Asia/Kolkata).";
  }

  const availabilityValidation =
    params.availabilityValidation ??
    validateStaffAvailabilitySearchInput({
      scope,
      branchId: resolvedBranchId,
      bookingType: form.bookingType,
      checkInLocal: form.checkInLocal,
      checkOutLocal: form.checkOutLocal,
      guestCountInput: form.guestCount,
      categoryId: form.categoryId || null,
      isAc: acFilterToApiParam(form.acFilter),
      requireBranchForOwner: true,
    });

  const effectiveAvailabilityStale = Boolean(availabilityStale);
  const effectiveAvailabilityInvalidated =
    effectiveAvailabilityStale || Boolean(availabilityConflictInvalidated);
  const availableRooms = effectiveAvailabilityInvalidated
    ? []
    : extractSelectableAvailableRooms(availabilityResult, {
        branchId: resolvedBranchId,
      });
  const selectedRoom =
    !effectiveAvailabilityInvalidated && form.selectedRoomId !== null
      ? availableRooms.find((room) => room.id === form.selectedRoomId) ?? null
      : null;

  const estimateSummary = selectedRoom
    ? formatAvailableRoomEstimateSummary(selectedRoom, form.bookingType)
    : null;

  const parsedGuestCount = Number(form.guestCount.trim());
  const effectiveMaxOccupancy = selectedRoom?.effective_max_occupancy ?? undefined;
  const effectiveMinHours = selectedRoom?.effective_min_booking_hours ?? undefined;

  if (!form.guestCount.trim() || !Number.isInteger(parsedGuestCount) || parsedGuestCount < 1) {
    fieldErrors.guestCount = "Guest count must be a whole number of at least 1.";
  } else if (effectiveMaxOccupancy !== undefined && parsedGuestCount > effectiveMaxOccupancy) {
    fieldErrors.guestCount = `Guest count cannot exceed room capacity (${effectiveMaxOccupancy} guest${effectiveMaxOccupancy === 1 ? "" : "s"}).`;
  }

  if (ciUtc && coUtc) {
    const ciMs = Date.parse(ciUtc);
    const coMs = Date.parse(coUtc);
    if (coMs <= ciMs) {
      fieldErrors.checkOutLocal = "Check-out date and time must be later than check-in.";
    } else if (form.bookingType === "hourly") {
      const diffMs = coMs - ciMs;
      if (diffMs % HOUR_MS !== 0) {
        fieldErrors.checkOutLocal = "Hourly bookings must use whole-hour durations.";
      } else if (effectiveMinHours !== undefined && diffMs / HOUR_MS < effectiveMinHours) {
        fieldErrors.checkOutLocal = `Selected room requires at least ${effectiveMinHours} hour(s).`;
      }
    } else if ((coMs - ciMs) % (24 * HOUR_MS) !== 0) {
      fieldErrors.checkOutLocal = "Full-day bookings must use whole 24-hour day increments.";
    }
  }

  if (!selectedRoom) {
    fieldErrors.roomId = availabilityConflictInvalidated
      ? "Previous availability snapshot expired after a conflict — refresh availability and select a room."
      : effectiveAvailabilityStale
        ? "Availability criteria changed — wait for updated rooms and select a room."
        : availabilityResult !== null && availableRooms.length === 0
          ? availabilityResult.unavailable_reason ||
            "No available rooms match the selected branch, filters, and dates."
          : "Select an available room for the chosen stay window.";
  } else if (!isAvailableRoomPricedForBookingType(selectedRoom, form.bookingType)) {
    fieldErrors.roomId =
      selectedRoom.pricing_error ||
      "Pricing is not configured for this room and stay option. Configure a room or category rate before creating a booking.";
  }

  const specialReqValidation = validateSpecialRequests(form.specialRequests);
  if (!specialReqValidation.valid && specialReqValidation.error) {
    fieldErrors.specialRequests = specialReqValidation.error;
  }

  const initialPaymentEvaluation = evaluateStaffInitialPaymentInput({
    rawAmount: form.offlineAmountPaid ?? "0",
    paymentMethod: form.offlinePaymentMethod || "cash",
    estimatedTotal: estimateSummary?.estimatedTotal ?? null,
    transactionReference: form.offlinePaymentReference,
    notes: form.offlinePaymentNotes,
  });
  if (!initialPaymentEvaluation.valid) {
    fieldErrors.offlinePayment =
      initialPaymentEvaluation.error ??
      initialPaymentEvaluation.methodError ??
      "Enter a valid Amount Received and Payment Method.";
  }

  const buildResult = buildCreateStaffBookingPayload({
    scope,
    userId: selectedCustomer?.id ?? null,
    branchId: resolvedBranchId,
    roomId: selectedRoom?.id ?? null,
    categoryId: selectedRoom ? undefined : form.categoryId || undefined,
    isAc: selectedRoom ? undefined : acFilterToApiParam(form.acFilter),
    bookingType: form.bookingType,
    bookingSource: form.bookingSource,
    checkInLocal: form.checkInLocal,
    checkOutLocal: form.checkOutLocal,
    guestCount: form.guestCount,
    specialRequests: form.specialRequests,
    minBookingHours: effectiveMinHours,
    maxOccupancy: effectiveMaxOccupancy,
    confirm: Boolean(initialPaymentEvaluation.initialPayment),
    initialPayment: initialPaymentEvaluation.valid ? initialPaymentEvaluation.initialPayment : null,
  });

  const isReadyToSubmit = Boolean(
    buildResult.valid &&
      buildResult.payload &&
      selectedCustomer &&
      selectedRoom &&
      estimateSummary !== null &&
      initialPaymentEvaluation.valid &&
      availabilityResult !== null &&
      !effectiveAvailabilityInvalidated &&
      !availabilityChecking &&
      !availabilityError &&
      Object.keys(fieldErrors).length === 0
  );

  return {
    resolvedBranchId,
    customerSearchError: searchValidation.valid ? null : searchValidation.error,
    walkInValidation,
    availabilityValidation,
    availabilityStale: effectiveAvailabilityInvalidated,
    availableRooms,
    selectedRoom,
    estimateSummary,
    specialRequestsError: specialReqValidation.valid ? null : specialReqValidation.error,
    initialPaymentEvaluation,
    buildResult,
    fieldErrors,
    isReadyToSubmit,
  };
}

export function StaffBookingCreateModalView({
  idPrefix = "ops-staff-create-booking",
  isOpen,
  scope,
  user = null,
  branches = [],
  isSubmitting = false,
  serverError = null,
  createdBookingReceipt = null,
  confirmingCreatedBooking = false,
  onDismissServerError,
  onClose,
  onDoneReceipt,
  onConfirmCreatedBooking,
  form,
  evaluation,
  selectedCustomer,
  customerSearchQuery,
  customerResults,
  customerPaginationTotal,
  customerSearching,
  customerSearchApiError,
  walkInOpen,
  walkInForm,
  walkInShowValidation,
  walkInSubmitting,
  walkInError,
  availableCategories,
  categoriesLoading,
  categoriesError,
  availabilityChecking,
  availabilityError,
  availabilityResult,
  availabilityConflictInvalidated = false,
  showValidationErrors,
  localSubmitting = false,
  phoneLookupNotice = null,
  bookingSourceChooserOpen = false,
  lockBookingSource = false,
  onSelectBookingMode,
  onSwitchBookingMode,
  onFieldChange,
  onCustomerSearchQueryChange,
  onSearchCustomersTrigger,
  onSelectCustomer,
  onClearCustomer,
  onToggleWalkIn,
  onWalkInFieldChange,
  onSubmitWalkIn,
  onRefreshAvailability,
  onFormSubmit,
}: StaffBookingCreateModalViewProps) {
  if (!isOpen) {
    return null;
  }

  const headingId = `${idPrefix}-heading`;
  const searchId = `${idPrefix}-customer-search`;
  const walkInNameId = `${idPrefix}-walkin-name`;
  const walkInEmailId = `${idPrefix}-walkin-email`;
  const walkInPhoneId = `${idPrefix}-walkin-phone`;
  const branchId = `${idPrefix}-branch`;
  const typeId = `${idPrefix}-type`;
  const checkInId = `${idPrefix}-check-in`;
  const checkOutId = `${idPrefix}-check-out`;
  const guestCountId = `${idPrefix}-guests`;
  const categoryId = `${idPrefix}-category`;
  const acId = `${idPrefix}-ac`;
  const specialReqId = `${idPrefix}-special-requests`;
  const amountReceivedId = `${idPrefix}-amount-received`;
  const paymentRefId = `${idPrefix}-payment-ref`;

  const isBusy = Boolean(isSubmitting) || Boolean(localSubmitting);
  const disableClose = isBusy || walkInSubmitting;
  const fieldErrors = evaluation.fieldErrors;

  const fixedBranch =
    scope.isBranchManager && evaluation.resolvedBranchId !== null
      ? branches.find((b) => b.id === evaluation.resolvedBranchId) ?? null
      : null;
  const selectedBranchObj =
    evaluation.resolvedBranchId !== null
      ? branches.find((b) => b.id === evaluation.resolvedBranchId) ?? null
      : null;

  const resolvedBranchLabel = scope.isBranchManager
    ? user?.branch
      ? `${user.branch.name} (${user.branch.code})`
      : fixedBranch
        ? `${fixedBranch.name} (${fixedBranch.code})`
        : evaluation.resolvedBranchId !== null
          ? `Branch #${evaluation.resolvedBranchId}`
          : "Missing Assigned Branch"
    : selectedBranchObj
      ? `${selectedBranchObj.name} (${selectedBranchObj.code})`
      : evaluation.resolvedBranchId !== null
        ? `Branch #${evaluation.resolvedBranchId}`
        : "Not selected";

  const showWalkInNameErr =
    (walkInShowValidation || walkInForm.fullName.length > 0) &&
    Boolean(evaluation.walkInValidation.errors.fullName);
  const showWalkInEmailErr =
    (walkInShowValidation || walkInForm.email.length > 0) &&
    Boolean(evaluation.walkInValidation.errors.email);
  const showWalkInPhoneErr =
    (walkInShowValidation || walkInForm.phone.length > 0) &&
    Boolean(evaluation.walkInValidation.errors.phone);

  const showBranchErr = showValidationErrors && Boolean(fieldErrors.branchId);
  const showCiErr = (showValidationErrors || form.checkInLocal.length > 0) && Boolean(fieldErrors.checkInLocal);
  const showCoErr = (showValidationErrors || form.checkOutLocal.length > 0) && Boolean(fieldErrors.checkOutLocal);
  const showGuestErr = (showValidationErrors || form.guestCount.length > 0) && Boolean(fieldErrors.guestCount);
  const showReqErr = Boolean(fieldErrors.specialRequests);

  const checkInIsoPreview = propertyDateTimeLocalToIsoUtc(form.checkInLocal);
  const checkOutIsoPreview = propertyDateTimeLocalToIsoUtc(form.checkOutLocal);

  if (createdBookingReceipt) {
    const receiptPaid = createdBookingReceipt.paid_amount ?? 0;
    const receiptBalance =
      createdBookingReceipt.outstanding_balance ??
      Math.max(0, createdBookingReceipt.total_amount - receiptPaid);
    return (
      <div
        className="modal-backdrop"
        role="presentation"
        onClick={(event) => {
          if (event.target === event.currentTarget) {
            (onDoneReceipt ?? onClose)();
          }
        }}
      >
        <div
          className="modal-dialog modal-dialog-md"
          role="dialog"
          aria-modal="true"
          aria-label="Printable Offline Booking Receipt"
        >
          <div className="modal-header">
            <div>
              <span className="eyebrow">Booking Created &amp; Receipt Ready</span>
              <h3 style={{ marginTop: "4px" }}>
                Reservation {createdBookingReceipt.booking_reference}
              </h3>
            </div>
            <button
              type="button"
              className="icon-btn"
              onClick={onDoneReceipt ?? onClose}
              aria-label="Close booking receipt"
            >
              <X size={18} aria-hidden="true" />
            </button>
          </div>

          <div className="modal-body">
            {serverError ? (
              <div className="avail-banner avail-banner-error" role="alert">
                <div className="override-card-top">
                  <span className="avail-banner-title">
                    <AlertTriangle size={16} aria-hidden="true" />
                    <span>{serverError}</span>
                  </span>
                  {onDismissServerError ? (
                    <button
                      type="button"
                      className="inline-link-btn"
                      onClick={onDismissServerError}
                      aria-label="Dismiss confirmation error"
                    >
                      Dismiss
                    </button>
                  ) : null}
                </div>
              </div>
            ) : null}

            <div className="avail-banner avail-banner-success" role="status">
              <div className="avail-banner-title">
                <CheckCircle2 size={16} aria-hidden="true" />
                <span>
                  {createdBookingReceipt.status === "confirmed"
                    ? "Reservation confirmed & room allocated"
                    : "Pending reservation created"}
                </span>
              </div>
              <span>
                {createdBookingReceipt.status === "confirmed"
                  ? receiptBalance > 0
                    ? `This booking now reserves the room slot. Remaining balance of ${formatInr(
                        receiptBalance
                      )} can be collected anytime in the Payments panel.`
                    : "This booking is confirmed and fully paid."
                  : "Pending holds do not block room availability or collect payments. Confirm this reservation below (or from Operations) to recheck availability and lock the room slot."}
              </span>
            </div>

            <div className="ops-mobile-meta-grid">
              <div>
                <span className="ops-cell-secondary">Booking Reference</span>
                <div className="ops-cell-primary ops-cell-mono">
                  {createdBookingReceipt.booking_reference}
                </div>
              </div>
              <div>
                <span className="ops-cell-secondary">Branch</span>
                <div className="ops-cell-primary">
                  {createdBookingReceipt.branch?.name ?? `Branch #${createdBookingReceipt.branch_id}`}
                </div>
              </div>
              <div>
                <span className="ops-cell-secondary">Guest</span>
                <div className="ops-cell-primary">
                  {createdBookingReceipt.guest?.full_name ??
                    createdBookingReceipt.customer?.full_name ??
                    "Guest"}
                </div>
                <div className="ops-cell-secondary">
                  {createdBookingReceipt.guest?.phone ?? createdBookingReceipt.customer?.phone ?? ""}
                </div>
              </div>
              <div>
                <span className="ops-cell-secondary">Room &amp; Category</span>
                <div className="ops-cell-primary">
                  {createdBookingReceipt.room?.category_name ?? "Standard"} (
                  {createdBookingReceipt.room?.is_ac === false ? "Non-AC" : "AC"}) &middot; Room{" "}
                  {createdBookingReceipt.room?.room_number ?? createdBookingReceipt.room_id}
                </div>
              </div>
              <div>
                <span className="ops-cell-secondary">Check-In (IST)</span>
                <div className="ops-cell-primary">
                  {formatBookingDateTime(createdBookingReceipt.check_in_at)}
                </div>
              </div>
              <div>
                <span className="ops-cell-secondary">Check-Out (IST)</span>
                <div className="ops-cell-primary">
                  {formatBookingDateTime(createdBookingReceipt.check_out_at)}
                </div>
              </div>
              <div>
                <span className="ops-cell-secondary">Total Booking Amount</span>
                <div className="ops-cell-primary">
                  {formatInr(createdBookingReceipt.total_amount)}
                </div>
              </div>
              <div>
                <span className="ops-cell-secondary">Paid / Remaining Balance</span>
                <div className="ops-cell-primary">
                  Paid: {formatInr(receiptPaid)} &middot; Due: {formatInr(receiptBalance)}
                </div>
                <div className="ops-cell-secondary">
                  Status:{" "}
                  <strong>
                    {receiptPaid <= 0
                      ? "Unpaid"
                      : receiptBalance <= 0
                        ? "Paid"
                        : "Partially Paid"}
                  </strong>
                </div>
              </div>
            </div>

            <div className="modal-footer">
              <Button
                type="button"
                variant="secondary"
                disabled={confirmingCreatedBooking}
                onClick={() => {
                  if (typeof window !== "undefined" && typeof window.print === "function") {
                    window.print();
                  }
                }}
              >
                <Printer size={15} aria-hidden="true" />
                Print Receipt
              </Button>
              {createdBookingReceipt.status === "pending" && onConfirmCreatedBooking ? (
                <Button
                  type="button"
                  variant="primary"
                  disabled={confirmingCreatedBooking}
                  onClick={() => onConfirmCreatedBooking(createdBookingReceipt.id)}
                >
                  <CheckCircle2 size={15} aria-hidden="true" />
                  {confirmingCreatedBooking ? "Confirming..." : "Confirm Booking Now"}
                </Button>
              ) : null}
              <Button
                type="button"
                variant={
                  createdBookingReceipt.status === "pending" && onConfirmCreatedBooking
                    ? "ghost"
                    : "primary"
                }
                disabled={confirmingCreatedBooking}
                onClick={onDoneReceipt ?? onClose}
              >
                Done
              </Button>
            </div>
          </div>
        </div>
      </div>
    );
  }

  const isWalkInSource = form.bookingSource === "walk_in";
  const bookingModeTitle = isWalkInSource ? "Walk-In Booking" : "Offline Booking";
  const bookingModeSubtitle = isWalkInSource
    ? "Customer is physically present at the hotel desk"
    : "Reservation via phone, WhatsApp, or direct contact";

  if (bookingSourceChooserOpen && !createdBookingReceipt) {
    return (
      <div
        className="modal-backdrop"
        role="presentation"
        onClick={(event) => {
          if (event.target === event.currentTarget && !disableClose) {
            onClose();
          }
        }}
      >
        <div
          className="modal-dialog modal-dialog-md"
          role="dialog"
          aria-modal="true"
          aria-labelledby={headingId}
        >
          <div className="modal-header">
            <div>
              <span className="eyebrow">Receptionist Booking</span>
              <h3 id={headingId} style={{ marginTop: "4px" }}>
                Choose Booking Type
              </h3>
            </div>
            <button
              type="button"
              className="icon-btn"
              onClick={onClose}
              disabled={disableClose}
              aria-label="Close new booking dialog"
            >
              <X size={18} aria-hidden="true" />
            </button>
          </div>

          <div className="modal-body" style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
            <p className="ops-cell-secondary" style={{ margin: 0 }}>
              Select how the guest is booking their room. Each option opens a dedicated 4-step form.
            </p>

            <div className="ops-choice-list ops-choice-list-2">
              <button
                type="button"
                className="ops-choice-card"
                data-booking-mode="walk_in"
                style={{ padding: "18px", textAlign: "left", gap: "10px" }}
                onClick={() => onSelectBookingMode?.("walk_in")}
              >
                <div className="override-card-top">
                  <span className="badge badge-gold">
                    <Footprints size={15} aria-hidden="true" />
                    <span>Walk-In</span>
                  </span>
                </div>
                <strong style={{ fontSize: "1.05rem" }}>WALK-IN BOOKING</strong>
                <span className="ops-cell-secondary">
                  Customer is physically present at the hotel reception desk.
                </span>
              </button>

              <button
                type="button"
                className="ops-choice-card"
                data-booking-mode="offline"
                style={{ padding: "18px", textAlign: "left", gap: "10px" }}
                onClick={() => onSelectBookingMode?.("offline")}
              >
                <div className="override-card-top">
                  <span className="badge badge-navy">
                    <Phone size={15} aria-hidden="true" />
                    <span>Offline</span>
                  </span>
                </div>
                <strong style={{ fontSize: "1.05rem" }}>OFFLINE BOOKING</strong>
                <span className="ops-cell-secondary">
                  Reservation via phone, WhatsApp, or direct contact.
                </span>
              </button>
            </div>
          </div>

          <div className="modal-footer">
            <Button type="button" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget && !disableClose) {
          onClose();
        }
      }}
    >
      <div
        className="modal-dialog modal-dialog-lg"
        role="dialog"
        aria-modal="true"
        aria-labelledby={headingId}
      >
        <div className="modal-header">
          <div>
            <span className="eyebrow">Front-Desk Reservation</span>
            <h3 id={headingId} style={{ marginTop: "4px" }}>
              {bookingModeTitle}
            </h3>
          </div>
          <div className="ops-inline-badges">
            {!lockBookingSource && onSwitchBookingMode ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={onSwitchBookingMode}
                disabled={disableClose}
              >
                <ArrowLeft size={14} aria-hidden="true" />
                Switch Type
              </Button>
            ) : null}
            <button
              type="button"
              className="icon-btn"
              onClick={onClose}
              disabled={disableClose}
              aria-label="Close new booking dialog"
            >
              <X size={18} aria-hidden="true" />
            </button>
          </div>
        </div>

        <form onSubmit={onFormSubmit} className="modal-body" noValidate>
          <div
            className="avail-banner"
            style={{
              border: "1px solid var(--color-border)",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "8px",
              flexWrap: "wrap",
            }}
          >
            <span className="avail-banner-title">
              {isWalkInSource ? (
                <Footprints size={16} aria-hidden="true" />
              ) : (
                <Phone size={16} aria-hidden="true" />
              )}
              <span>
                <strong>{bookingModeTitle}</strong> — {bookingModeSubtitle}
              </span>
            </span>
            <span className={`badge ${isWalkInSource ? "badge-gold" : "badge-navy"}`}>
              Locked Mode: {getBookingSourceLabel(form.bookingSource)}
            </span>
          </div>
          {serverError ? (
            <div className="avail-banner avail-banner-error" role="alert">
              <div className="override-card-top">
                <span className="avail-banner-title">
                  <AlertTriangle size={16} aria-hidden="true" />
                  <span>{serverError}</span>
                </span>
                {onDismissServerError ? (
                  <button
                    type="button"
                    className="inline-link-btn"
                    onClick={onDismissServerError}
                    aria-label="Dismiss booking creation error"
                  >
                    Dismiss
                  </button>
                ) : null}
              </div>
            </div>
          ) : null}

          {/* Step 1. Customer Details & Onboarding */}
          <section className="override-card" style={{ padding: "14px" }} aria-label="Customer details">
            <div className="override-card-top" style={{ marginBottom: "10px", flexWrap: "wrap", gap: "8px" }}>
              <span className="field-label" style={{ margin: 0 }}>
                Step 1 · Customer Profile
              </span>
              {selectedCustomer ? (
                <span className="badge badge-success">
                  <UserCheck size={13} aria-hidden="true" /> Customer Selected
                </span>
              ) : (
                <div className="ops-inline-badges" role="group" aria-label="Customer profile options">
                  <Button
                    type="button"
                    variant={!walkInOpen ? "primary" : "secondary"}
                    size="sm"
                    disabled={isBusy || walkInSubmitting}
                    aria-pressed={!walkInOpen}
                    onClick={() => onToggleWalkIn(false)}
                  >
                    <Search size={14} aria-hidden="true" />
                    Search Existing Customer
                  </Button>
                  <Button
                    type="button"
                    variant={walkInOpen ? "gold" : "secondary"}
                    size="sm"
                    disabled={isBusy || walkInSubmitting}
                    aria-pressed={walkInOpen}
                    onClick={() => onToggleWalkIn(true)}
                  >
                    <UserPlus size={14} aria-hidden="true" />
                    Register New Customer
                  </Button>
                </div>
              )}
            </div>

            {selectedCustomer ? (
              <div className="ops-choice-card ops-choice-card-selected" role="status">
                <div className="override-card-top">
                  <div>
                    <div className="ops-cell-primary">{selectedCustomer.full_name}</div>
                    <div className="ops-cell-secondary">
                      <strong>Mobile:</strong> {selectedCustomer.phone ?? "No mobile number"}
                      {formatCustomerDisplayEmail(
                        selectedCustomer.email,
                        selectedCustomer.has_real_email
                      )
                        ? ` · ${formatCustomerDisplayEmail(
                            selectedCustomer.email,
                            selectedCustomer.has_real_email
                          )}`
                        : ""}
                      {` · Customer #${selectedCustomer.id}`}
                    </div>
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={isBusy}
                    onClick={onClearCustomer}
                  >
                    Change Guest
                  </Button>
                </div>
              </div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
                {phoneLookupNotice ? (
                  <div className="avail-banner avail-banner-success" role="status">
                    <span>{phoneLookupNotice}</span>
                  </div>
                ) : null}

                {!walkInOpen ? (
                  <>
                    <div className="field-group">
                      <label htmlFor={searchId} className="field-label">
                        Search Existing Customer (name, mobile number, or email)
                      </label>
                      <div className="ops-search-row">
                        <input
                          id={searchId}
                          type="search"
                          maxLength={MAX_CUSTOMER_SEARCH_LENGTH}
                          className={`input${evaluation.customerSearchError ? " input-invalid" : ""}`}
                          placeholder="Enter guest name or 10-digit mobile number..."
                          disabled={isBusy || walkInSubmitting}
                          value={customerSearchQuery}
                          aria-invalid={Boolean(evaluation.customerSearchError)}
                          onChange={(event) => onCustomerSearchQueryChange(event.target.value)}
                        />
                        <Button
                          type="button"
                          variant="secondary"
                          size="sm"
                          disabled={isBusy || customerSearching || Boolean(evaluation.customerSearchError)}
                          onClick={onSearchCustomersTrigger}
                        >
                          <Search size={14} aria-hidden="true" />
                          {customerSearching ? "Searching..." : "Search"}
                        </Button>
                      </div>
                      {evaluation.customerSearchError ? (
                        <span className="field-error" role="alert">
                          {evaluation.customerSearchError}
                        </span>
                      ) : (
                        <span className="field-hint">
                          Search existing customers first to preserve booking history and avoid duplicate profiles.
                        </span>
                      )}
                    </div>

                    {customerSearchApiError ? (
                      <div className="avail-banner avail-banner-error" role="alert">
                        <span>{customerSearchApiError}</span>
                      </div>
                    ) : null}

                    {customerSearching ? (
                      <div className="ops-status-note">Searching active customer directory...</div>
                    ) : customerResults.length > 0 ? (
                      <div>
                        <div className="ops-cell-secondary" style={{ marginBottom: "6px" }}>
                          Showing {customerResults.length}
                          {customerPaginationTotal !== null ? ` of ${customerPaginationTotal}` : ""} active
                          guest{customerResults.length === 1 ? "" : "s"}
                        </div>
                        <div className="ops-choice-list ops-choice-list-2" role="list" aria-label="Matching customers">
                          {customerResults.map((customer) => {
                            const displayEmail = formatCustomerDisplayEmail(
                              customer.email,
                              customer.has_real_email
                            );
                            return (
                              <button
                                key={customer.id}
                                type="button"
                                role="listitem"
                                className="ops-choice-card"
                                disabled={isBusy || walkInSubmitting}
                                onClick={() => onSelectCustomer(customer)}
                              >
                                <div className="override-card-top">
                                  <span className="ops-cell-primary">{customer.full_name}</span>
                                  <span className="badge badge-neutral">Select</span>
                                </div>
                                <span className="ops-cell-secondary">
                                  <strong>{customer.phone ?? "No mobile number"}</strong>
                                  {displayEmail ? ` · ${displayEmail}` : ""}
                                </span>
                                <span className="ops-cell-secondary">Customer #{customer.id}</span>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    ) : !customerSearchApiError && customerSearchQuery.trim() ? (
                      customerSearchQuery.trim().length < 2 ? (
                        <div className="avail-banner" style={{ border: "1px solid var(--color-border)" }}>
                          <span>
                            Enter at least 2 characters (name, mobile number, or email) to search existing customers.
                          </span>
                        </div>
                      ) : (
                        <div className="avail-banner" style={{ border: "1px solid var(--color-border)" }}>
                          <div className="override-card-top" style={{ flexWrap: "wrap", gap: "8px" }}>
                            <span>
                              No existing customer found matching &ldquo;{customerSearchQuery.trim()}&rdquo;.
                            </span>
                            <Button
                              type="button"
                              variant="gold"
                              size="sm"
                              disabled={isBusy || walkInSubmitting}
                              onClick={() => onToggleWalkIn(true)}
                            >
                              <UserPlus size={14} aria-hidden="true" />
                              Register New Customer
                            </Button>
                          </div>
                        </div>
                      )
                    ) : null}
                  </>
                ) : (
                  <div
                    className="override-field-card"
                    style={{ marginTop: "4px" }}
                    role="region"
                    aria-label="Register new customer profile"
                  >
                    <div className="override-card-top">
                      <span className="field-label" style={{ margin: 0 }}>
                        Register New Customer (Passwordless)
                      </span>
                    </div>
                    <p className="field-hint">
                      {STAFF_BOOKING_WALKIN_NO_PASSWORD_NOTE} Typed details are only attached after you click
                      &ldquo;Register &amp; Select Customer&rdquo; and the server confirms creation.
                    </p>

                    {walkInError ? (
                      <div className="avail-banner avail-banner-error" role="alert">
                        <div className="override-card-top" style={{ flexWrap: "wrap", gap: "8px" }}>
                          <span>{walkInError}</span>
                          {walkInError.toLowerCase().includes("already exists") ? (
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              onClick={() => {
                                const prefersEmail =
                                  walkInError.toLowerCase().includes("email") &&
                                  walkInForm.email.trim().length >= 2;
                                const prefill = prefersEmail
                                  ? walkInForm.email.trim()
                                  : walkInForm.phone.trim();
                                if (prefill.length >= 2) {
                                  onCustomerSearchQueryChange(prefill);
                                }
                                onToggleWalkIn(false);
                              }}
                            >
                              Search Existing Customer
                            </Button>
                          ) : null}
                        </div>
                      </div>
                    ) : null}

                    <div className="form-grid-2">
                      <div className="field-group">
                        <label htmlFor={walkInNameId} className="field-label">
                          Full Name *
                        </label>
                        <input
                          id={walkInNameId}
                          type="text"
                          required
                          maxLength={120}
                          disabled={isBusy || walkInSubmitting}
                          className={`input${showWalkInNameErr ? " input-invalid" : ""}`}
                          value={walkInForm.fullName}
                          aria-invalid={showWalkInNameErr}
                          onChange={(event) => onWalkInFieldChange("fullName", event.target.value)}
                          placeholder="e.g. Vikram Mehta"
                        />
                        {showWalkInNameErr ? (
                          <span className="field-error" role="alert">
                            {evaluation.walkInValidation.errors.fullName}
                          </span>
                        ) : null}
                      </div>

                      <div className="field-group">
                        <label htmlFor={walkInPhoneId} className="field-label">
                          Mobile Number *
                        </label>
                        <PhoneNumberField
                          id={walkInPhoneId}
                          phone={walkInForm.phone}
                          phoneCountry={walkInForm.phoneCountry ?? DEFAULT_PHONE_COUNTRY}
                          disabled={isBusy || walkInSubmitting}
                          inputClassName={`input${showWalkInPhoneErr ? " input-invalid" : ""}`}
                          error={showWalkInPhoneErr ? evaluation.walkInValidation.errors.phone : undefined}
                          onPhoneChange={(val) => onWalkInFieldChange("phone", val)}
                          onCountryChange={(country) => onWalkInFieldChange("phoneCountry", country)}
                        />
                        {showWalkInPhoneErr ? (
                          <span className="field-error" role="alert">
                            {evaluation.walkInValidation.errors.phone}
                          </span>
                        ) : null}
                      </div>
                    </div>

                    <div className="field-group">
                      <label htmlFor={walkInEmailId} className="field-label">
                        Email Address (Optional)
                      </label>
                      <input
                        id={walkInEmailId}
                        type="email"
                        maxLength={255}
                        disabled={isBusy || walkInSubmitting}
                        className={`input${showWalkInEmailErr ? " input-invalid" : ""}`}
                        value={walkInForm.email}
                        aria-invalid={showWalkInEmailErr}
                        onChange={(event) => onWalkInFieldChange("email", event.target.value)}
                        placeholder="Optional: guest@example.com"
                      />
                      {showWalkInEmailErr ? (
                        <span className="field-error" role="alert">
                          {evaluation.walkInValidation.errors.email}
                        </span>
                      ) : null}
                    </div>

                    <div className="ops-inline-badges" style={{ justifyContent: "flex-end" }}>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        disabled={walkInSubmitting || isBusy}
                        onClick={() => onToggleWalkIn(false)}
                      >
                        Cancel
                      </Button>
                      <Button
                        type="button"
                        variant="gold"
                        size="sm"
                        disabled={walkInSubmitting || isBusy}
                        onClick={onSubmitWalkIn}
                      >
                        <UserPlus size={14} aria-hidden="true" />
                        {walkInSubmitting ? "Creating Guest..." : "Register & Select Customer"}
                      </Button>
                    </div>
                  </div>
                )}

                {fieldErrors.customer ? (
                  showValidationErrors ? (
                    <span className="field-error" role="alert">
                      {fieldErrors.customer}
                    </span>
                  ) : (
                    <div className="avail-banner avail-banner-warning" role="note">
                      <span>{fieldErrors.customer}</span>
                    </div>
                  )
                ) : null}
              </div>
            )}
          </section>

          {/* Step 2. Room & Booking Details */}
          <section className="override-card" style={{ padding: "14px" }} aria-label="Stay and room details">
            <span className="field-label" style={{ marginBottom: "10px", display: "block" }}>
              Step 2 · Booking &amp; Stay Details ({PROPERTY_TIME_ZONE})
            </span>

            <div className="form-grid-2">
              <div className="field-group">
                <label htmlFor={branchId} className="field-label">
                  Branch
                </label>
                {scope.isBranchManager ? (
                  <input
                    id={branchId}
                    type="text"
                    readOnly
                    className="input input-readonly"
                    value={resolvedBranchLabel}
                    aria-describedby={`${branchId}-hint`}
                  />
                ) : (
                  <select
                    id={branchId}
                    className={`select${showBranchErr ? " input-invalid" : ""}`}
                    disabled={isBusy}
                    value={form.branchId}
                    aria-invalid={showBranchErr}
                    onChange={(event) => onFieldChange("branchId", event.target.value)}
                  >
                    <option value="">Select branch...</option>
                    {branches.map((branch) => (
                      <option key={branch.id} value={String(branch.id)}>
                        {branch.name} ({branch.code} · {branch.city})
                      </option>
                    ))}
                  </select>
                )}
                {fieldErrors.branchId ? (
                  <span
                    className={showBranchErr ? "field-error" : "field-hint"}
                    role={showBranchErr ? "alert" : undefined}
                  >
                    {fieldErrors.branchId}
                  </span>
                ) : (
                  <span id={`${branchId}-hint`} className="field-hint">
                    {scope.isBranchManager
                      ? "Locked to your assigned branch (enforced by server)."
                      : "Target branch for availability and reservation."}
                  </span>
                )}
              </div>

              <div className="field-group">
                <label htmlFor={typeId} className="field-label">
                  Stay option
                </label>
                <select
                  id={typeId}
                  className="select"
                  disabled={isBusy}
                  value={form.bookingType}
                  onChange={(event) =>
                    onFieldChange("bookingType", event.target.value as BookingType)
                  }
                >
                  <option value="hourly">Hourly (whole hours)</option>
                  <option value="full_day">Full-Day (24h increments)</option>
                </select>
              </div>

              <div className="field-group">
                <label htmlFor={guestCountId} className="field-label">
                  Guests
                </label>
                <input
                  id={guestCountId}
                  type="number"
                  min={1}
                  max={evaluation.selectedRoom?.effective_max_occupancy ?? undefined}
                  step={1}
                  disabled={isBusy}
                  className={`input${showGuestErr ? " input-invalid" : ""}`}
                  value={form.guestCount}
                  aria-invalid={showGuestErr}
                  onChange={(event) => onFieldChange("guestCount", event.target.value)}
                />
                {showGuestErr ? (
                  <span className="field-error" role="alert">
                    {fieldErrors.guestCount}
                  </span>
                ) : (
                  <span className="field-hint">
                    {evaluation.selectedRoom?.effective_max_occupancy
                      ? `Selected room max occupancy: ${evaluation.selectedRoom.effective_max_occupancy} guests.`
                      : "Minimum 1 guest."}
                  </span>
                )}
              </div>

              <div className="field-group">
                <label htmlFor={checkInId} className="field-label">
                  Check-in ({PROPERTY_TIME_ZONE} IST)
                </label>
                <input
                  id={checkInId}
                  type="datetime-local"
                  disabled={isBusy}
                  className={`input${showCiErr ? " input-invalid" : ""}`}
                  value={form.checkInLocal}
                  aria-invalid={showCiErr}
                  onChange={(event) => onFieldChange("checkInLocal", event.target.value)}
                />
                {showCiErr ? (
                  <span className="field-error" role="alert">
                    {fieldErrors.checkInLocal}
                  </span>
                ) : null}
              </div>

              <div className="field-group">
                <label htmlFor={checkOutId} className="field-label">
                  Check-out ({PROPERTY_TIME_ZONE} IST)
                </label>
                <input
                  id={checkOutId}
                  type="datetime-local"
                  disabled={isBusy}
                  className={`input${showCoErr ? " input-invalid" : ""}`}
                  value={form.checkOutLocal}
                  aria-invalid={showCoErr}
                  onChange={(event) => onFieldChange("checkOutLocal", event.target.value)}
                />
                {showCoErr ? (
                  <span className="field-error" role="alert">
                    {fieldErrors.checkOutLocal}
                  </span>
                ) : null}
              </div>

              <div className="field-group" style={{ gridColumn: "1 / -1" }}>
                <span className="field-label">Quick package duration</span>
                <div className="ops-inline-badges">
                  {([1, 2, 4, 6, 12, 24] as const).map((hrs) => (
                    <button
                      key={hrs}
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={isBusy}
                      onClick={() => {
                        const ciIso = propertyDateTimeLocalToIsoUtc(form.checkInLocal);
                        if (!ciIso) return;
                        const ciMs = Date.parse(ciIso);
                        if (!Number.isFinite(ciMs)) return;
                        const nextType: BookingType = hrs === 24 ? "full_day" : "hourly";
                        const coLocal = isoToPropertyDateTimeLocal(
                          new Date(ciMs + hrs * HOUR_MS).toISOString()
                        );
                        if (nextType !== form.bookingType) {
                          onFieldChange("bookingType", nextType);
                        }
                        if (coLocal && coLocal !== form.checkOutLocal) {
                          onFieldChange("checkOutLocal", coLocal);
                        }
                      }}
                    >
                      {hrs === 24 ? "24h (Full Day)" : `${hrs}h`}
                    </button>
                  ))}
                </div>
              </div>

              <div className="field-group">
                <label htmlFor={categoryId} className="field-label">
                  Room category filter (optional)
                </label>
                <select
                  id={categoryId}
                  className="select"
                  disabled={isBusy || evaluation.resolvedBranchId === null || categoriesLoading}
                  value={form.categoryId}
                  onChange={(event) => onFieldChange("categoryId", event.target.value)}
                >
                  <option value="">All active categories</option>
                  {availableCategories.map((cat) => (
                    <option key={cat.id} value={String(cat.id)}>
                      {cat.name}
                    </option>
                  ))}
                </select>
                {categoriesError ? (
                  <span className="field-hint">{categoriesError}</span>
                ) : null}
              </div>

              <div className="field-group">
                <label htmlFor={acId} className="field-label">
                  AC preference (optional)
                </label>
                <select
                  id={acId}
                  className="select"
                  disabled={isBusy}
                  value={form.acFilter}
                  onChange={(event) => onFieldChange("acFilter", event.target.value as AcFilterValue)}
                >
                  <option value="all">All rooms (AC &amp; Non-AC)</option>
                  <option value="ac">AC only</option>
                  <option value="non_ac">Non-AC only</option>
                </select>
              </div>
            </div>
          </section>

          {/* Step 3. Select Available Room & Server Estimates */}
          <section className="override-card" style={{ padding: "14px" }} aria-label="Available rooms">
            <div className="override-card-top" style={{ marginBottom: "10px" }}>
              <span className="avail-banner-title">
                <BedDouble size={16} aria-hidden="true" />
                <span>Step 3 · Select Available Room</span>
              </span>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={isBusy || availabilityChecking || !evaluation.availabilityValidation.valid}
                onClick={onRefreshAvailability}
              >
                <RefreshCw size={14} aria-hidden="true" />
                {availabilityChecking ? "Checking..." : "Refresh Availability"}
              </Button>
            </div>

            {!evaluation.availabilityValidation.valid ? (
              <div className="avail-banner" style={{ border: "1px solid var(--color-border)" }}>
                <span>
                  {evaluation.availabilityValidation.error ??
                    "Choose a branch and valid stay window to check room availability."}
                </span>
              </div>
            ) : availabilityChecking ? (
              <div className="avail-banner" style={{ border: "1px solid var(--color-border)" }}>
                <span>Loading available rooms and server rate estimates...</span>
              </div>
            ) : availabilityError ? (
              <div className="avail-banner avail-banner-error" role="alert">
                <div className="override-card-top">
                  <span>{availabilityError}</span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={onRefreshAvailability}
                  >
                    Retry
                  </Button>
                </div>
              </div>
            ) : availabilityConflictInvalidated ? (
              <div className="avail-banner avail-banner-warning" role="status">
                <span>
                  Previous room availability was invalidated after a reservation conflict. Entered
                  guest and stay details are preserved — click &ldquo;Refresh Availability&rdquo; or
                  update stay criteria to load fresh rooms before retrying.
                </span>
              </div>
            ) : evaluation.availabilityStale ? (
              <div className="avail-banner avail-banner-warning" role="status">
                <span>
                  Stay criteria changed — checking updated room availability and server pricing. Outdated
                  room options and estimates have been cleared.
                </span>
              </div>
            ) : availabilityResult === null ? (
              <div className="avail-banner" style={{ border: "1px solid var(--color-border)" }}>
                <span>
                  Availability will update automatically for your selected criteria, or click &ldquo;Refresh
                  Availability&rdquo; to inspect bookable rooms now.
                </span>
              </div>
            ) : evaluation.availableRooms.length === 0 ? (
              <div className="avail-banner avail-banner-warning" role="status">
                <span>
                  {availabilityResult.unavailable_reason ||
                    "No bookable rooms are available for the selected branch, filters, and dates. Rooms in cleaning, maintenance, or out-of-service operational statuses and overlapping confirmed or checked-in stays are excluded."}
                </span>
              </div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                <div className="ops-cell-secondary">
                  {evaluation.availableRooms.length} bookable room
                  {evaluation.availableRooms.length === 1 ? "" : "s"} returned by server availability
                </div>

                <div className="ops-choice-list ops-choice-list-2" role="list" aria-label="Available rooms">
                  {evaluation.availableRooms.map((room) => {
                    const isSelected = evaluation.selectedRoom?.id === room.id;
                    const summary = formatAvailableRoomEstimateSummary(room, form.bookingType);
                    const hasConfiguredPrice = isAvailableRoomPricedForBookingType(
                      room,
                      form.bookingType
                    );
                    return (
                      <button
                        key={room.id}
                        type="button"
                        role="listitem"
                        aria-pressed={isSelected}
                        disabled={isBusy}
                        className={`ops-choice-card${isSelected ? " ops-choice-card-selected" : ""}`}
                        onClick={() => onFieldChange("selectedRoomId", room.id)}
                      >
                        <div className="override-card-top">
                          <span className="ops-cell-primary">
                            Room {room.room_number}
                            {room.category?.name ? ` · ${room.category.name}` : ""}
                          </span>
                          <span
                            className={`badge ${
                              isSelected
                                ? hasConfiguredPrice
                                  ? "badge-gold"
                                  : "badge-warning"
                                : hasConfiguredPrice
                                  ? "badge-success"
                                  : "badge-neutral"
                            }`}
                          >
                            {isSelected
                              ? hasConfiguredPrice
                                ? "Selected"
                                : "Selected · Unpriced"
                              : hasConfiguredPrice
                                ? summary?.estimatedTotalFormatted ?? "Available"
                                : "Price not configured"}
                          </span>
                        </div>
                        <div className="ops-cell-secondary">
                          {room.floor !== null ? `Floor ${room.floor} · ` : ""}
                          {room.is_ac ? "AC" : "Non-AC"}
                          {room.effective_max_occupancy
                            ? ` · Max ${room.effective_max_occupancy} guests`
                            : ""}
                          {form.bookingType === "hourly" && room.effective_min_booking_hours
                            ? ` · Min ${room.effective_min_booking_hours}h`
                            : ""}
                        </div>
                        {!hasConfiguredPrice ? (
                          <div className="ops-cell-secondary" style={{ color: "var(--color-danger, #C0392B)" }}>
                            {room.pricing_error || "Price not configured — booking disabled until rate is set"}
                          </div>
                        ) : summary ? (
                          <div className="ops-cell-secondary">
                            Estimate: <strong>{summary.estimatedTotalFormatted}</strong> (
                            {summary.durationLabel} · {summary.unitRateFormatted})
                            {room.extra_person_fee_total && room.extra_person_fee_total > 0
                              ? ` · incl. ${formatInr(room.extra_person_fee_total)} extra guest fee`
                              : ""}
                            {room.applied_offer ? ` · ${room.applied_offer}` : ""}
                          </div>
                        ) : null}
                      </button>
                    );
                  })}
                </div>

                <span className="field-hint">{STAFF_BOOKING_ESTIMATE_DISCLOSURE}</span>
              </div>
            )}

            {fieldErrors.roomId &&
            !availabilityChecking &&
            !availabilityError &&
            (evaluation.availabilityStale ||
              availabilityConflictInvalidated ||
              (availabilityResult !== null && evaluation.availableRooms.length > 0)) ? (
              <span
                className={showValidationErrors ? "field-error" : "field-hint"}
                role={showValidationErrors ? "alert" : undefined}
                style={{ marginTop: "6px" }}
              >
                {fieldErrors.roomId}
              </span>
            ) : null}
          </section>

          {/* 4. Special Requests */}
          <div className="field-group">
            <div className="override-card-top">
              <label htmlFor={specialReqId} className="field-label" style={{ margin: 0 }}>
                Special requests (optional)
              </label>
              <span className="field-hint">
                {form.specialRequests.length}/{MAX_SPECIAL_REQUESTS_LENGTH}
              </span>
            </div>
            <textarea
              id={specialReqId}
              className={`textarea${showReqErr ? " input-invalid" : ""}`}
              rows={2}
              maxLength={MAX_SPECIAL_REQUESTS_LENGTH}
              disabled={isBusy}
              value={form.specialRequests}
              aria-invalid={showReqErr}
              aria-describedby={showReqErr ? `${specialReqId}-error` : `${specialReqId}-hint`}
              placeholder="Optional room notes or guest preferences..."
              onChange={(event) => onFieldChange("specialRequests", event.target.value)}
            />
            {showReqErr ? (
              <span id={`${specialReqId}-error`} className="field-error" role="alert">
                {fieldErrors.specialRequests}
              </span>
            ) : (
              <span id={`${specialReqId}-hint`} className="field-hint">
                Maximum {MAX_SPECIAL_REQUESTS_LENGTH} characters. Whitespace-only input is omitted.
              </span>
            )}
          </div>

          {/* Step 4. Payment Details & Amount Received */}
          {(() => {
            const paymentEval =
              evaluation.initialPaymentEvaluation ??
              evaluateStaffInitialPaymentInput({
                rawAmount: form.offlineAmountPaid ?? "0",
                paymentMethod: form.offlinePaymentMethod || "cash",
                estimatedTotal: evaluation.estimateSummary?.estimatedTotal ?? null,
                transactionReference: form.offlinePaymentReference,
                notes: form.offlinePaymentNotes,
              });
            const calculatedTotal = evaluation.estimateSummary?.estimatedTotal ?? null;
            const activeMethod: PaymentMethod =
              form.offlinePaymentMethod &&
              STAFF_INITIAL_PAYMENT_METHODS.includes(form.offlinePaymentMethod)
                ? form.offlinePaymentMethod
                : "cash";
            const paymentBadgeClass =
              paymentEval.paymentStatus === "paid"
                ? "badge-success"
                : paymentEval.paymentStatus === "partially_paid"
                  ? "badge-gold"
                  : "badge-warning";
            const hasPaymentFieldErr = Boolean(
              paymentEval.error && ((form.offlineAmountPaid ?? "") !== "" || showValidationErrors)
            );

            return (
              <>
                <section
                  className="override-card"
                  style={{ padding: "14px", display: "flex", flexDirection: "column", gap: "12px" }}
                  aria-label="Payment details"
                >
                  <div className="override-card-top" style={{ flexWrap: "wrap", gap: "8px" }}>
                    <span className="avail-banner-title">
                      <Wallet size={16} aria-hidden="true" />
                      <span>Step 4 · Payment Details</span>
                    </span>
                    <span className={`badge ${paymentBadgeClass}`}>
                      Payment Status: {paymentEval.paymentStatusLabel}
                    </span>
                  </div>

                  {calculatedTotal !== null && evaluation.estimateSummary ? (
                    <>
                      <div
                        className="avail-banner"
                        style={{
                          border: "1px solid var(--color-border)",
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          flexWrap: "wrap",
                          gap: "8px",
                          margin: 0,
                        }}
                      >
                        <span>Total Booking Amount</span>
                        <strong style={{ fontSize: "1.15rem" }}>
                          {evaluation.estimateSummary.estimatedTotalFormatted}
                        </strong>
                      </div>

                      <div className="form-grid-2">
                        <div className="field-group">
                          <label htmlFor={amountReceivedId} className="field-label">
                            Amount Received (₹)
                          </label>
                          <input
                            id={amountReceivedId}
                            type="number"
                            min={0}
                            max={calculatedTotal}
                            step="0.01"
                            disabled={isBusy}
                            className={`input${hasPaymentFieldErr ? " input-invalid" : ""}`}
                            value={form.offlineAmountPaid ?? "0"}
                            aria-invalid={hasPaymentFieldErr}
                            onChange={(event) =>
                              onFieldChange("offlineAmountPaid", event.target.value)
                            }
                            placeholder="0"
                          />
                          <div className="ops-inline-badges" style={{ marginTop: "6px" }}>
                            <Button
                              type="button"
                              variant={paymentEval.amountPaid === 0 ? "primary" : "ghost"}
                              size="sm"
                              disabled={isBusy}
                              onClick={() => onFieldChange("offlineAmountPaid", "0")}
                            >
                              Unpaid (0)
                            </Button>
                            <Button
                              type="button"
                              variant={
                                paymentEval.amountPaid === calculatedTotal ? "gold" : "secondary"
                              }
                              size="sm"
                              disabled={isBusy}
                              onClick={() =>
                                onFieldChange("offlineAmountPaid", String(calculatedTotal))
                              }
                            >
                              Full ({evaluation.estimateSummary.estimatedTotalFormatted})
                            </Button>
                          </div>
                          {hasPaymentFieldErr ? (
                            <span className="field-error" role="alert">
                              {paymentEval.error}
                            </span>
                          ) : (
                            <span className="field-hint">
                              Enter 0 for unpaid, partial advance, or full amount.
                            </span>
                          )}
                        </div>

                        <div className="field-group">
                          <span className="field-label">Payment Method</span>
                          <div
                            className="ops-inline-badges"
                            role="group"
                            aria-label="Payment method"
                            style={{ flexWrap: "wrap", gap: "6px" }}
                          >
                            {STAFF_INITIAL_PAYMENT_METHODS.map((methodOption) => {
                              const isSelected = activeMethod === methodOption;
                              return (
                                <Button
                                  key={methodOption}
                                  type="button"
                                  variant={isSelected ? "primary" : "secondary"}
                                  size="sm"
                                  aria-pressed={isSelected}
                                  disabled={isBusy}
                                  onClick={() =>
                                    onFieldChange("offlinePaymentMethod", methodOption)
                                  }
                                >
                                  {getPaymentMethodLabel(methodOption)}
                                </Button>
                              );
                            })}
                          </div>
                          {paymentEval.methodError ? (
                            <span className="field-error" role="alert">
                              {paymentEval.methodError}
                            </span>
                          ) : (
                            <span className="field-hint">
                              {paymentEval.amountPaid > 0
                                ? `Recording via ${getPaymentMethodLabel(activeMethod)}`
                                : "Select method if collecting payment now."}
                            </span>
                          )}
                        </div>
                      </div>

                      {paymentEval.amountPaid > 0 ? (
                        <div className="field-group">
                          <label htmlFor={paymentRefId} className="field-label">
                            Transaction / Receipt Reference (Optional)
                          </label>
                          <input
                            id={paymentRefId}
                            type="text"
                            maxLength={100}
                            disabled={isBusy}
                            className="input"
                            value={form.offlinePaymentReference ?? ""}
                            onChange={(event) =>
                              onFieldChange("offlinePaymentReference", event.target.value)
                            }
                            placeholder="e.g. UPI Ref, POS Slip, or Cash Receipt No."
                          />
                        </div>
                      ) : null}

                      <div className="ops-mobile-meta-grid">
                        <div>
                          <span className="ops-cell-secondary">Amount Received</span>
                          <div className="ops-cell-primary">
                            {formatInr(paymentEval.amountPaid)}
                          </div>
                        </div>
                        <div>
                          <span className="ops-cell-secondary">Balance Remaining</span>
                          <div className="ops-cell-primary">
                            {paymentEval.balanceRemaining !== null
                              ? formatInr(paymentEval.balanceRemaining)
                              : "—"}
                          </div>
                        </div>
                        <div>
                          <span className="ops-cell-secondary">Payment Status</span>
                          <div className="ops-cell-primary">{paymentEval.paymentStatusLabel}</div>
                        </div>
                      </div>
                    </>
                  ) : (
                    <p className="ops-cell-secondary" style={{ margin: 0 }}>
                      Select a priced room and stay dates above to enter{" "}
                      <strong>Amount Received (₹)</strong> and view remaining balance.
                    </p>
                  )}
                </section>

                {/* Reservation Summary */}
                <section className="override-card" style={{ padding: "14px" }} aria-label="Booking summary">
                  <div className="override-card-top" style={{ marginBottom: "8px" }}>
                    <span className="field-label" style={{ margin: 0 }}>
                      Reservation Summary
                    </span>
                    <span className="badge badge-gold">
                      {paymentEval.amountPaid > 0
                        ? `Confirmed · ${paymentEval.paymentStatusLabel}`
                        : "Initial Status: Pending"}
                    </span>
                  </div>

                  <div className="ops-mobile-meta-grid">
                    <div>
                      <span className="ops-cell-secondary">Customer</span>
                      <div className="ops-cell-primary">
                        {selectedCustomer
                          ? `${selectedCustomer.full_name}${
                              selectedCustomer.phone ? ` · ${selectedCustomer.phone}` : ""
                            } (#${selectedCustomer.id})`
                          : "Not selected"}
                      </div>
                    </div>
                    <div>
                      <span className="ops-cell-secondary">Branch</span>
                      <div className="ops-cell-primary">{resolvedBranchLabel}</div>
                    </div>
                    <div>
                      <span className="ops-cell-secondary">Selected Room</span>
                      <div className="ops-cell-primary">
                        {evaluation.selectedRoom
                          ? `Room ${evaluation.selectedRoom.room_number}${
                              evaluation.selectedRoom.category?.name
                                ? ` · ${evaluation.selectedRoom.category.name}`
                                : ""
                            }`
                          : "Not selected"}
                      </div>
                    </div>
                    <div>
                      <span className="ops-cell-secondary">Source &amp; Option</span>
                      <div className="ops-cell-primary">
                        {getBookingSourceLabel(form.bookingSource)} ·{" "}
                        {getBookingTypeLabel(form.bookingType)} ({form.guestCount || "1"} guest
                        {form.guestCount === "1" ? "" : "s"})
                      </div>
                    </div>
                    <div>
                      <span className="ops-cell-secondary">Check-in &amp; Check-out (IST)</span>
                      <div className="ops-cell-primary">
                        {checkInIsoPreview && checkOutIsoPreview
                          ? `${formatBookingDateTime(checkInIsoPreview)} → ${formatBookingDateTime(checkOutIsoPreview)}`
                          : "Invalid schedule"}
                      </div>
                    </div>
                    <div>
                      <span className="ops-cell-secondary">Server Estimated Amount</span>
                      <div className="ops-cell-primary">
                        {evaluation.selectedRoom &&
                        !isAvailableRoomPricedForBookingType(evaluation.selectedRoom, form.bookingType)
                          ? evaluation.selectedRoom.pricing_error || "Price not configured"
                          : evaluation.estimateSummary
                            ? `${evaluation.estimateSummary.estimatedTotalFormatted} (${evaluation.estimateSummary.durationLabel})`
                            : evaluation.selectedRoom
                              ? "Check availability for estimate"
                              : "Select room for estimate"}
                      </div>
                    </div>
                  </div>

                  {form.specialRequests.trim() ? (
                    <div style={{ marginTop: "8px", fontSize: "0.875rem" }}>
                      <span className="ops-cell-secondary">Special Requests: </span>
                      <span>{form.specialRequests.trim()}</span>
                    </div>
                  ) : null}
                </section>
              </>
            );
          })()}

          {(() => {
            const paymentEval =
              evaluation.initialPaymentEvaluation ??
              evaluateStaffInitialPaymentInput({
                rawAmount: form.offlineAmountPaid ?? "0",
                paymentMethod: form.offlinePaymentMethod || "cash",
                estimatedTotal: evaluation.estimateSummary?.estimatedTotal ?? null,
                transactionReference: form.offlinePaymentReference,
                notes: form.offlinePaymentNotes,
              });
            return paymentEval.amountPaid === 0 ? (
              <div className="avail-banner avail-banner-warning" role="note">
                <div className="avail-banner-title">
                  <CheckCircle2 size={16} aria-hidden="true" />
                  <span>Unpaid Reservation Rules</span>
                </div>
                <span>{STAFF_BOOKING_PENDING_DISCLOSURE}</span>
              </div>
            ) : null;
          })()}

          {!evaluation.isReadyToSubmit && !isBusy ? (
            <div
              className={`avail-banner ${fieldErrors.customer || fieldErrors.offlinePayment ? "avail-banner-warning" : ""}`}
              style={
                !fieldErrors.customer && !fieldErrors.offlinePayment
                  ? { border: "1px solid var(--color-border)" }
                  : undefined
              }
              role="note"
            >
              {fieldErrors.customer ? (
                <div style={{ fontWeight: 600, marginBottom: "4px" }}>{fieldErrors.customer}</div>
              ) : null}
              {[
                fieldErrors.branchId ? "Branch" : null,
                fieldErrors.roomId
                  ? evaluation.selectedRoom &&
                    !isAvailableRoomPricedForBookingType(evaluation.selectedRoom, form.bookingType)
                    ? "Configured room rate (adjust stay duration or room option)"
                    : "Available room"
                  : null,
                fieldErrors.offlinePayment ? "Valid Amount Received" : null,
                fieldErrors.checkInLocal || fieldErrors.checkOutLocal ? "Valid IST schedule" : null,
                fieldErrors.guestCount ? "Valid guest count" : null,
                fieldErrors.specialRequests ? "Valid special requests" : null,
                availabilityChecking ? "Availability check in progress" : null,
              ].filter((item): item is string => Boolean(item)).length > 0 ? (
                <div className="field-hint" style={{ margin: 0 }}>
                  Required before creating:{" "}
                  {[
                    fieldErrors.branchId ? "Branch" : null,
                    fieldErrors.roomId
                      ? evaluation.selectedRoom &&
                        !isAvailableRoomPricedForBookingType(evaluation.selectedRoom, form.bookingType)
                        ? "Configured room rate (adjust stay duration or room option)"
                        : "Available room"
                      : null,
                    fieldErrors.offlinePayment ? "Valid Amount Received" : null,
                    fieldErrors.checkInLocal || fieldErrors.checkOutLocal ? "Valid IST schedule" : null,
                    fieldErrors.guestCount ? "Valid guest count" : null,
                    fieldErrors.specialRequests ? "Valid special requests" : null,
                    availabilityChecking ? "Availability check in progress" : null,
                  ]
                    .filter((item): item is string => Boolean(item))
                    .join(" · ")}
                </div>
              ) : null}
            </div>
          ) : null}

          <div className="modal-footer">
            <Button type="button" variant="ghost" onClick={onClose} disabled={disableClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={isBusy || !evaluation.isReadyToSubmit}>
              <CalendarPlus size={16} aria-hidden="true" />
              {isBusy
                ? "Creating Booking..."
                : isWalkInSource
                  ? "Confirm Walk-In Booking"
                  : "Confirm Offline Booking"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}

export function StaffBookingCreateModal(props: StaffBookingCreateModalProps) {
  const {
    isOpen,
    scope,
    branches = [],
    categories: providedCategories,
    initialBookingSource = null,
    initialCustomer = null,
    lockBookingSource,
    isSubmitting = false,
    availabilityInvalidationKey = 0,
    onDismissServerError,
    onClose,
    onSubmit,
    onSearchCustomers = searchCustomers,
    onCreateCustomer = createWalkInCustomer,
    onLookupCustomerByPhone = lookupCustomerByPhone,
    onCheckAvailability = fetchStaffAvailability,
    onLoadCategories,
  } = props;

  const idPrefix = useId();
  const [form, setForm] = useState<StaffBookingCreateFormState>(() =>
    createInitialStaffBookingCreateFormState(scope, branches)
  );
  const [selectedCustomer, setSelectedCustomer] = useState<CustomerSummary | null>(null);
  const [phoneLookupNotice, setPhoneLookupNotice] = useState<string | null>(null);
  const [customerSearchQuery, setCustomerSearchQuery] = useState<string>("");
  const [customerResults, setCustomerResults] = useState<CustomerSummary[]>([]);
  const [customerPaginationTotal, setCustomerPaginationTotal] = useState<number | null>(null);
  const [customerSearching, setCustomerSearching] = useState<boolean>(false);
  const [customerSearchApiError, setCustomerSearchApiError] = useState<string | null>(null);

  const [walkInOpen, setWalkInOpen] = useState<boolean>(false);
  const [walkInForm, setWalkInForm] = useState<WalkInCustomerFormState>(() =>
    createInitialWalkInFormState()
  );
  const [walkInShowValidation, setWalkInShowValidation] = useState<boolean>(false);
  const [walkInSubmitting, setWalkInSubmitting] = useState<boolean>(false);
  const [walkInError, setWalkInError] = useState<string | null>(null);

  const [fetchedCategories, setFetchedCategories] = useState<RoomCategory[]>([]);
  const [categoriesLoading, setCategoriesLoading] = useState<boolean>(false);
  const [categoriesError, setCategoriesError] = useState<string | null>(null);

  const [availabilityChecking, setAvailabilityChecking] = useState<boolean>(false);
  const [availabilityError, setAvailabilityError] = useState<string | null>(null);
  const [availabilityConflictInvalidated, setAvailabilityConflictInvalidated] =
    useState<boolean>(false);
  const [availabilitySnapshot, setAvailabilitySnapshot] = useState<{
    criteriaKey: string;
    response: PublicAvailabilityResponse;
  } | null>(null);
  const [showValidationErrors, setShowValidationErrors] = useState<boolean>(false);
  const [localSubmitting, setLocalSubmitting] = useState<boolean>(false);
  const [bookingSourceChooserOpen, setBookingSourceChooserOpen] = useState<boolean>(
    initialBookingSource == null
  );

  const wasOpenRef = useRef<boolean>(false);
  const prevInvalidationKeyRef = useRef<number>(availabilityInvalidationKey);
  const searchAbortRef = useRef<AbortController | null>(null);
  const searchSeqRef = useRef<number>(0);
  const walkInInFlightRef = useRef<boolean>(false);
  const categoryAbortRef = useRef<AbortController | null>(null);
  const categorySeqRef = useRef<number>(0);
  const categoryCacheRef = useRef<Map<number, RoomCategory[]>>(new Map());
  const availAbortRef = useRef<AbortController | null>(null);
  const availSeqRef = useRef<number>(0);
  const availabilityCacheRef = useRef<Map<string, PublicAvailabilityResponse>>(new Map());
  const immediateAvailabilityNextRef = useRef<boolean>(false);
  const submitInFlightRef = useRef<boolean>(false);
  const attemptIdempotencyKeyRef = useRef<{ signature: string; key: string } | null>(null);

  const resolvedBranchId = useMemo(
    () => resolveEffectiveStaffBookingBranchId(scope, form.branchId),
    [scope, form.branchId]
  );

  const availabilityCriteriaKey = useMemo(
    () =>
      buildAvailabilityCriteriaKey({
        resolvedBranchId,
        bookingType: form.bookingType,
        checkInLocal: form.checkInLocal,
        checkOutLocal: form.checkOutLocal,
        guestCount: form.guestCount,
        categoryId: form.categoryId,
        acFilter: form.acFilter,
      }),
    [
      resolvedBranchId,
      form.bookingType,
      form.checkInLocal,
      form.checkOutLocal,
      form.guestCount,
      form.categoryId,
      form.acFilter,
    ]
  );

  const latestCriteriaKeyRef = useRef<string>(availabilityCriteriaKey);
  latestCriteriaKeyRef.current = availabilityCriteriaKey;

  const availabilityValidation = useMemo(
    () =>
      validateStaffAvailabilitySearchInput({
        scope,
        branchId: resolvedBranchId,
        bookingType: form.bookingType,
        checkInLocal: form.checkInLocal,
        checkOutLocal: form.checkOutLocal,
        guestCountInput: form.guestCount,
        categoryId: form.categoryId || null,
        isAc: acFilterToApiParam(form.acFilter),
        requireBranchForOwner: true,
      }),
    [
      scope,
      resolvedBranchId,
      form.bookingType,
      form.checkInLocal,
      form.checkOutLocal,
      form.guestCount,
      form.categoryId,
      form.acFilter,
    ]
  );

  const availabilityStale = Boolean(
    availabilitySnapshot && availabilitySnapshot.criteriaKey !== availabilityCriteriaKey
  );
  const availabilityResult = availabilityStale ? null : availabilitySnapshot?.response ?? null;

  // Reset form ONLY when opening cleanly (false -> true) so failed booking creation retains inputs & created guest
  useEffect(() => {
    if (isOpen && !wasOpenRef.current) {
      const nextInitial = createInitialStaffBookingCreateFormState(scope, branches);
      if (initialBookingSource === "walk_in" || initialBookingSource === "offline") {
        nextInitial.bookingSource = initialBookingSource;
        setBookingSourceChooserOpen(false);
      } else {
        setBookingSourceChooserOpen(true);
      }
      setForm(nextInitial);
      setSelectedCustomer(initialCustomer ?? null);
      setPhoneLookupNotice(
        initialCustomer
          ? `Selected customer ${initialCustomer.full_name}${
              initialCustomer.phone ? ` (${initialCustomer.phone})` : ""
            }.`
          : null
      );
      setCustomerSearchQuery("");
      setCustomerResults([]);
      setCustomerPaginationTotal(null);
      setCustomerSearching(false);
      setCustomerSearchApiError(null);
      setWalkInOpen(false);
      setWalkInForm(createInitialWalkInFormState());
      setWalkInShowValidation(false);
      setWalkInSubmitting(false);
      setWalkInError(null);
      setAvailabilityChecking(false);
      setAvailabilityError(null);
      setAvailabilityConflictInvalidated(false);
      setAvailabilitySnapshot(null);
      availabilityCacheRef.current.clear();
      immediateAvailabilityNextRef.current = true;
      setShowValidationErrors(false);
      setLocalSubmitting(false);
      submitInFlightRef.current = false;
      walkInInFlightRef.current = false;
      attemptIdempotencyKeyRef.current = null;
    } else if (!isOpen) {
      attemptIdempotencyKeyRef.current = null;
      availabilityCacheRef.current.clear();
      immediateAvailabilityNextRef.current = false;
      searchAbortRef.current?.abort();
      categoryAbortRef.current?.abort();
      availAbortRef.current?.abort();
      availSeqRef.current += 1;
    }
    wasOpenRef.current = isOpen;
  }, [isOpen, scope, branches, initialBookingSource, initialCustomer]);

  // Immediately invalidate cached availability and clear selected room when server returns HTTP 409
  // without triggering an unnecessary availability fetch on mount or non-conflict renders
  useEffect(() => {
    if (prevInvalidationKeyRef.current === availabilityInvalidationKey) {
      return;
    }
    prevInvalidationKeyRef.current = availabilityInvalidationKey;
    if (!isOpen) {
      return;
    }
    availAbortRef.current?.abort();
    availSeqRef.current += 1;
    availabilityCacheRef.current.clear();
    setAvailabilityChecking(false);
    setAvailabilityError(null);
    setAvailabilitySnapshot(null);
    setAvailabilityConflictInvalidated(true);
    setForm((prev) => invalidateStaffBookingAvailabilitySelection(prev));
  }, [availabilityInvalidationKey, isOpen]);

  // Escape key close guard
  useEffect(() => {
    if (!isOpen) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !isSubmitting && !localSubmitting && !walkInSubmitting) {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, isSubmitting, localSubmitting, walkInSubmitting, onClose]);

  const evaluation = useMemo(
    () =>
      evaluateStaffBookingCreateForm({
        scope,
        form,
        selectedCustomer,
        customerSearchQuery,
        walkInForm,
        availabilityResult,
        availabilityChecking,
        availabilityError,
        availabilityStale,
        availabilityConflictInvalidated,
        availabilityValidation,
      }),
    [
      scope,
      form,
      selectedCustomer,
      customerSearchQuery,
      walkInForm,
      availabilityResult,
      availabilityChecking,
      availabilityError,
      availabilityStale,
      availabilityConflictInvalidated,
      availabilityValidation,
    ]
  );

  const loadCategoriesForBranch = useCallback(
    (branchId: number) => {
      if (providedCategories) {
        setCategoriesLoading(false);
        setCategoriesError(null);
        return;
      }
      const cached = categoryCacheRef.current.get(branchId);
      if (cached) {
        setFetchedCategories(cached);
        setCategoriesLoading(false);
        setCategoriesError(null);
        return;
      }
      categoryAbortRef.current?.abort();
      const controller = new AbortController();
      categoryAbortRef.current = controller;
      const seq = ++categorySeqRef.current;

      setCategoriesLoading(true);
      setCategoriesError(null);

      const loader = onLoadCategories
        ? onLoadCategories(branchId, controller.signal)
        : fetchStaffCategories({ branch_id: branchId, is_active: true }, controller.signal);

      loader
        .then((cats) => {
          if (controller.signal.aborted || seq !== categorySeqRef.current) {
            return;
          }
          const activeCats = cats.filter((cat) => cat.branch_id === branchId && cat.is_active);
          categoryCacheRef.current.set(branchId, activeCats);
          setFetchedCategories(activeCats);
          setCategoriesLoading(false);
        })
        .catch((err: unknown) => {
          if (
            controller.signal.aborted ||
            seq !== categorySeqRef.current ||
            (err instanceof DOMException && err.name === "AbortError")
          ) {
            return;
          }
          setFetchedCategories([]);
          setCategoriesError(
            err instanceof Error && err.message
              ? err.message
              : "Could not load room categories."
          );
          setCategoriesLoading(false);
        });
    },
    [providedCategories, onLoadCategories]
  );

  useEffect(() => {
    if (!isOpen || resolvedBranchId === null) {
      categoryAbortRef.current?.abort();
      setFetchedCategories([]);
      setCategoriesLoading(false);
      setCategoriesError(null);
      return;
    }
    loadCategoriesForBranch(resolvedBranchId);
    return () => {
      categoryAbortRef.current?.abort();
    };
  }, [isOpen, resolvedBranchId, loadCategoriesForBranch]);

  const availableCategories = useMemo(() => {
    if (resolvedBranchId === null) {
      return [];
    }
    const source = providedCategories ?? fetchedCategories;
    return source.filter((cat) => cat.branch_id === resolvedBranchId && cat.is_active);
  }, [providedCategories, fetchedCategories, resolvedBranchId]);

  const runCustomerSearch = useCallback(
    (rawQuery: string) => {
      const check = validateCustomerSearchQuery(rawQuery);
      if (!check.valid) {
        searchAbortRef.current?.abort();
        setCustomerSearching(false);
        setCustomerSearchApiError(check.error);
        return;
      }

      if (check.value.length < 2) {
        searchAbortRef.current?.abort();
        searchSeqRef.current += 1;
        setCustomerSearching(false);
        setCustomerSearchApiError(null);
        setCustomerResults([]);
        setCustomerPaginationTotal(null);
        return;
      }

      searchAbortRef.current?.abort();
      const controller = new AbortController();
      searchAbortRef.current = controller;
      const seq = ++searchSeqRef.current;

      setCustomerSearching(true);
      setCustomerSearchApiError(null);

      onSearchCustomers({ q: check.value || undefined, page: 1, limit: 10 }, controller.signal)
        .then((res) => {
          if (controller.signal.aborted || seq !== searchSeqRef.current) {
            return;
          }
          setCustomerResults(res.customers);
          setCustomerPaginationTotal(res.pagination.total);
          setCustomerSearching(false);

          const cleanDigits = check.value.replace(/\D/g, "");
          if (cleanDigits.length >= 10 && res.customers.length === 1) {
            setSelectedCustomer(res.customers[0]);
            setPhoneLookupNotice(
              `Found existing customer ${res.customers[0].full_name} and auto-filled profile.`
            );
            setWalkInOpen(false);
          }
        })
        .catch((err: unknown) => {
          if (
            controller.signal.aborted ||
            seq !== searchSeqRef.current ||
            (err instanceof DOMException && err.name === "AbortError")
          ) {
            return;
          }
          setCustomerSearchApiError(
            err instanceof Error && err.message ? err.message : "Failed to search customers."
          );
          setCustomerSearching(false);
        });
    },
    [onSearchCustomers]
  );

  useEffect(() => {
    if (!isOpen || selectedCustomer) {
      return;
    }
    const check = validateCustomerSearchQuery(customerSearchQuery);
    if (!check.valid || check.value.length < 2) {
      searchAbortRef.current?.abort();
      setCustomerSearching(false);
      setCustomerResults([]);
      setCustomerPaginationTotal(null);
      return;
    }
    const timer = setTimeout(() => {
      runCustomerSearch(customerSearchQuery);
    }, 260);

    return () => {
      clearTimeout(timer);
      searchAbortRef.current?.abort();
    };
  }, [isOpen, selectedCustomer, customerSearchQuery, runCustomerSearch]);

  const latestAvailabilityParamsRef = useRef(availabilityValidation.params);
  latestAvailabilityParamsRef.current = availabilityValidation.params;
  const latestOnCheckAvailabilityRef = useRef(onCheckAvailability);
  latestOnCheckAvailabilityRef.current = onCheckAvailability;

  const runAvailabilityLookup = useCallback(
    (options?: { bypassCache?: boolean }) => {
      const params = latestAvailabilityParamsRef.current;
      if (!isOpen || !availabilityValidation.valid || !params) {
        availAbortRef.current?.abort();
        availSeqRef.current += 1;
        setAvailabilityChecking(false);
        setAvailabilityError(null);
        setAvailabilitySnapshot(null);
        return;
      }

      const targetBranchId = resolvedBranchId;
      const lookupCriteriaKey = availabilityCriteriaKey;
      const cachedRes = !options?.bypassCache
        ? availabilityCacheRef.current.get(lookupCriteriaKey)
        : undefined;
      if (cachedRes) {
        availAbortRef.current?.abort();
        availSeqRef.current += 1;
        const selectableRooms = extractSelectableAvailableRooms(cachedRes, {
          branchId: targetBranchId,
        });
        setAvailabilitySnapshot({ criteriaKey: lookupCriteriaKey, response: cachedRes });
        setAvailabilityChecking(false);
        setAvailabilityError(null);
        setAvailabilityConflictInvalidated(false);
        setForm((prev) => {
          if (
            prev.selectedRoomId !== null &&
            !selectableRooms.some((room) => room.id === prev.selectedRoomId)
          ) {
            return { ...prev, selectedRoomId: null };
          }
          return prev;
        });
        return;
      }

      availAbortRef.current?.abort();
      const controller = new AbortController();
      availAbortRef.current = controller;
      const seq = ++availSeqRef.current;

      setAvailabilityChecking(true);
      setAvailabilityError(null);
      setAvailabilityConflictInvalidated(false);

      latestOnCheckAvailabilityRef
        .current(params, controller.signal)
        .then((res) => {
          if (
            controller.signal.aborted ||
            seq !== availSeqRef.current ||
            lookupCriteriaKey !== latestCriteriaKeyRef.current
          ) {
            return;
          }
          availabilityCacheRef.current.set(lookupCriteriaKey, res);
          const selectableRooms = extractSelectableAvailableRooms(res, {
            branchId: targetBranchId,
          });
          setAvailabilitySnapshot({ criteriaKey: lookupCriteriaKey, response: res });
          setAvailabilityChecking(false);
          setForm((prev) => {
            if (
              prev.selectedRoomId !== null &&
              !selectableRooms.some((room) => room.id === prev.selectedRoomId)
            ) {
              return { ...prev, selectedRoomId: null };
            }
            return prev;
          });
        })
        .catch((err: unknown) => {
          if (
            controller.signal.aborted ||
            seq !== availSeqRef.current ||
            lookupCriteriaKey !== latestCriteriaKeyRef.current ||
            (err instanceof DOMException && err.name === "AbortError")
          ) {
            return;
          }
          setAvailabilitySnapshot(null);
          setAvailabilityError(
            err instanceof Error && err.message ? err.message : "Unable to load room availability."
          );
          setAvailabilityChecking(false);
        });
    },
    [isOpen, availabilityValidation.valid, resolvedBranchId, availabilityCriteriaKey]
  );

  useEffect(() => {
    if (!isOpen || !availabilityValidation.valid) {
      availAbortRef.current?.abort();
      availSeqRef.current += 1;
      setAvailabilityChecking(false);
      setAvailabilityError(null);
      setAvailabilitySnapshot(null);
      return;
    }
    const shouldFetchImmediately =
      immediateAvailabilityNextRef.current ||
      availabilityCacheRef.current.has(availabilityCriteriaKey);
    immediateAvailabilityNextRef.current = false;
    if (shouldFetchImmediately) {
      runAvailabilityLookup();
      return () => {
        availAbortRef.current?.abort();
      };
    }
    const timer = setTimeout(() => {
      runAvailabilityLookup();
    }, 220);
    return () => {
      clearTimeout(timer);
      availAbortRef.current?.abort();
    };
  }, [isOpen, availabilityCriteriaKey, availabilityValidation.valid, runAvailabilityLookup]);

  const handleFieldChange = useCallback(
    <K extends keyof StaffBookingCreateFormState>(
      field: K,
      value: StaffBookingCreateFormState[K]
    ) => {
      onDismissServerError?.();
      if (isAvailabilityCriterionField(field)) {
        availAbortRef.current?.abort();
        availSeqRef.current += 1;
        setAvailabilityError(null);
        setAvailabilityConflictInvalidated(false);
        setAvailabilitySnapshot(null);
        if (
          field === "branchId" ||
          field === "bookingType" ||
          field === "categoryId" ||
          field === "acFilter"
        ) {
          immediateAvailabilityNextRef.current = true;
        }
      }
      setForm((prev) => applyStaffBookingCreateFieldChange(prev, field, value).nextForm);
    },
    [onDismissServerError]
  );

  const handleWalkInFieldChange = useCallback(
    <K extends keyof WalkInCustomerFormState>(field: K, value: WalkInCustomerFormState[K]) => {
      setWalkInError(null);
      setWalkInForm((prev) => ({ ...prev, [field]: value }));
    },
    []
  );

  const handleSubmitWalkIn = useCallback(async () => {
    if (walkInInFlightRef.current || walkInSubmitting || isSubmitting || localSubmitting) {
      return;
    }
    setWalkInShowValidation(true);
    setWalkInError(null);
    if (!evaluation.walkInValidation.valid || !evaluation.walkInValidation.payload) {
      return;
    }

    walkInInFlightRef.current = true;
    setWalkInSubmitting(true);
    try {
      // Check phone number first so duplicate customer profiles are never created accidentally
      try {
        const phoneLookup = await onLookupCustomerByPhone(
          evaluation.walkInValidation.payload.phone,
          evaluation.walkInValidation.payload.phone_country ?? undefined
        );
        if (phoneLookup.customer) {
          setSelectedCustomer(phoneLookup.customer);
          setPhoneLookupNotice(
            `Existing customer ${phoneLookup.customer.full_name} matched by phone and auto-filled.`
          );
          setWalkInOpen(false);
          setWalkInForm(createInitialWalkInFormState());
          setWalkInShowValidation(false);
          setWalkInError(null);
          onDismissServerError?.();
          return;
        }
      } catch {
        // Proceed cleanly to POST /customers if phone lookup is unavailable or unconfigured
      }

      const createdCustomer = await onCreateCustomer(evaluation.walkInValidation.payload);
      setSelectedCustomer(createdCustomer);
      setPhoneLookupNotice(
        `New customer ${createdCustomer.full_name}${
          createdCustomer.phone ? ` (${createdCustomer.phone})` : ""
        } registered and selected.`
      );
      setCustomerResults((prev) => [
        createdCustomer,
        ...prev.filter((item) => item.id !== createdCustomer.id),
      ]);
      setWalkInOpen(false);
      setWalkInForm(createInitialWalkInFormState());
      setWalkInShowValidation(false);
      setWalkInError(null);
      onDismissServerError?.();
    } catch (err: unknown) {
      const suppliedEmail = evaluation.walkInValidation.payload.email?.trim().toLowerCase() ?? "";
      if (err instanceof ApiError && err.status === 409 && suppliedEmail) {
        try {
          const emailSearch = await onSearchCustomers({ q: suppliedEmail, page: 1, limit: 10 });
          const exactEmailMatch = emailSearch.customers.find(
            (cust) => cust.email.trim().toLowerCase() === suppliedEmail
          );
          if (exactEmailMatch) {
            setSelectedCustomer(exactEmailMatch);
            setPhoneLookupNotice(
              `Existing customer ${exactEmailMatch.full_name} matched by email and selected.`
            );
            setCustomerResults(emailSearch.customers);
            setWalkInOpen(false);
            setWalkInForm(createInitialWalkInFormState());
            setWalkInShowValidation(false);
            setWalkInError(null);
            onDismissServerError?.();
            return;
          }
        } catch {
          // Fall through to surface the actual backend 409 message below
        }
      }
      setWalkInError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to create walk-in guest profile."
      );
    } finally {
      walkInInFlightRef.current = false;
      setWalkInSubmitting(false);
    }
  }, [
    walkInSubmitting,
    isSubmitting,
    localSubmitting,
    evaluation.walkInValidation,
    onLookupCustomerByPhone,
    onSearchCustomers,
    onCreateCustomer,
    onDismissServerError,
  ]);

  const handleFormSubmit = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setShowValidationErrors(true);

      if (
        isSubmitting ||
        localSubmitting ||
        submitInFlightRef.current ||
        walkInSubmitting ||
        availabilityChecking ||
        !evaluation.isReadyToSubmit ||
        !evaluation.buildResult.payload
      ) {
        return;
      }

      submitInFlightRef.current = true;
      setLocalSubmitting(true);
      try {
        const signature = JSON.stringify(evaluation.buildResult.payload);
        if (
          !attemptIdempotencyKeyRef.current ||
          attemptIdempotencyKeyRef.current.signature !== signature
        ) {
          const generatedKey =
            typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
              ? crypto.randomUUID()
              : "xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
                  const r = Math.floor(Math.random() * 16);
                  const v = c === "x" ? r : (r & 0x3) | 0x8;
                  return v.toString(16);
                });
          attemptIdempotencyKeyRef.current = { signature, key: generatedKey };
        }
        await onSubmit(evaluation.buildResult.payload, attemptIdempotencyKeyRef.current.key);
      } finally {
        submitInFlightRef.current = false;
        setLocalSubmitting(false);
      }
    },
    [
      isSubmitting,
      localSubmitting,
      walkInSubmitting,
      availabilityChecking,
      evaluation.isReadyToSubmit,
      evaluation.buildResult.payload,
      onSubmit,
    ]
  );

  return (
    <StaffBookingCreateModalView
      {...props}
      idPrefix={idPrefix}
      form={form}
      evaluation={evaluation}
      selectedCustomer={selectedCustomer}
      customerSearchQuery={customerSearchQuery}
      customerResults={customerResults}
      customerPaginationTotal={customerPaginationTotal}
      customerSearching={customerSearching}
      customerSearchApiError={customerSearchApiError}
      walkInOpen={walkInOpen}
      walkInForm={walkInForm}
      walkInShowValidation={walkInShowValidation}
      walkInSubmitting={walkInSubmitting}
      walkInError={walkInError}
      availableCategories={availableCategories}
      categoriesLoading={categoriesLoading}
      categoriesError={categoriesError}
      availabilityChecking={availabilityChecking}
      availabilityError={availabilityError}
      availabilityResult={availabilityResult}
      availabilityStale={availabilityStale}
      availabilityConflictInvalidated={availabilityConflictInvalidated}
      showValidationErrors={showValidationErrors}
      localSubmitting={localSubmitting}
      phoneLookupNotice={phoneLookupNotice}
      bookingSourceChooserOpen={bookingSourceChooserOpen}
      lockBookingSource={
        lockBookingSource ?? (initialBookingSource === "walk_in" || initialBookingSource === "offline")
      }
      onSelectBookingMode={(source) => {
        setForm((prev) => ({ ...prev, bookingSource: source }));
        setBookingSourceChooserOpen(false);
      }}
      onSwitchBookingMode={() => setBookingSourceChooserOpen(true)}
      onFieldChange={handleFieldChange}
      onCustomerSearchQueryChange={(q) => {
        setCustomerSearchApiError(null);
        setCustomerSearchQuery(q);
      }}
      onSearchCustomersTrigger={() => runCustomerSearch(customerSearchQuery)}
      onSelectCustomer={(customer) => {
        onDismissServerError?.();
        setSelectedCustomer(customer);
        setWalkInOpen(false);
        setWalkInError(null);
      }}
      onClearCustomer={() => {
        onDismissServerError?.();
        setSelectedCustomer(null);
        setPhoneLookupNotice(null);
      }}
      onToggleWalkIn={(open) => {
        setWalkInShowValidation(false);
        setWalkInError(null);
        setWalkInOpen(open);
      }}
      onWalkInFieldChange={handleWalkInFieldChange}
      onSubmitWalkIn={handleSubmitWalkIn}
      onRefreshAvailability={() => runAvailabilityLookup({ bypassCache: true })}
      onFormSubmit={handleFormSubmit}
    />
  );
}
