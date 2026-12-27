import { Sparkles } from "lucide-react";
import { Link } from "react-router-dom";
import type { PublicMarqueeOfferItem } from "../../types/api";

export interface OfferMarqueeViewProps {
  offers: readonly PublicMarqueeOfferItem[];
}

function OfferMarqueeItems({
  offers,
  duplicate = false,
}: {
  offers: readonly PublicMarqueeOfferItem[];
  duplicate?: boolean;
}) {
  return (
    <div className="offer-marquee-group" aria-hidden={duplicate || undefined}>
      {offers.map((offer, idx) => (
        <span key={`${duplicate ? "dup" : "main"}-${offer.id}-${idx}`} className="offer-marquee-item-wrap">
          <Link
            to={offer.cta_url || "/categories"}
            tabIndex={duplicate ? -1 : undefined}
            className="offer-marquee-item"
          >
            <span className="offer-marquee-item-badge">{offer.badge_text || "OFFER"}</span>
            <strong className="offer-marquee-item-title">{offer.title}</strong>
            <span className="offer-marquee-sep" aria-hidden="true">
              —
            </span>
            <span className="offer-marquee-item-text">{offer.marquee_text}</span>
            <span className="offer-marquee-item-meta">
              ({offer.branch_name}
              {offer.schedule_label ? ` · ${offer.schedule_label}` : ""}
              {offer.weekdays.length > 0
                ? offer.is_offering_day_today
                  ? " · Offering Day Today"
                  : " · Upcoming Offer Day"
                : ""})
            </span>
          </Link>
          <span className="offer-marquee-divider" aria-hidden="true">
            ✦
          </span>
        </span>
      ))}
    </div>
  );
}

export function OfferMarquee({ offers }: OfferMarqueeViewProps) {
  if (!offers || offers.length === 0) {
    return null;
  }

  return (
    <div className="offer-marquee-bar" role="region" aria-label="Live hotel offers">
      <div className="offer-marquee-label">
        <Sparkles size={14} aria-hidden="true" />
        <span>Live Offers</span>
      </div>
      <div className="offer-marquee-viewport">
        <div className="offer-marquee-track">
          <OfferMarqueeItems offers={offers} />
          <OfferMarqueeItems offers={offers} duplicate />
        </div>
      </div>
    </div>
  );
}
