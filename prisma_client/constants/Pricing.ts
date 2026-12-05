/**
 * Fallback booking pricing constants.
 *
 * Prefer values from the catalog / quote APIs (`vat_rate_percent`,
 * `travel_surcharge_eur`, `express_fee_eur`, `business_hours_label`).
 * These match `server/prisma/main/pricing.py`.
 */
export const VAT_RATE = 0.135;
export const VAT_RATE_PERCENT = 13.5;
export const TRAVEL_SURCHARGE_EUR = 10;
export const EXPRESS_FEE_EUR = 30;
export const BUSINESS_HOURS_LABEL = "9am-9pm";

export type ServerPricingConstants = {
  vat_rate_percent?: number | null;
  vatRatePercent?: number | null;
  travel_surcharge_eur?: number | null;
  express_fee_eur?: number | null;
  business_hours_label?: string | null;
};

export function resolveVatRatePercent(
  server?: ServerPricingConstants | null,
): number {
  const value = Number(
    server?.vat_rate_percent ?? server?.vatRatePercent,
  );
  return Number.isFinite(value) && value > 0 ? value : VAT_RATE_PERCENT;
}

export function resolveVatRateFraction(
  server?: ServerPricingConstants | null,
): number {
  return resolveVatRatePercent(server) / 100;
}
