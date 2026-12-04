"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Activity, Eye, Mail, ShieldBan, ShieldCheck, Trash2 } from "lucide-react";
import ManagedAIUsageDialog from "./ManagedAIUsageDialog";
import { useAuth } from "@/components/providers/AuthProvider";
import { WorkspaceDialog } from "@/components/ui/workspace-dialog";
import { apiFetch } from "@/utils/api";
import type { CustomerUsageMetric, PlatformCustomer, PlatformCustomerPage } from "@/types/platform-admin";
import styles from "./CustomerOverview.module.css";

const number = new Intl.NumberFormat("en-US");
const utcDate = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
const aiLabels = { managed_ai_credits: "Managed AI", byok_ai_requests: "BYOK", ai_gen: "AI requests" };
const resourceLabels = { projects: "Projects", stories: "Stories", scenarios: "Scenarios", testcases: "Test cases", team_members: "Additional seats reserved" };
const paidPlans = new Set(["team", "business", "enterprise"]);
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

function SubscriptionSummary({ subscription, includeBillingDetails = false }: {
  subscription: Subscription; includeBillingDetails?: boolean;
}) {
  return <>
    <strong>{label(subscription.plan)}</strong>
    <p className="workspace-row-subtitle">{label(subscription.status)}</p>
    {includeBillingDetails && subscription.billing_status && subscription.billing_status !== subscription.status &&
      <p className="workspace-row-subtitle">Billing {label(subscription.billing_status).toLowerCase()}</p>}
    {subscription.cancel_at ? <p className="workspace-row-subtitle">Cancels {utcDate.format(subscription.cancel_at * 1000)}</p>
      : subscription.renews_at && <p className="workspace-row-subtitle">Renews {utcDate.format(subscription.renews_at * 1000)}</p>}
    {includeBillingDetails && subscription.paid_until &&
      <p className="workspace-row-subtitle">Paid through {utcDate.format(subscription.paid_until * 1000)}</p>}
  </>;
}

function CustomerDetails({ accountName, subscription, ownerEmail }: {
  accountName: string; subscription: PlatformCustomer["subscription"]; ownerEmail?: string | null;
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
    <button ref={trigger} type="button" className={styles.iconButton} popoverTarget={id} aria-label="View details" title="View details"
      onClick={event => {
        event.preventDefault();
        if (pinned.current && panel.current?.matches(":popover-open")) {
          panel.current.hidePopover();
          pinned.current = false;
        } else {
          show();
          pinned.current = true;
        }
      }}><Eye size={17} aria-hidden="true" /></button>
    <div ref={panel} id={id} popover="auto" role="region" aria-labelledby={`${id}-title`} className={styles.detailsPanel}>
      <div className={styles.detailsHeader}>
        <h3 id={`${id}-title`} className={styles.detailsTitle}>{accountName}</h3>
        <button type="button" className="workspace-button shrink-0" onClick={() => {
          panel.current?.hidePopover();
          pinned.current = false;
          trigger.current?.focus();
        }}>Close</button>
      </div>
      {ownerEmail && <p className={styles.detailsEmail}>
        <Mail size={15} aria-hidden="true" />
        <span><span className="sr-only">Owner email </span>{ownerEmail}</span>
      </p>}
      <section className={styles.detailsSection}>
        <h4 className={styles.sectionTitle}>Subscription</h4>
        {subscription ? <div>
          <SubscriptionSummary subscription={subscription} includeBillingDetails />
          {subscription.plan && subscription.plan !== "free" && !subscription.cancel_at && !subscription.renews_at &&
            <p className="workspace-row-subtitle">Renewal date unavailable</p>}
        </div> : <p className="workspace-row-subtitle">Account billing unavailable</p>}
      </section>
      {subscription && <>
        <section className={`${styles.detailsSection} ${styles.aiUsage}`}>
          <h4 className={styles.sectionTitle}>AI usage</h4>
          <UsageList labels={aiLabels} metrics={subscription.ai_usage} />
          {subscription.ai_period && <p className="workspace-row-subtitle">Resets {utcDate.format(new Date(subscription.ai_period.end))} UTC</p>}
        </section>
        <section className={`${styles.detailsSection} ${styles.workspaceUsage}`}>
          <h4 className={styles.sectionTitle}>Workspace usage</h4>
          <UsageList labels={resourceLabels} metrics={subscription.workspace_usage} />
        </section>
      </>}
    </div>
  </div>;
}

function CustomerRow({ customer, canManageAccess, ownAccount, onChangeAccess, deletionReady, onDelete, onViewUsage }: {
  customer: PlatformCustomer; canManageAccess: boolean; ownAccount: boolean; onChangeAccess: () => void;
  deletionReady: boolean; onDelete: () => void; onViewUsage: (trigger: HTMLButtonElement) => void;
}) {
  const { subscription, owner } = customer;
  const accountName = customer.name || "Unnamed account";
  const paid = subscription?.plan ? paidPlans.has(subscription.plan) : false;
  const startedAt = subscription?.started_at;
  const recordedActivation = subscription?.activation_recorded_at;
  const date = paid ? (startedAt ? new Date(startedAt * 1000) : recordedActivation ? new Date(recordedActivation) : null)
    : customer.created_at ? new Date(customer.created_at) : null;
  const onboarding = customer.setup_status === "PENDING" ? "Account setup pending" : label(customer.onboarding_status);
  const revoked = customer.status === "REVOKED";
  const accessLabel = revoked ? "Restore access" : "Revoke access";
  const accessUnavailable = ownAccount ? "You cannot change access to your own account."
    : !revoked && !customer.can_revoke ? "Revocation requires a Free plan with no unresolved billing activity." : undefined;
  const deleteUnavailable = ownAccount ? "You cannot delete your own account."
    : !revoked ? "Revoke access before deleting this account."
    : !deletionReady ? "Permanent deletion requires a paused maintenance window." : undefined;
  return <tr>
    <td className="min-w-32">
      <strong>{accountName}</strong>
      {customer.status !== "ACTIVE" && <p className="workspace-row-subtitle">{label(customer.status)}</p>}
    </td>
    <td className="min-w-40">
      <strong>{owner?.name || "Owner name unavailable"}</strong>
    </td>
    <td className="whitespace-nowrap">
      {date ? <time dateTime={date.toISOString()}>{utcDate.format(date)}</time> : "Unavailable"}
      {paid && <p className="workspace-row-subtitle">{!startedAt && recordedActivation ? "Activation recorded" : "Subscription start"}</p>}
    </td>
    <td className={styles.userCount}>{number.format(customer.active_users)}</td>
    <td className="min-w-32">{onboarding}</td>
    <td className="min-w-32">
      {subscription ? <SubscriptionSummary subscription={subscription} /> : <p className="workspace-row-subtitle">Account billing unavailable</p>}
    </td>
    <td>
      <div className={styles.actions}>
        <CustomerDetails accountName={accountName} subscription={subscription} ownerEmail={owner?.email} />
        {canManageAccess && <>
          <button type="button" className={styles.iconButton} aria-label="View AI usage" title="View AI usage"
            onClick={event => onViewUsage(event.currentTarget)}><Activity size={17} aria-hidden="true" /></button>
          <button type="button" className={styles.iconButton} aria-label={accessLabel} aria-disabled={!!accessUnavailable}
            title={accessUnavailable || accessLabel}
            onClick={accessUnavailable ? undefined : onChangeAccess}>
            {revoked ? <ShieldCheck size={17} aria-hidden="true" /> : <ShieldBan size={17} aria-hidden="true" />}
          </button>
          <button type="button" className={styles.iconButton} aria-label="Delete account" aria-disabled={!!deleteUnavailable}
            title={deleteUnavailable || "Delete account"} onClick={deleteUnavailable ? undefined : onDelete}>
            <Trash2 size={17} aria-hidden="true" />
          </button>
        </>}
      </div>
    </td>
  </tr>;
}

function CustomerDeletionDialog({ customer, onClose, onDeleted }: {
  customer: PlatformCustomer; onClose: () => void; onDeleted: () => void;
}) {
  const [review, setReview] = useState<{ digest: string; counts: Record<string, number> } | null>(null);
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const path = `/platform-admin/customers/${encodeURIComponent(customer.account_id)}/deletion`;
  const projects = review?.counts.projects ?? 0;
  const users = review?.counts.users ?? 0;
  const otherRecords = Object.values(review?.counts ?? {}).reduce((total, count) => total + count, 0) - projects - users;

  useEffect(() => {
    const controller = new AbortController();
    apiFetch(path, { cache: "no-store", signal: controller.signal }).then(response => {
      if (controller.signal.aborted) return;
      if (response.ok && response.data?.digest && response.data.counts) setReview(response.data);
      else setError(typeof response.data?.detail === "string" ? response.data.detail : "The account could not be reviewed.");
    }).catch(() => { if (!controller.signal.aborted) setError("The account could not be reviewed."); });
    return () => controller.abort();
  }, [path]);

  async function erase() {
    if (!review || confirmation !== "DELETE" || pending) return;
    setPending(true);
    setError("");
    try {
      const response = await apiFetch(path, { method: "DELETE", body: JSON.stringify({ digest: review.digest }) });
      if (response.ok && response.data?.deleted) {
        onDeleted();
        return;
      }
      setError(typeof response.data?.detail === "string" ? response.data.detail : "Deletion could not be confirmed. Close this dialog and refresh customers.");
    } catch {
      setError("Deletion could not be confirmed. Close this dialog and refresh customers.");
    } finally {
      setPending(false);
      setConfirmation("");
    }
  }

  return <WorkspaceDialog open onClose={onClose} title="Permanently delete account" busy={pending}>
    <h2 className="pr-6">Permanently delete account</h2>
    <p className="mt-2">Delete {customer.name || "this account"} and its customer records. Billing history is retained. This action cannot be undone.</p>
    {error && <p className="mt-3" role="alert">{error}</p>}
    {!review && !error && <p className="mt-3" role="status">Checking account records…</p>}
    {review && <div className="mt-4 space-y-3">
      <dl className="grid grid-cols-3 gap-3">
        <div><dt>Projects</dt><dd className="font-semibold">{number.format(projects)}</dd></div>
        <div><dt>Users</dt><dd className="font-semibold">{number.format(users)}</dd></div>
        <div><dt>Other records</dt><dd className="font-semibold">{number.format(otherRecords)}</dd></div>
      </dl>
      <label className="grid gap-1">Type DELETE to confirm
        <input value={confirmation} onChange={event => setConfirmation(event.target.value)} disabled={pending} autoComplete="off" />
      </label>
    </div>}
    <div className="mt-6 flex flex-wrap justify-end gap-2">
      <button type="button" className="workspace-button" onClick={onClose} disabled={pending}>Cancel</button>
      {review && <button type="button" className="workspace-button workspace-danger" onClick={erase}
        disabled={confirmation !== "DELETE" || pending}>{pending ? "Deleting…" : "Delete permanently"}</button>}
    </div>
  </WorkspaceDialog>;
}

export default function CustomerOverview() {
  const { user } = useAuth();
  const canManageAccess = user?.platform_role === "OWNER";
  const [plan, setPlan] = useState<PlanFilter>("all");
  const [cursors, setCursors] = useState<string[]>([]);
  const [result, setResult] = useState<PlatformCustomerPage | null>(null);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [target, setTarget] = useState<PlatformCustomer | null>(null);
  const [usageTarget, setUsageTarget] = useState<PlatformCustomer | null>(null);
  const usageTrigger = useRef<HTMLButtonElement>(null);
  const [deletionTarget, setDeletionTarget] = useState<PlatformCustomer | null>(null);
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
            <thead><tr>{["Account", "Owner", "Created / started", "Active users", "Onboarding", "Subscription", "Actions"].map(column =>
              <th scope="col" key={column} className={column === "Active users" ? styles.userCount : undefined}>{column}</th>)}</tr></thead>
            <tbody>{result.items.map(customer => <CustomerRow key={customer.account_id} customer={customer} canManageAccess={canManageAccess}
              ownAccount={customer.account_id === user?.account_id} onChangeAccess={() => { setActionError(""); setTarget(customer); }}
              deletionReady={!!result.deletion_ready} onDelete={() => setDeletionTarget(customer)}
              onViewUsage={trigger => { usageTrigger.current = trigger; setUsageTarget(customer); }} />)}</tbody>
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
    {canManageAccess && usageTarget && <ManagedAIUsageDialog customer={usageTarget} onClose={() => {
      setUsageTarget(null);
      requestAnimationFrame(() => usageTrigger.current?.focus());
    }} />}
    {deletionTarget && <CustomerDeletionDialog customer={deletionTarget} onClose={() => setDeletionTarget(null)}
      onDeleted={() => { setDeletionTarget(null); setCursors([]); refresh(); }} />}
  </section>;
}
