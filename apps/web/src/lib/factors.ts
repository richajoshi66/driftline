// Plain names for the model's features, and their values as a person reads them.
// The definitions are in apps/api/src/driftline/ml/features.py.
import type { Factor } from "../api/schemas";

type Kind = "days" | "hours" | "rate" | "count" | "money" | "kg" | "litres" | "km" | "text";

const FEATURES: Record<string, readonly [label: string, kind: Kind]> = {
  promise_days: ["Days to the promised date", "days"],
  purchase_hour: ["Hour of purchase", "count"],
  purchase_weekday: ["Day of purchase", "count"],
  n_items: ["Items", "count"],
  n_sellers: ["Sellers", "count"],
  total_price: ["Price", "money"],
  total_freight: ["Freight", "money"],
  freight_share: ["Freight share", "rate"],
  weight_kg: ["Weight", "kg"],
  volume_l: ["Volume", "litres"],
  limit_days: ["Seller's handover deadline", "days"],
  category: ["Category", "text"],
  payment_type: ["Payment", "text"],
  installments: ["Instalments", "count"],
  customer_state: ["Destination state", "text"],
  seller_state: ["Seller's state", "text"],
  same_state: ["Same state", "count"],
  distance_km: ["Distance", "km"],
  approval_hours: ["Payment approval", "hours"],
  handover_days: ["Days to handover", "days"],
  handover_vs_limit_days: ["Handover against deadline", "days"],
  seller_known_90d: ["Seller's graded orders, 90 days", "count"],
  seller_late_rate_90d: ["Seller's late rate, 90 days", "rate"],
  seller_orders_30d: ["Seller's orders, 30 days", "count"],
  seller_handover_days_60d: ["Seller's days to handover, 60 days", "days"],
  dest_late_rate_30d: ["Late rate into the state, 30 days", "rate"],
  lane_late_rate_90d: ["Late rate on this route, 90 days", "rate"],
  global_late_rate_14d: ["Platform late rate, 14 days", "rate"],
  global_orders_7d: ["Platform orders, 7 days", "count"],
  global_handover_hours_7d: ["Platform hours to handover, 7 days", "hours"],
  global_transit_days_14d: ["Platform days in transit, 14 days", "days"],
  global_throughput_7d: ["Platform deliveries per handover, 7 days", "count"],
};

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

export function known(feature: string): boolean {
  return feature in FEATURES;
}

export function label(feature: string): string {
  return FEATURES[feature]?.[0] ?? feature.replaceAll("_", " ");
}

export function value(factor: Factor): string {
  const v = factor.value;
  if (v === null) return "not known";
  if (typeof v === "string") return v === "unknown" ? "not known" : v.replaceAll("_", " ");
  if (factor.feature === "purchase_weekday") return WEEKDAYS[v] ?? String(v);
  if (factor.feature === "same_state") return v ? "yes" : "no";
  const kind = FEATURES[factor.feature]?.[1] ?? "count";
  const n = (digits: number) => v.toLocaleString("en", { maximumFractionDigits: digits });
  switch (kind) {
    case "days":
      return `${n(1)} d`;
    case "hours":
      return `${n(1)} h`;
    case "rate":
      return `${(v * 100).toFixed(1)}%`;
    case "money":
      return `R$ ${n(2)}`;
    case "kg":
      return `${n(1)} kg`;
    case "litres":
      return `${n(1)} L`;
    case "km":
      return `${n(0)} km`;
    default:
      return n(2);
  }
}

/** What raised the risk most comes first, what lowered it last. */
export function ordered(factors: Factor[]): Factor[] {
  return [...factors].sort((a, b) => b.contribution - a.contribution);
}
