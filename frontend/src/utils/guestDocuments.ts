import type {
  GuestBooking,
  GuestPaymentStatusResponse,
  VerifiedGuestPaymentReceipt,
} from "../types/api";
import { formatInr } from "./format.ts";
import {
  formatBookingDateTime,
  formatBookingDuration,
  getBookingStatusLabel,
  getPaymentMethodLabel,
} from "./operations.ts";

/**
 * Determine whether downloadable booking confirmation & paid receipt documents
 * are permitted strictly from backend-verified status and receipt records.
 */
export function isGuestDocumentDownloadEligible(
  booking: GuestBooking | null | undefined,
  paymentStatus: GuestPaymentStatusResponse | null | undefined
): boolean {
  if (!booking || !paymentStatus) {
    return false;
  }
  if (booking.status !== "confirmed" && booking.status !== "checked_in" && booking.status !== "checked_out") {
    return false;
  }
  if (paymentStatus.late_payment_review || booking.late_payment_review) {
    return false;
  }
  if (paymentStatus.payment_status !== "paid") {
    return false;
  }
  const receipt = paymentStatus.verified_receipt;
  if (!receipt || !receipt.receipt_reference || !receipt.transaction_id) {
    return false;
  }
  return receipt.amount_paid > 0;
}

/** Trigger a browser file download from an in-memory Blob cleanly. */
export function triggerGuestDocumentDownload(blob: Blob, filename: string): void {
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);
}

/** Build structured booking confirmation PNG image using strictly verified backend fields (no room number). */
export async function buildGuestConfirmationPngBlob(
  booking: GuestBooking,
  receipt: VerifiedGuestPaymentReceipt
): Promise<Blob> {
  if (typeof document === "undefined") {
    throw new Error("PNG export requires an active browser document.");
  }
  const width = 960;
  const height = 1080;
  const scale = 2;
  const canvas = document.createElement("canvas");
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    throw new Error("Canvas 2D context unavailable for PNG generation.");
  }
  ctx.scale(scale, scale);

  // Unified HotelHGrand Brand Palette: Natural Indigo #023441, Orange Peach #EFBB91, Odious Orange #FFE0C0
  const indigo = "#023441";
  const orangePeach = "#EFBB91";
  const odiousOrange = "#FFE0C0";
  const backdrop = "#F6F8F9";
  const surface = "#FFFFFF";
  const border = "#C8D6DA";
  const ink = "#023441";
  const muted = "#46646C";
  const successBg = "#EAF7EE";
  const successInk = "#16794B";

  ctx.fillStyle = backdrop;
  ctx.fillRect(0, 0, width, height);

  // Header band
  ctx.fillStyle = indigo;
  ctx.fillRect(0, 0, width, 152);
  ctx.fillStyle = orangePeach;
  ctx.fillRect(0, 146, width, 6);

  ctx.fillStyle = orangePeach;
  ctx.font = "700 13px sans-serif";
  ctx.fillText("HOTELHGRAND HOSPITALITY · OFFICIAL BOOKING CONFIRMATION", 48, 46);

  ctx.fillStyle = "#FFFFFF";
  ctx.font = "700 30px Georgia, serif";
  ctx.fillText("Reservation Confirmation & Receipt", 48, 86);

  ctx.fillStyle = odiousOrange;
  ctx.font = "500 15px sans-serif";
  ctx.fillText(`Booking Reference: ${booking.booking_reference}`, 48, 120);

  // Status badge on right
  const badgeText = `${getBookingStatusLabel(booking.status).toUpperCase()} · PAID`;
  ctx.fillStyle = successBg;
  ctx.beginPath();
  ctx.roundRect(width - 260, 56, 212, 38, 19);
  ctx.fill();
  ctx.fillStyle = successInk;
  ctx.font = "700 13px sans-serif";
  ctx.textAlign = "center";
  ctx.fillText(badgeText, width - 154, 80);
  ctx.textAlign = "left";

  const branchName = booking.branch?.name ?? "HotelHGrand";
  const branchAddress = booking.branch
    ? [booking.branch.address, booking.branch.city, booking.branch.state, booking.branch.postal_code]
        .filter((v): v is string => Boolean(v && v.trim()))
        .join(", ")
    : "Hyderabad, Telangana";
  const categoryName = booking.room?.category_name ?? "Selected Room Category";
  const acType = booking.room ? (booking.room.is_ac ? "Air Conditioned (AC)" : "Non-AC") : "Standard";
  const durationTxt = formatBookingDuration(booking.booking_type, booking.duration_units);
  const checkInIst = `${formatBookingDateTime(booking.check_in_at)} IST`;
  const checkOutIst = `${formatBookingDateTime(booking.check_out_at)} IST`;
  const chargesTxt =
    booking.pricing_mode === "package" && booking.base_package_price != null
      ? `Package ${formatInr(booking.base_package_price)}${
          booking.extra_person_count && booking.extra_person_count > 0
            ? ` + Extra guests (${booking.extra_person_count}): ${formatInr(booking.extra_person_fee_total ?? 0)}`
            : ""
        } = ${formatInr(receipt.amount_paid)}`
      : `${formatInr(booking.total_amount)} (Rate ${formatInr(booking.unit_rate)})`;

  const rows: Array<[string, string]> = [
    ["Branch Name", branchName],
    ["Branch Address", branchAddress || "Hyderabad, India"],
    ["Guest Name", booking.guest?.full_name ?? "Guest"],
    ["Room Category & Type", `${categoryName} · ${acType}`],
    ["Check-In (IST)", checkInIst],
    ["Check-Out (IST)", checkOutIst],
    ["Booking Duration", durationTxt],
    ["Guest Count", `${booking.guest_count} Guest${booking.guest_count === 1 ? "" : "s"}`],
    ["Charges & Total Paid", `${chargesTxt} (Total Paid: ${formatInr(receipt.amount_paid)})`],
    ["Booking Status", getBookingStatusLabel(booking.status)],
    ["Receipt Reference", receipt.receipt_reference],
    ["Transaction ID", receipt.transaction_id],
    ["Payment Date", receipt.payment_date_ist ?? (receipt.payment_date ? `${formatBookingDateTime(receipt.payment_date)} IST` : "Verified")],
    ["Payment Method", receipt.payment_method ? getPaymentMethodLabel(receipt.payment_method) : "Online"],
    ["Payment Status", "Paid (Verified by Backend)"],
  ];

  // Outer card
  ctx.fillStyle = surface;
  ctx.strokeStyle = border;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.roundRect(40, 184, width - 80, 816, 14);
  ctx.fill();
  ctx.stroke();

  let y = 224;
  for (const [label, value] of rows) {
    ctx.fillStyle = muted;
    ctx.font = "700 12px sans-serif";
    ctx.fillText(label.toUpperCase(), 68, y);

    ctx.fillStyle = ink;
    ctx.font = "600 15px sans-serif";
    const truncated = value.length > 68 ? `${value.slice(0, 65)}...` : value;
    ctx.fillText(truncated, 300, y);

    y += 18;
    ctx.strokeStyle = "#FFE0C0";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(68, y);
    ctx.lineTo(width - 68, y);
    ctx.stroke();
    y += 33;
  }

  ctx.fillStyle = muted;
  ctx.font = "500 12px sans-serif";
  ctx.fillText(
    "Present your Booking Reference at the hotel front desk at check-in. Verified electronically by HotelHGrand.",
    48,
    1038
  );

  return new Promise<Blob>((resolve, reject) => {
    canvas.toBlob(
      (blob) => {
        if (!blob) {
          reject(new Error("Could not encode PNG image."));
          return;
        }
        resolve(blob);
      },
      "image/png",
      1
    );
  });
}
