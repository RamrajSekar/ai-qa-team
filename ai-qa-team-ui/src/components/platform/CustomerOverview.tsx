"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/utils/api";
import type { CustomerUsageMetric, PlatformCustomer, PlatformCustomerPage } from "@/types/platform-admin";

const number = new Intl.NumberFormat("en-US");
const utcDate = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
const aiLabels = { managed_ai_credits: "Managed AI", byok_ai_requests: "BYOK", ai_gen: "AI requests" };
const resourceLabels = { projects: "Projects", stories: "Stories", scenarios: "Scenarios", testcases: "Test cases", team_members: "Additional seats reserved" };

function label(value: string | null) {
  return value ? value.toLowerCase().replaceAll("_", " ").replace(/^./, first => first.toUpperCase()) : "Unavailable";
}

function usageValue(metric: CustomerUsageMetric) {
  if (metric.used === null) return "Unavailable";
  if (metric.unlimited) return `${number.format(metric.used)} / Unlimited`;
  if (metric.limit === null) return `${number.format(metric.used)} used`;
  return `${number.format(metric.used)} / ${number.format(metric.limit)}`;
}

function UsageList({ metrics, labels }: { metrics: Record<string, CustomerUsageMetric>; labels: Record<string, string> }) {
  return <dl className="space-y-1">
    {Object.entries(labels).map(([key, name]) => metrics[key] && <div className="flex flex-wrap justify-between gap-x-3" key={key}>
      <dt className="workspace-row-subtitle">{name}</dt>
      <dd className="whitespace-nowrap font-medium tabular-nums">{usageValue(metrics[key])}</dd>
    </div>)}
  </dl>;
}

function CustomerRow({ customer }: { customer: PlatformCustomer }) {
  const { subscription, owner } = customer;
  const onboarding = customer.setup_status === "PENDING" ? "Account setup pending" : label(customer.onboarding_status);
  return <tr>
    <td className="min-w-44">
      <strong>{customer.name || "Unnamed account"}</strong>
      <p className="workspace-row-subtitle break-all">{customer.account_id}</p>
      {customer.status !== "ACTIVE" && <p className="workspace-row-subtitle">{label(customer.status)}</p>}
    </td>
    <td className="min-w-40">
      <strong>{owner?.name || "Owner name unavailable"}</strong>
      {owner?.email && <p className="workspace-row-subtitle break-all">{owner.email}</p>}
    </td>
    <td className="tabular-nums">{number.format(customer.active_users)}</td>
    <td className="min-w-32">{onboarding}</td>
    <td className="min-w-32">
      {subscription ? <>
        <strong>{label(subscription.plan)}</strong>
        <p className="workspace-row-subtitle">{label(subscription.status)}</p>
        {subscription.billing_status && subscription.billing_status !== subscription.status &&
          <p className="workspace-row-subtitle">Billing {label(subscription.billing_status).toLowerCase()}</p>}
        {subscription.cancel_at ? <p className="workspace-row-subtitle">Cancels {utcDate.format(subscription.cancel_at * 1000)}</p>
          : subscription.paid_until && <p className="workspace-row-subtitle">Paid through {utcDate.format(subscription.paid_until * 1000)}</p>}
      </> : <p className="workspace-row-subtitle">Account billing unavailable</p>}
    </td>
    <td className="min-w-44">
      {subscription ? <>
        <UsageList labels={aiLabels} metrics={subscription.ai_usage} />
        {subscription.ai_period && <p className="workspace-row-subtitle">Resets {utcDate.format(new Date(subscription.ai_period.end))} UTC</p>}
      </> : <span>Unavailable</span>}
    </td>
    <td className="min-w-48">
      {subscription ? <UsageList labels={resourceLabels} metrics={subscription.workspace_usage} /> : <span>Unavailable</span>}
    </td>
  </tr>;
}

export default function CustomerOverview() {
  const [cursors, setCursors] = useState<string[]>([]);
  const [result, setResult] = useState<PlatformCustomerPage | null>(null);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const after = cursors.at(-1);

  useEffect(() => {
    const controller = new AbortController();
    const query = after ? `?after=${encodeURIComponent(after)}` : "";
    apiFetch(`/platform-admin/customers${query}`, { cache: "no-store", signal: controller.signal }).then(response => {
      if (controller.signal.aborted) return;
      if (!response.ok || !Array.isArray(response.data?.items)) {
        setError(response.status === 403 ? "Platform administrator access is required." : "Customers could not be loaded.");
        return;
      }
      setResult(response.data);
    }).catch(() => {
      if (!controller.signal.aborted) setError("Customers could not be loaded.");
    });
    return () => controller.abort();
  }, [after, reload]);

  function refresh() {
    setResult(null);
    setError("");
    setReload(current => current + 1);
  }

  return <section className="workspace-panel" aria-labelledby="platform-customers-title">
    <div className="workspace-panel-header">
      <div>
        <h2 id="platform-customers-title">Customers</h2>
        <p className="workspace-row-subtitle">Active users include the owner and active members. Usage shows units used against the account allowance.</p>
      </div>
      <button className="workspace-button" onClick={refresh} disabled={!result && !error}>Refresh customers</button>
    </div>
    <div className="workspace-panel-body space-y-4">
      {error ? <p className="workspace-empty" role="alert">{error}</p>
        : !result ? <p className="workspace-empty" role="status">Loading customers…</p>
        : result.items.length ? <div className="design-table workspace-table-scroll" role="region" aria-label="Customer account details" tabIndex={0}>
          <table aria-label="Customers">
            <thead><tr>{["Account", "Owner", "Active users", "Onboarding", "Subscription", "AI usage", "Workspace usage"].map(column =>
              <th scope="col" key={column}>{column}</th>)}</tr></thead>
            <tbody>{result.items.map(customer => <CustomerRow key={customer.account_id} customer={customer} />)}</tbody>
          </table>
        </div> : <p className="workspace-empty">No customer accounts on this page.</p>}
      {(cursors.length > 0 || result?.next_cursor) && <nav className="flex flex-wrap items-center gap-3" aria-label="Customer pages">
        <button className="workspace-button" disabled={!cursors.length} onClick={() => { setResult(null); setError(""); setCursors(current => current.slice(0, -1)); }}>Previous</button>
        <span>Page {cursors.length + 1}</span>
        <button className="workspace-button" disabled={!result?.next_cursor} onClick={() => {
          const next = result?.next_cursor;
          if (!next) return;
          setResult(null);
          setError("");
          setCursors(current => [...current, next]);
        }}>Next</button>
      </nav>}
    </div>
  </section>;
}
