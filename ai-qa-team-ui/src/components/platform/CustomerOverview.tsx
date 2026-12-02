"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useAuth } from "@/components/providers/AuthProvider";
import { WorkspaceDialog } from "@/components/ui/workspace-dialog";
import { apiFetch } from "@/utils/api";
import type { CustomerUsageMetric, PlatformCustomer, PlatformCustomerPage } from "@/types/platform-admin";

const number = new Intl.NumberFormat("en-US");
const utcDate = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
const aiLabels = { managed_ai_credits: "Managed AI", byok_ai_requests: "BYOK", ai_gen: "AI requests" };
const resourceLabels = { projects: "Projects", stories: "Stories", scenarios: "Scenarios", testcases: "Test cases", team_members: "Additional seats reserved" };
type PlanFilter = "all" | "free" | "paid";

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
    {Object.entries(labels).map(([key, name]) => metrics[key] && <div className="grid grid-cols-[1fr_auto] items-baseline gap-x-3" key={key}>
      <dt className="workspace-row-subtitle">{name}</dt>
      <dd className="whitespace-nowrap font-medium tabular-nums">{usageValue(metrics[key])}</dd>
    </div>)}
  </dl>;
}

type Subscription = NonNullable<PlatformCustomer["subscription"]>;

function SubscriptionSummary({ subscription }: { subscription: Subscription }) {
  return <>
    <strong>{label(subscription.plan)}</strong>
    <p className="workspace-row-subtitle">{label(subscription.status)}</p>
    {subscription.billing_status && subscription.billing_status !== subscription.status &&
      <p className="workspace-row-subtitle">Billing {label(subscription.billing_status).toLowerCase()}</p>}
    {subscription.cancel_at ? <p className="workspace-row-subtitle">Cancels {utcDate.format(subscription.cancel_at * 1000)}</p>
      : subscription.renews_at ? <p className="workspace-row-subtitle">Renews {utcDate.format(subscription.renews_at * 1000)}</p>
      : subscription.paid_until && <p className="workspace-row-subtitle">Paid through {utcDate.format(subscription.paid_until * 1000)}</p>}
  </>;
}

function CustomerDetails({ subscription, ownerEmail }: {
  subscription: PlatformCustomer["subscription"]; ownerEmail?: string | null;
}) {
  const id = useId();
  const panel = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const pinned = useRef(false);

  function show() {
    const details = panel.current;
    if (!details || !trigger.current) return;
    if (!details.matches(":popover-open")) {
      pinned.current = false;
      details.showPopover();
    }
    const anchor = trigger.current.getBoundingClientRect();
    const { width, height } = details.getBoundingClientRect();
    details.style.left = `${Math.max(12, Math.min(anchor.right - width, window.innerWidth - width - 12))}px`;
    details.style.top = `${anchor.bottom + height <= window.innerHeight - 12 ? anchor.bottom : Math.max(12, anchor.top - height)}px`;
  }

  return <div className="inline-block" onMouseEnter={show} onMouseLeave={() => {
    if (!pinned.current) panel.current?.hidePopover();
  }}>
    <button ref={trigger} type="button" className="workspace-button whitespace-nowrap" popoverTarget={id}
      onClick={event => {
        event.preventDefault();
        if (pinned.current && panel.current?.matches(":popover-open")) {
          panel.current.hidePopover();
          pinned.current = false;
        } else {
          show();
          pinned.current = true;
        }
      }}>View details</button>
    <div ref={panel} id={id} popover="auto" role="region" aria-label="Account details"
      className="fixed inset-auto m-0 max-h-[calc(100dvh-24px)] w-[min(18rem,calc(100vw-24px))] overflow-auto rounded-xl border border-[var(--ws-border)] bg-[var(--ws-surface)] p-4 text-[var(--ws-text)] shadow-lg">
      <div className="mb-2 flex items-center justify-between gap-3">
        <p className="font-semibold">Account details</p>
        <button type="button" className="workspace-button" onClick={() => {
          panel.current?.hidePopover();
          pinned.current = false;
          trigger.current?.focus();
        }}>Close</button>
      </div>
      {ownerEmail && <dl className="mb-3">
        <dt className="workspace-row-subtitle">Owner email</dt>
        <dd className="[overflow-wrap:anywhere]">{ownerEmail}</dd>
      </dl>}
      {subscription ? <>
        <p className="mb-2 border-t border-[var(--ws-border)] pt-3 font-semibold">Subscription</p>
        <SubscriptionSummary subscription={subscription} />
        {subscription.plan && subscription.plan !== "free" && !subscription.cancel_at && !subscription.renews_at &&
          <p className="workspace-row-subtitle">Renewal date unavailable</p>}
        <p className="mb-2 mt-3 border-t border-[var(--ws-border)] pt-3 font-semibold">AI usage</p>
        <UsageList labels={aiLabels} metrics={subscription.ai_usage} />
        {subscription.ai_period && <p className="workspace-row-subtitle mt-1">Resets {utcDate.format(new Date(subscription.ai_period.end))} UTC</p>}
        <p className="mb-2 mt-3 border-t border-[var(--ws-border)] pt-3 font-semibold">Workspace usage</p>
        <UsageList labels={resourceLabels} metrics={subscription.workspace_usage} />
      </> : <p className="workspace-row-subtitle">Account billing unavailable</p>}
    </div>
  </div>;
}

function CustomerRow({ customer, showActions, ownAccount, onChangeAccess }: {
  customer: PlatformCustomer; showActions: boolean; ownAccount: boolean; onChangeAccess: () => void;
}) {
  const { subscription, owner } = customer;
  const onboarding = customer.setup_status === "PENDING" ? "Account setup pending" : label(customer.onboarding_status);
  return <tr>
    <td className="min-w-32">
      <strong>{customer.name || "Unnamed account"}</strong>
      {customer.status !== "ACTIVE" && <p className="workspace-row-subtitle">{label(customer.status)}</p>}
    </td>
    <td className="min-w-40">
      <strong>{owner?.name || "Owner name unavailable"}</strong>
    </td>
    <td className="whitespace-nowrap">{customer.created_at ? utcDate.format(new Date(customer.created_at)) : "Unavailable"}</td>
    <td className="tabular-nums">{number.format(customer.active_users)}</td>
    <td className="min-w-32">{onboarding}</td>
    <td className="min-w-32">
      {subscription ? <SubscriptionSummary subscription={subscription} /> : <p className="workspace-row-subtitle">Account billing unavailable</p>}
    </td>
    <td>{subscription || owner?.email ? <CustomerDetails subscription={subscription} ownerEmail={owner?.email} /> : "Unavailable"}</td>
    {showActions && <td className="whitespace-nowrap">
      {!ownAccount && (customer.can_revoke || customer.status === "REVOKED") ?
        <button className="workspace-button" onClick={onChangeAccess}>
          {customer.status === "REVOKED" ? "Restore access" : "Revoke access"}
        </button> : <span className="workspace-row-subtitle">{ownAccount ? "Your account" : "Unavailable"}</span>}
    </td>}
  </tr>;
}

export default function CustomerOverview() {
  const { user } = useAuth();
  const showActions = user?.platform_role === "OWNER";
  const [plan, setPlan] = useState<PlanFilter>("all");
  const [cursors, setCursors] = useState<string[]>([]);
  const [result, setResult] = useState<PlatformCustomerPage | null>(null);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [target, setTarget] = useState<PlatformCustomer | null>(null);
  const [actionError, setActionError] = useState("");
  const [saving, setSaving] = useState(false);
  const restore = target?.status === "REVOKED";
  const after = cursors.at(-1);

  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams();
    if (after) query.set("after", after);
    if (plan !== "all") query.set("plan", plan);
    apiFetch(`/platform-admin/customers?${query}`, { cache: "no-store", signal: controller.signal }).then(response => {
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
  }, [after, plan, reload]);

  function refresh() {
    setResult(null);
    setError("");
    setReload(current => current + 1);
  }

  async function changeAccess() {
    if (!target || saving) return;
    setSaving(true);
    setActionError("");
    try {
      const response = await apiFetch(`/platform-admin/customers/${encodeURIComponent(target.account_id)}/access/${restore ? "restore" : "revoke"}`, { method: "PATCH" });
      if (!response.ok) {
        setActionError(typeof response.data?.detail === "string" ? response.data.detail : "Account access could not be changed.");
        return;
      }
      setTarget(null);
      refresh();
    } catch {
      setActionError("Account access could not be confirmed. Refresh customers to check the current status.");
    } finally {
      setSaving(false);
    }
  }

  return <section className="workspace-panel" aria-labelledby="platform-customers-title">
    <div className="workspace-panel-header">
      <div>
        <h2 id="platform-customers-title">Customers</h2>
        <p className="workspace-row-subtitle">Active users include the owner and active members.</p>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2">
          <label htmlFor="customer-plan-filter">Subscription</label>
          <select id="customer-plan-filter" className="workspace-button" value={plan} onChange={event => {
            setPlan(event.target.value as PlanFilter);
            setCursors([]);
            setResult(null);
            setError("");
          }}>
            <option value="all">All plans</option>
            <option value="free">Free</option>
            <option value="paid">Paid</option>
          </select>
        </div>
        <button className="workspace-button" onClick={refresh} disabled={!result && !error}>Refresh customers</button>
      </div>
    </div>
    <div className="workspace-panel-body space-y-4">
      {error ? <p className="workspace-empty" role="alert">{error}</p>
        : !result ? <p className="workspace-empty" role="status">Loading customers…</p>
        : result.items.length ? <div className="design-table workspace-table-scroll" role="region" aria-label="Customer account details" tabIndex={0}>
          <table aria-label="Customers">
            <thead><tr>{["Account", "Owner", "Created", "Active users", "Onboarding", "Subscription", "Details"].map(column =>
              <th scope="col" key={column}>{column}</th>)}{showActions && <th scope="col">Access</th>}</tr></thead>
            <tbody>{result.items.map(customer => <CustomerRow key={customer.account_id} customer={customer} showActions={showActions}
              ownAccount={customer.account_id === user?.account_id} onChangeAccess={() => { setActionError(""); setTarget(customer); }} />)}</tbody>
          </table>
        </div> : <p className="workspace-empty">No customer accounts match this filter.</p>}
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
    <WorkspaceDialog open={target !== null} busy={saving} onClose={() => setTarget(null)} title={restore ? "Restore account access" : "Revoke account access"}>
      <h2 className="pr-6">{restore ? "Restore account access" : "Revoke account access"}</h2>
      <p className="mt-2">{restore
        ? `Members of ${target?.name || "this account"} will regain access.`
        : `Members of ${target?.name || "this account"} will lose access. Account data and billing history are preserved.`}</p>
      {actionError && <p className="mt-3" role="alert">{actionError}</p>}
      <div className="mt-6 flex flex-wrap justify-end gap-2">
        <button className="workspace-button" onClick={() => setTarget(null)} disabled={saving}>Cancel</button>
        <button className={`workspace-button ${restore ? "workspace-primary" : "workspace-danger"}`} onClick={changeAccess} disabled={saving}>
          {saving ? "Saving…" : restore ? "Restore access" : "Revoke access"}
        </button>
      </div>
    </WorkspaceDialog>
  </section>;
}
