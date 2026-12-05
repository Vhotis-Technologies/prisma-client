import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import axios from "axios";
import AuthSplit from "../components/AuthSplit";
import PaymentForm from "../components/PaymentForm";
import StripeCheckout from "../components/StripeCheckout";
import { api } from "../lib/api";
import { formatClock, formatMoney } from "../lib/format";
import { hasStripeKey } from "../lib/stripe";
import { parseCrewSlots, type TimeSlot } from "../store/api/eventApi";

type ServiceChoice = { name: string; durationMinutes: number | null; priceIncVat: string | null };
type Slot = { start: string; end: string; available: boolean };
type ValetDayCard = {
  id: string;
  date: string;
  startTime: string;
  endTime: string;
  serviceTypes: string[];
  slotsRemaining: number;
  slots: Slot[];
};
type VenueCard = {
  name: string;
  bayInstructions: string;
  slug: string;
  discountSummary: string;
  allowedServices: ServiceChoice[];
  valetDays: ValetDayCard[];
};
type Quote = {
  service_name: string;
  sticker_inc_vat: number;
  suv_surcharge_inc_vat: number;
  venue_discount_percent: number;
  venue_discount_inc_vat: number;
  travel_surcharge_inc_vat: number;
  total_inc_vat: number;
};

const GENERIC = "That code is not valid.";

export default function VenueEntryPage() {
  const { slug = "" } = useParams();
  const navigate = useNavigate();
  const [code, setCode] = useState("");
  const [venue, setVenue] = useState<VenueCard | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(Boolean(slug));
  const [dayId, setDayId] = useState("");
  const [serviceName, setServiceName] = useState("");
  const [slot, setSlot] = useState("");
  const [timeSlots, setTimeSlots] = useState<TimeSlot[]>([]);
  const [slotsLoading, setSlotsLoading] = useState(false);
  const [slotsError, setSlotsError] = useState<string | null>(null);
  const [isSuv, setIsSuv] = useState(false);
  const [registration, setRegistration] = useState("");
  const [quote, setQuote] = useState<Quote | null>(null);
  const [quoting, setQuoting] = useState(false);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [make, setMake] = useState("");
  const [model, setModel] = useState("");
  const [color, setColor] = useState("");
  const [year, setYear] = useState("");
  const [locationNote, setLocationNote] = useState("");
  const [voucherCode, setVoucherCode] = useState("");
  const [clientSecret, setClientSecret] = useState<string | null>(null);
  const [paymentIntentId, setPaymentIntentId] = useState<string | null>(null);
  const [reference, setReference] = useState<string | null>(null);
  const [paying, setPaying] = useState(false);

  useEffect(() => {
    if (!slug) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    void api
      .get<{ data?: VenueCard }>("/api/v1/valet/lookup/", { params: { slug } })
      .then((response) => {
        if (!cancelled) setVenue(response.data.data ?? null);
      })
      .catch(() => {
        if (!cancelled) {
          setVenue(null);
          setError(GENERIC);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [slug]);

  useEffect(() => {
    if (!dayId) {
      setTimeSlots([]);
      setSlotsError(null);
      setSlotsLoading(false);
      return;
    }
    let cancelled = false;
    setSlotsLoading(true);
    setSlotsError(null);
    void api
      .get<{ slots?: { start_time?: string; end_time?: string; is_available?: boolean }[]; error?: string }>(
        "/api/v1/valet/timeslots/",
        { params: { valet_day_id: dayId } },
      )
      .then((response) => {
        if (cancelled) return;
        const next = parseCrewSlots(response.data);
        setTimeSlots(next);
        setSlot((current) => (current && next.some((item) => item.startTime === current) ? current : ""));
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setTimeSlots([]);
        setSlot("");
        setSlotsError(apiError(err, "Could not load times."));
      })
      .finally(() => {
        if (!cancelled) setSlotsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [dayId]);

  async function onCode(event: FormEvent) {
    event.preventDefault();
    const entered = code.trim();
    if (!entered) return;
    setLoading(true);
    setError(null);
    setQuote(null);
    try {
      const response = await api.get<{ data?: VenueCard }>("/api/v1/valet/lookup/", {
        params: { code: entered },
      });
      const found = response.data.data;
      if (!found) {
        setError(GENERIC);
        return;
      }
      navigate(`/v/${found.slug}`, { replace: true });
    } catch {
      setVenue(null);
      setError(GENERIC);
    } finally {
      setLoading(false);
    }
  }

  const day = venue?.valetDays.find((item) => item.id === dayId) ?? null;
  const services = (venue?.allowedServices ?? []).filter((service) =>
    day ? day.serviceTypes.includes(service.name) : false,
  );

  async function onQuote(event: FormEvent) {
    event.preventDefault();
    if (!dayId || !serviceName || !slot) {
      setError("Choose a valet day, a time, and a service.");
      return;
    }
    setQuoting(true);
    setError(null);
    try {
      const response = await api.post<{ data?: { quote: Quote } }>("/api/v1/valet/quote/", {
        valet_day_id: dayId,
        slot,
        service_name: serviceName,
        is_suv: isSuv,
        registration,
      });
      setQuote(response.data.data?.quote ?? null);
    } catch (err: unknown) {
      setQuote(null);
      setError(apiError(err, "Could not price this booking."));
    } finally {
      setQuoting(false);
    }
  }

  function apiError(err: unknown, fallback: string) {
    if (axios.isAxiosError(err)) {
      const data = err.response?.data;
      if (typeof data === "string" && data.trim()) return data;
      if (data && typeof data === "object") {
        const body = data as { error?: unknown; detail?: unknown };
        if (typeof body.error === "string" && body.error.trim()) return body.error;
        if (typeof body.detail === "string" && body.detail.trim()) return body.detail;
      }
    }
    if (err instanceof Error && err.message.trim()) return err.message;
    return fallback;
  }

  async function waitForPayment(intentId: string) {
    const started = Date.now();
    while (Date.now() - started < 60000) {
      try {
        const response = await api.post<{
          confirmed?: boolean;
          assigned?: boolean;
          booking_reference?: string;
          status?: string;
          message?: string;
        }>("/api/v1/valet/confirm/", { payment_intent_id: intentId });
        const data = response.data;
        if (data.status === "refunded_slot_unavailable") {
          throw new Error(data.message || "That slot was taken. Your payment has been refunded.");
        }
        if (data.confirmed && data.assigned) {
          setReference(data.booking_reference || reference);
          return;
        }
      } catch (err) {
        if (!axios.isAxiosError(err)) throw err;
        const status = err.response?.status;
        if (status && status < 500 && status !== 429) throw err;
      }
      await new Promise((resolve) => setTimeout(resolve, 2500));
    }
    throw new Error("Payment is still confirming. Check the email we sent.");
  }

  async function onPay(event: FormEvent) {
    event.preventDefault();
    if (!dayId || !serviceName || !slot) {
      setError("Choose a valet day, a time, and a service.");
      return;
    }
    setPaying(true);
    setError(null);
    setClientSecret(null);
    try {
      const response = await api.post<{
        data?: {
          free_booking?: boolean;
          booking_reference?: string;
          paymentIntent?: string;
          paymentIntentId?: string;
          amount_cents?: number;
        };
      }>("/api/v1/valet/checkout/", {
        valet_day_id: dayId,
        slot,
        service_name: serviceName,
        is_suv: isSuv,
        name,
        email,
        phone,
        location_note: locationNote,
        voucher_code: voucherCode,
        vehicle: {
          registration_number: registration,
          make,
          model,
          color,
          year,
          country: "Ireland",
        },
      });
      const data = response.data.data;
      if (data?.free_booking) {
        setReference(data.booking_reference || null);
        return;
      }
      if (!hasStripeKey()) {
        setError("Stripe is not configured. Set VITE_STRIPE_PUBLISHABLE_KEY.");
        return;
      }
      if (!data?.paymentIntent || !data.paymentIntentId) {
        setError("Payment could not be started.");
        return;
      }
      setClientSecret(data.paymentIntent);
      setPaymentIntentId(data.paymentIntentId);
    } catch (err) {
      setError(apiError(err, "Could not start payment."));
    } finally {
      setPaying(false);
    }
  }

  return (
    <AuthSplit
      kicker="Venue valet"
      headline={venue ? venue.name : "Book at your venue"}
      support="Enter the venue code, or open the link you were given. Payment is the next step."
      alignTop
    >
      <div className="auth-card auth-card--wide">
        <form onSubmit={onCode}>
          <label className="field">
            <span>Venue code</span>
            <input value={code} onChange={(event) => setCode(event.target.value.toUpperCase())} autoComplete="off" />
          </label>
          <button type="submit" className="btn btn-primary" disabled={loading}>
            {loading ? "Checking…" : "Continue"}
          </button>
        </form>

        {error ? (
          <div className="banner banner-error" role="alert">
            {error}
          </div>
        ) : null}
        {venue ? (
          <>
            <p className="lede">{venue.discountSummary}. No travel charge at this venue.</p>
            {venue.bayInstructions ? <p>{venue.bayInstructions}</p> : null}
            <p>
              <a href={`prismaclient://v/${venue.slug}`}>Open in the app</a>
            </p>
            {venue.valetDays.length === 0 ? <p>No open valet days yet.</p> : null}
            <form onSubmit={onQuote}>
              <label className="field">
                <span>Your name</span>
                <input value={name} onChange={(event) => setName(event.target.value)} autoComplete="name" required />
              </label>
              <label className="field">
                <span>Email</span>
                <input
                  type="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  autoComplete="email"
                  required
                />
              </label>
              <label className="field">
                <span>Phone</span>
                <input
                  type="tel"
                  value={phone}
                  onChange={(event) => setPhone(event.target.value)}
                  autoComplete="tel"
                  required
                />
              </label>
              <label className="field">
                <span>Valet day</span>
                <select
                  value={dayId}
                  onChange={(event) => {
                    setDayId(event.target.value);
                    setServiceName("");
                    setSlot("");
                    setQuote(null);
                  }}
                >
                  <option value="">Choose a day</option>
                  {venue.valetDays.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.date} {item.startTime}–{item.endTime} · {item.slotsRemaining} left
                    </option>
                  ))}
                </select>
              </label>
              {day ? (
                <div>
                  <p className="field-label">Times</p>
                  {slotsLoading ? <p className="muted">Checking times…</p> : null}
                  {slotsError ? (
                    <div className="banner banner-error" role="alert">
                      {slotsError}
                    </div>
                  ) : null}
                  {!slotsLoading && !slotsError && timeSlots.length === 0 ? (
                    <p className="muted">No times left on this valet day.</p>
                  ) : null}
                  {timeSlots.length > 0 ? (
                    <div className="slot-grid">
                      {timeSlots.map((item) => (
                        <button
                          key={`${item.startTime}-${item.endTime}`}
                          type="button"
                          className={`slot-btn${slot === item.startTime ? " is-selected" : ""}`}
                            onClick={() => {
                              setSlot(item.startTime);
                              setQuote(null);
                              setError(null);
                            }}
                        >
                          {formatClock(item.startTime)}
                        </button>
                      ))}
                    </div>
                  ) : null}
                  {slot ? <p className="muted">Selected {formatClock(slot)}.</p> : null}
                </div>
              ) : null}
              <label className="field">
                <span>Service</span>
                <select value={serviceName} onChange={(event) => setServiceName(event.target.value)}>
                  <option value="">Choose a service</option>
                  {services.map((service) => (
                    <option key={service.name} value={service.name}>
                      {service.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="pref-row">
                <span>SUV, MPV, or van</span>
                <input type="checkbox" checked={isSuv} onChange={(event) => setIsSuv(event.target.checked)} />
              </label>
              <label className="field">
                <span>Registration</span>
                <input value={registration} onChange={(event) => setRegistration(event.target.value.toUpperCase())} />
              </label>
              <button type="submit" className="btn btn-primary" disabled={quoting || !dayId || !serviceName || !slot}>
                {quoting ? "Pricing…" : "See price"}
              </button>
            </form>
            {quote ? (
              <div>
                <dl className="meta">
                  <div>
                    <dt>Contact</dt>
                    <dd>
                      {name} · {email}
                      {phone ? ` · ${phone}` : ""}
                    </dd>
                  </div>
                </dl>
                <p>Service {formatMoney(quote.sticker_inc_vat)}</p>
                {quote.suv_surcharge_inc_vat > 0 ? <p>Body type {formatMoney(quote.suv_surcharge_inc_vat)}</p> : null}
                <p>
                  Venue discount {quote.venue_discount_percent}% −{formatMoney(quote.venue_discount_inc_vat)}
                </p>
                <p>Travel {formatMoney(quote.travel_surcharge_inc_vat)}</p>
                <p>
                  <strong>To pay {formatMoney(quote.total_inc_vat)}</strong>
                </p>
                {slot ? <p>Slot {slot}. Leave the car parked. No keys needed.</p> : null}
                {reference ? <p>Booked. Reference {reference}. A confirmation email is on the way.</p> : null}
                <form onSubmit={onPay}>
                  <label className="field">
                    <span>Make</span>
                    <input value={make} onChange={(event) => setMake(event.target.value)} />
                  </label>
                  <label className="field">
                    <span>Model</span>
                    <input value={model} onChange={(event) => setModel(event.target.value)} />
                  </label>
                  <label className="field">
                    <span>Colour</span>
                    <input value={color} onChange={(event) => setColor(event.target.value)} />
                  </label>
                  <label className="field">
                    <span>Year</span>
                    <input value={year} onChange={(event) => setYear(event.target.value)} inputMode="numeric" />
                  </label>
                  <label className="field">
                    <span>Where the car will be</span>
                    <input value={locationNote} onChange={(event) => setLocationNote(event.target.value)} />
                  </label>
                  <label className="field">
                    <span>Voucher code</span>
                    <input value={voucherCode} onChange={(event) => setVoucherCode(event.target.value.toUpperCase())} />
                  </label>
                  {error ? (
                    <div className="banner banner-error" role="alert">
                      {error}
                    </div>
                  ) : null}
                  <button type="submit" className="btn btn-primary" disabled={paying || !slot}>
                    {paying ? "Starting payment…" : "Pay"}
                  </button>
                </form>
                {clientSecret && paymentIntentId ? (
                  <StripeCheckout clientSecret={clientSecret}>
                    <PaymentForm
                      clientSecret={clientSecret}
                      paymentIntentId={paymentIntentId}
                      returnPath={`/v/${venue.slug}`}
                      onPaid={async (intentId) => {
                        await waitForPayment(intentId);
                        setClientSecret(null);
                      }}
                    />
                  </StripeCheckout>
                ) : null}
              </div>
            ) : null}
          </>
        ) : null}
      </div>
    </AuthSplit>
  );
}
