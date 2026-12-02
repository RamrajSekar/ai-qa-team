"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@/components/providers/AuthProvider";
import { apiFetch } from "@/utils/api";

const modes = { live: "Live", sandbox: "Sandbox" } as const;
type RevenueMode = keyof typeof modes;
type RevenueTotals = { mrr_cents: number; arr_cents: number; paying_accounts: number };

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const count = new Intl.NumberFormat("en-US");

function RevenueMetrics({ mode }: { mode: RevenueMode }) {
  const [totals, setTotals] = useState<RevenueTotals | null>(null);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    apiFetch(`/platform-admin/revenue?mode=${mode}`, { cache: "no-store", signal: controller.signal }).then(response => {
      if (controller.signal.aborted) return;
      const data = response.data;
      if (!response.ok || data?.mode !== mode || data?.currency !== "usd" ||
          ![data.mrr_cents, data.arr_cents, data.paying_accounts].every(value => Number.isSafeInteger(value) && value >= 0)) {
        setError(true);
        return;
      }
      setTotals(data);
    }).catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [mode, attempt]);

  if (error) return <div className="workspace-empty" role="alert">
    <p>{modes[mode]} revenue could not be loaded.</p>
    <button type="button" className="workspace-button mt-2" onClick={() => {
      setError(false);
      setAttempt(current => current + 1);
    }}>Retry</button>
  </div>;

  if (!totals) return <p className="workspace-empty" role="status">Loading {modes[mode].toLowerCase()} revenue…</p>;

  return <dl className="workspace-metrics my-4">
    <div className="workspace-metric">
      <dt className="workspace-metric-label"><abbr title="Monthly recurring revenue">MRR</abbr></dt>
      <dd className="workspace-metric-value tabular-nums">{usd.format(totals.mrr_cents / 100)}</dd>
    </div>
    <div className="workspace-metric">
      <dt className="workspace-metric-label"><abbr title="Annual recurring revenue">ARR</abbr></dt>
      <dd className="workspace-metric-value tabular-nums">{usd.format(totals.arr_cents / 100)}</dd>
    </div>
    <div className="workspace-metric">
      <dt className="workspace-metric-label">Paying accounts</dt>
      <dd className="workspace-metric-value tabular-nums">{count.format(totals.paying_accounts)}</dd>
    </div>
  </dl>;
}

export default function RevenueOverview() {
  const { user } = useAuth();
  const [mode, setMode] = useState<RevenueMode>("live");
  if (user?.platform_role !== "OWNER") return null;

  return <section className="workspace-panel" aria-labelledby="platform-revenue-title">
    <div className="workspace-panel-header flex-wrap gap-3">
      <div>
        <h2 id="platform-revenue-title">Revenue</h2>
        <p className="workspace-row-subtitle">{mode === "live" ? "Active live subscriptions in a paid period." : "Stripe test subscriptions in a paid period."}</p>
      </div>
      <div className="environment-tabs" role="group" aria-label="Revenue environment">
        {(Object.keys(modes) as RevenueMode[]).map(value => <button
          key={value} type="button" aria-pressed={mode === value} onClick={() => setMode(value)}>{modes[value]}</button>)}
      </div>
    </div>
    <div className="workspace-panel-body"><RevenueMetrics key={mode} mode={mode} /></div>
  </section>;
}
