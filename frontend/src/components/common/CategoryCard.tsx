import { ArrowRight, Camera, Clock, MapPin, Snowflake, Users, Wind } from "lucide-react";
import type { BookingType, PublicBranch, PublicCategoryOption } from "../../types/api";
import {
  getConfiguredCategoryRateForBookingType,
  isCategoryOptionInPackageMode,
} from "../../utils/availability";
import { formatInr } from "../../utils/format";
import { buildCategoryDetailsUrl } from "../../utils/guestBooking";
import { useHotelMedia } from "../../context/MediaContext";
import { Button, ButtonLink } from "./Button";
import { Card, CardBody } from "./Card";

export interface CategoryCardProps {
  option: PublicCategoryOption;
  availabilityChecked?: boolean;
  bookingType?: BookingType;
  checkInLocal?: string;
  checkOutLocal?: string;
  guestCountInput?: string;
  categoryOptions?: PublicCategoryOption[];
  preloadedBranch?: PublicBranch | null;
  backTo?: string;
}

export function CategoryCard({
  option,
  availabilityChecked = false,
  bookingType = "hourly",
  checkInLocal,
  checkOutLocal,
  guestCountInput,
  categoryOptions,
  preloadedBranch = null,
  backTo,
}: CategoryCardProps) {
  const branch = option.branch;
  const isPackageMode = isCategoryOptionInPackageMode(option);
  const packages = option.pricing_packages ?? [];
  const weekdayOffers = option.weekday_offers ?? [];
  const hourlyRate = getConfiguredCategoryRateForBookingType(option, "hourly");
  const fullDayRate = getConfiguredCategoryRateForBookingType(option, "full_day");
  const amenities = option.amenities ?? [];
  const visibleAmenities = amenities.slice(0, 3);

  const hasConfiguredPrice = isPackageMode
    ? packages.length > 0 || option.is_price_configured
    : hourlyRate !== null;
  const targetUrl = buildCategoryDetailsUrl(option.category_id, {
    isAc: option.is_ac,
    ...(availabilityChecked
      ? {
          bookingType,
          checkInLocal,
          checkOutLocal,
          guestCountInput,
        }
      : {}),
  });
  const detailLinkState = {
    ...(backTo ? { backTo } : {}),
    preloadedOption: option,
    ...(categoryOptions && categoryOptions.length > 0
      ? { preloadedOptions: categoryOptions }
      : {}),
    preloadedCategory: {
      id: option.category_id,
      branch_id: option.branch_id,
      name: option.name,
      description: option.description,
      max_occupancy: option.max_occupancy,
      min_booking_hours: option.min_booking_hours,
      base_hourly_rate: option.hourly_rate,
      base_full_day_rate: option.full_day_rate,
      branch: preloadedBranch ?? null,
    },
  };

  const canBookNow =
    hasConfiguredPrice &&
    (!availabilityChecked ? option.available_rooms_count > 0 : option.is_bookable);
  const { resolveCategoryPhoto } = useHotelMedia();
  const roomMedia = resolveCategoryPhoto(option.is_ac, branch);

  return (
    <Card interactive>
      <div className="room-showcase-media">
        {roomMedia.src ? (
          <img src={roomMedia.src} alt={roomMedia.alt} loading="lazy" />
        ) : (
          <div className="branch-card-media-placeholder">
            <Camera size={24} aria-hidden="true" />
            <span style={{ fontSize: "0.78rem" }}>{option.name}</span>
          </div>
        )}
      </div>

      <CardBody className="room-card-body">
        <div className="room-card-header">
          <div className="room-card-top">
            <div className="detail-badges-row">
              <span className="badge badge-gold">{option.name}</span>
              {option.ac_label ? (
                <span className={`badge ${option.is_ac ? "badge-ac" : "badge-non-ac"}`}>
                  {option.is_ac ? (
                    <>
                      <Snowflake size={12} aria-hidden="true" />
                      AC
                    </>
                  ) : (
                    <>
                      <Wind size={12} aria-hidden="true" />
                      Non-AC
                    </>
                  )}
                </span>
              ) : null}
            </div>
          </div>
          <h3>
            {option.name}
            {option.ac_label ? ` · ${option.ac_label}` : ""}
          </h3>

          <div className="room-specs-row">
            {branch ? (
              <span className="room-spec-item">
                <MapPin size={14} aria-hidden="true" />
                {branch.name} &middot; {branch.city}
              </span>
            ) : null}
            <span className="room-spec-item">
              <Users size={14} aria-hidden="true" />
              Up to {option.max_occupancy} guest{option.max_occupancy === 1 ? "" : "s"}
            </span>
            <span className="room-spec-item">
              <Clock size={14} aria-hidden="true" />
              Min {option.min_booking_hours} hr{option.min_booking_hours === 1 ? "" : "s"}
            </span>
          </div>
        </div>

        {visibleAmenities.length > 0 ? (
          <div className="amenities-list" aria-label="Included category amenities">
            {visibleAmenities.slice(0, 2).map((item) => (
              <span key={item} className="amenity-chip">
                {item}
              </span>
            ))}
            {amenities.length > 2 ? (
              <span className="amenity-chip amenity-chip-more">+{amenities.length - 2} more</span>
            ) : null}
          </div>
        ) : null}

        {isPackageMode && packages.length > 0 ? (
          <div className="pricing-tile" style={{ padding: "8px 10px" }}>
            <div className="override-card-top">
              <span className="field-label" style={{ margin: 0 }}>Duration Packages</span>
              {packages[0]?.extra_person_fee !== null && packages[0]?.extra_person_fee !== undefined ? (
                <span className="rate-subtext" style={{ whiteSpace: "nowrap" }}>
                  Incl. {packages[0].included_occupancy} · +{formatInr(packages[0].extra_person_fee)}/extra
                </span>
              ) : null}
            </div>
            <div className="room-pkg-grid">
              {packages.slice(0, 6).map((pkg) => (
                <div
                  key={pkg.id}
                  className={`room-pkg-pill${pkg.is_special ? " room-pkg-pill-special" : ""}`}
                >
                  <span>
                    {pkg.duration_hours}h
                    {pkg.is_special && pkg.special_name ? ` · ${pkg.special_name}` : ""}
                  </span>
                  <strong>{formatInr(pkg.package_price)}</strong>
                </div>
              ))}
            </div>
            {weekdayOffers.length > 0 ? (
              <div className="room-offer-inline">
                Weekday offers:{" "}
                {weekdayOffers
                  .map(
                    (o) =>
                      `${o.weekday === 0 ? "Mon" : o.weekday === 3 ? "Thu" : "Special"} ${o.duration_hours}h ${formatInr(o.package_price)}${
                        o.special_inclusions ? ` (${o.special_inclusions})` : ""
                      }`
                  )
                  .join(" · ")}
              </div>
            ) : null}
          </div>
        ) : hourlyRate === null && fullDayRate === null ? (
          <div className="pricing-tile">
            <div className="field-label">Rates</div>
            <div className="rate-subtext">Price not configured</div>
          </div>
        ) : (
          <div className="pricing-grid">
            <div className="pricing-tile">
              <div className="field-label">Hourly rate</div>
              <div className="room-rate-value">
                {hourlyRate !== null ? (
                  <>
                    {formatInr(hourlyRate)} <span className="room-rate-unit">/ hr</span>
                  </>
                ) : (
                  <span className="rate-subtext">Price not configured</span>
                )}
              </div>
            </div>
            <div className="pricing-tile">
              <div className="field-label">Full-day rate</div>
              <div className="room-rate-value">
                {fullDayRate !== null ? (
                  <>
                    {formatInr(fullDayRate)} <span className="room-rate-unit">/ day</span>
                  </>
                ) : (
                  <span className="rate-subtext">Price not configured</span>
                )}
              </div>
            </div>
          </div>
        )}

        {availabilityChecked && option.estimated_total !== null && option.duration_units ? (
          <div className="pricing-tile">
            <div className="field-label">
              Calculated Total ({option.duration_units}{" "}
              {option.booking_type === "full_day" ? "day" : "hr"}
              {option.duration_units === 1 ? "" : "s"})
            </div>
            <div className="room-rate-value">{formatInr(option.estimated_total)}</div>
            {option.matched_package ? (
              <div className="rate-subtext">
                {option.matched_package.is_special &&
                option.matched_package.standard_package_price !== undefined &&
                option.matched_package.standard_package_price > option.matched_package.package_price ? (
                  <>
                    Standard {formatInr(option.matched_package.standard_package_price)} &middot; Offer{" "}
                    {formatInr(option.matched_package.package_price)}
                  </>
                ) : (
                  <>Package {formatInr(option.matched_package.package_price)}</>
                )}
                {option.matched_package.extra_person_count > 0
                  ? ` + ${option.matched_package.extra_person_count} extra guest(s) (${formatInr(option.matched_package.extra_person_fee_total)})`
                  : ""}
              </div>
            ) : null}
          </div>
        ) : null}

        <div className="room-card-footer">
          <span className="rate-subtext">
            {!hasConfiguredPrice
              ? "Booking unavailable"
              : availabilityChecked
                ? option.is_bookable
                  ? "Ready to book"
                  : !option.meets_occupancy
                    ? `Max ${option.max_occupancy} guest(s)`
                    : !option.meets_min_duration
                      ? `Min ${option.min_booking_hours} hr(s)`
                      : "Sold out for slot"
                : branch
                  ? branch.city
                  : "Category availability"}
          </span>
          {canBookNow ? (
            <ButtonLink
              to={targetUrl}
              state={detailLinkState}
              variant="gold"
              size="sm"
              aria-label={`Book Now: ${option.name}${option.ac_label ? ` ${option.ac_label}` : ""}`}
            >
              Book Now
              <ArrowRight size={15} aria-hidden="true" />
            </ButtonLink>
          ) : (
            <Button type="button" variant="secondary" size="sm" disabled>
              {!hasConfiguredPrice ? "Price not configured" : "Unavailable"}
            </Button>
          )}
        </div>
      </CardBody>
    </Card>
  );
}
