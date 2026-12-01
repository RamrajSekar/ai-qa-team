"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { useAuth } from "@/components/providers/AuthProvider";
import { apiFetch } from "@/utils/api";

interface BillingStatus {
  hosted_domains: {checkout: string; portal: string; invoice?: string};
  checkout_available: boolean; portal_available: boolean; test_mode: boolean; state: string; paid_until?: number;
  pending?: {request_id: string; plan: "team" | "business"; state: string} | null;
  upgrade_available?: boolean;
  upgrade_pending?: "SUBMITTING" | "AWAITING_PAYMENT" | "UNKNOWN" | null;
  cancel_at_period_end?: boolean;
  cancel_available?: boolean;
}

interface UpgradeQuote {
  quote_id: string;
  amount_due: number;
  monthly_cents: number;
  renews_at: number;
}

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const billingDate = (value: number) => new Date(value * 1000).toLocaleDateString();
export type PlanTileAction = (plan: "team" | "business", isCurrent: boolean) => ReactNode;

export default function BillingActions({ onRefresh, renderPlans }: {
  onRefresh?: () => void;
  renderPlans: (action: PlanTileAction) => ReactNode;
}) {
  const { user } = useAuth();
  const [status, setStatus] = useState<BillingStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshNotice, setRefreshNotice] = useState("");
  const [error, setError] = useState("");
  const [quote, setQuote] = useState<UpgradeQuote | null>(null);
  const [requests, setRequests] = useState<Partial<Record<"team" | "business", string>>>({});
  const admin = user?.account_role === "OWNER" || user?.account_role === "ADMIN";
  const read = useCallback((signal?: AbortSignal) => apiFetch("/account/billing", {cache: "no-store", signal}), []);
  const applyStatus = useCallback((response: Awaited<ReturnType<typeof apiFetch>>) => {
    if (!response.ok || !response.data || typeof response.data.checkout_available !== "boolean") return null;
    const next: BillingStatus = response.data;
    setStatus(next);
    return next;
  }, []);
  const load = useCallback(async () => applyStatus(await read()), [read, applyStatus]);
  async function refresh() {
    const next = await load();
    if (!next) throw new Error("Billing status could not be refreshed.");
    onRefresh?.();
    return next;
  }
  async function refreshBillingStatus() {
    setRefreshing(true);
    setBusy(true);
    setRefreshNotice("");
    try {
      const next = await refresh();
      setError("");
      setRefreshNotice(next.upgrade_pending || next.pending
        ? "Billing status refreshed."
        : "Billing status refreshed. No billing request is pending.");
    } catch {
      setError("Billing status could not be refreshed. Try again.");
    } finally {
      setRefreshing(false);
      setBusy(false);
    }
  }
  useEffect(() => { const controller = new AbortController(); void read(controller.signal).then(response => {if (!controller.signal.aborted) applyStatus(response);}).catch(() => {}); return () => controller.abort(); }, [read, applyStatus]);
  async function action(kind: "portal" | "portal/cancel" | "checkout", plan?: "team" | "business", resume?: string) {
    setBusy(true); setError("");
    setRefreshNotice("");
    const requestId = plan ? resume || requests[plan] || crypto.randomUUID().replaceAll("-", "") : undefined;
    if (plan && requestId) setRequests(current => ({...current, [plan]: requestId}));
    try {
      const response = await apiFetch(`/account/billing/${kind}`, {method: "POST", retry: true,
        ...(plan ? {body: JSON.stringify({plan, request_id: requestId})} : {})});
      if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Billing could not be confirmed. Refresh status before trying again.");
      const url = new URL(response.data.url);
      if (url.protocol !== "https:" || url.hostname !== (plan ? status?.hosted_domains.checkout : status?.hosted_domains.portal) || url.username || url.password || url.port && url.port !== "443") throw new Error("Billing returned an invalid page.");
      window.location.assign(url.href);
    } catch (failure) { setError(failure instanceof Error ? failure.message : "Billing is temporarily unavailable."); await load().catch(() => {}); }
    finally { setBusy(false); }
  }
  async function runUpgrade(step: "quote" | "confirm" | "payment") {
    setBusy(true);
    setError("");
    setRefreshNotice("");
    if (step !== "payment") setQuote(null);
    try {
      const response = await apiFetch(`/account/billing/upgrade/${step}`, { method: "POST", retry: true,
        ...(step === "confirm" && quote ? { body: JSON.stringify({ quote_id: quote.quote_id }) } : {}) });
      if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "The upgrade could not be confirmed.");
      if (step === "quote") {
        setQuote(response.data);
      } else if (response.data?.payment_url) {
        const url = new URL(response.data.payment_url);
        if (url.protocol !== "https:" || url.hostname !== status?.hosted_domains.invoice || url.username || url.password || url.port && url.port !== "443") {
          throw new Error("Billing returned an invalid payment page.");
        }
        window.location.assign(url.href);
      } else {
        await refresh();
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "The upgrade could not be confirmed.");
      await load().catch(() => {});
    } finally {
      setBusy(false);
    }
  }

  const tileAction: PlanTileAction = (plan, isCurrent) => {
    if (!status || !admin) return null;
    if (isCurrent && status.cancel_at_period_end && status.state === "active" && status.paid_until) {
      return <p role="status">Cancellation is scheduled for {billingDate(status.paid_until)}. Your current plan stays active until then.</p>;
    }
    if (isCurrent && status.cancel_available && !status.upgrade_pending) {
      return <button type="button" className="lp-button lp-secondary" disabled={busy} onClick={() => void action("portal/cancel")}>Cancel subscription</button>;
    }
    const pending = status.pending;
    if (pending) {
      return pending.plan === plan && <button type="button" className="lp-button lp-secondary" disabled={busy}
        onClick={() => void action("checkout", plan, pending.request_id)}>Resume saved checkout</button>;
    }
    if (status.checkout_available) {
      return <button type="button" className="lp-button lp-secondary" disabled={busy} onClick={() => void action("checkout", plan)}>
        {status.test_mode ? "Test " : "Choose "}{plan === "team" ? "Team" : "Business"} checkout
      </button>;
    }
    if (plan !== "business") return null;
    if (status.upgrade_pending) return <div>
      <p role="status">{status.upgrade_pending === "UNKNOWN" ? "The saved upgrade requires billing review." : "The Business upgrade is pending. Team stays active until payment and the upgrade are confirmed."}</p>
      {status.upgrade_pending === "AWAITING_PAYMENT" && <button type="button" className="lp-button lp-secondary" disabled={busy} onClick={() => void runUpgrade("payment")}>Check upgrade payment</button>}
    </div>;
    if (!status.upgrade_available) return null;
    if (!quote) return <button type="button" className="lp-button lp-secondary" disabled={busy} onClick={() => void runUpgrade("quote")}>Review Business upgrade</button>;
    return <section aria-label="Business upgrade quote">
      <p><strong>{usd.format(quote.amount_due / 100)} today</strong> for the remainder of this billing period.</p>
      <p>Renews on {billingDate(quote.renews_at)} at {usd.format(quote.monthly_cents / 100)}/month. Business starts after Stripe confirms payment.</p>
      <div className="repository-actions">
        <button type="button" className="lp-button lp-secondary" disabled={busy} onClick={() => void runUpgrade("confirm")}>Confirm Business upgrade</button>
        <button type="button" className="lp-button lp-secondary" disabled={busy} onClick={() => setQuote(null)}>Close quote</button>
      </div>
    </section>;
  };

  const showBilling = status && admin && (status.checkout_available || status.portal_available || status.pending
    || status.upgrade_available || status.upgrade_pending || status.cancel_at_period_end);
  return <>{renderPlans(tileAction)}{showBilling && <section className="lp-pricing-extras" aria-label="Account billing">
    <h2>Account billing</h2>
    {status.test_mode && <p className="lp-note">Test environment. No live payment is collected.</p>}
    {status.state === "review_required" || status.state === "past_due" ? <p role="status">Billing needs attention. Existing records and manual review remain available.</p> : null}
    {status.portal_available && <button type="button" className="lp-button lp-secondary" disabled={busy} onClick={() => void action("portal")}>Manage billing</button>}
    <p className="lp-note">Monthly account subscription. No automatic overages. Add-ons cannot be purchased yet.</p>
    {error && <p role="alert">{error}</p>}
    {refreshNotice && <p role="status">{refreshNotice}</p>}
    {(error || status.upgrade_pending) && <button type="button" className="lp-button lp-secondary" disabled={busy} onClick={() => void refreshBillingStatus()}>{refreshing ? "Refreshing billing status…" : "Refresh billing status"}</button>}
  </section>}</>;
}
