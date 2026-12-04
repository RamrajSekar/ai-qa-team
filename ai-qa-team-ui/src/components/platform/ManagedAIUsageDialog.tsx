"use client";

import { useEffect, useState } from "react";
import { WorkspaceDialog } from "@/components/ui/workspace-dialog";
import type { PlatformCustomer } from "@/types/platform-admin";
import { apiFetch } from "@/utils/api";

type ManagedRun = {
  usage_id: string;
  project_id: string;
  operation_type: string;
  model?: string | null;
  story_id?: string;
  scenario_id?: string;
  started_at: string;
  status: string;
  input_tokens?: number | null;
  output_tokens?: number | null;
  total_tokens?: number | null;
  reservation: { state: string; reserved_micro_usd: number; actual_micro_usd?: number | null } | null;
};

const operationLabels: Record<string, string> = {
  STORY_ANALYSIS: "Story analysis",
  SCENARIO_DESIGN: "Scenario generation",
  TEST_DESIGN: "Test case generation",
  CONFIGURATION_VALIDATION: "Connection validation",
  KNOWLEDGE_ASK: "Ask AI",
};
const utc = new Intl.DateTimeFormat("en-US", { dateStyle: "short", timeStyle: "short", timeZone: "UTC" });
const tokens = new Intl.NumberFormat("en-US");
const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 6 });
const formatTokens = (value?: number | null) => value == null ? "—" : tokens.format(value);
const formatCost = (value?: number | null) => value == null ? "—" : usd.format(value / 1_000_000);
const readable = (value: string) => value.toLowerCase().replaceAll("_", " ").replace(/^./, first => first.toUpperCase());

export default function ManagedAIUsageDialog({ customer, onClose }: { customer: PlatformCustomer; onClose: () => void }) {
  const [items, setItems] = useState<ManagedRun[] | null>(null);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const accountId = customer.account_id;

  useEffect(() => {
    const controller = new AbortController();
    apiFetch(`/platform-admin/customers/${encodeURIComponent(accountId)}/managed-ai`, {
      cache: "no-store", signal: controller.signal,
    }).then(response => {
      if (controller.signal.aborted) return;
      if (response.ok && Array.isArray(response.data?.items)) setItems(response.data.items);
      else setError(true);
    }).catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [accountId, attempt]);

  const title = `${customer.name || "Unnamed account"} · Managed AI usage`;
  return <WorkspaceDialog open onClose={onClose} title={title} className="workspace-dialog-wide">
    <h2 className="pr-8">{title}</h2>
    <p className="workspace-row-subtitle mb-4">Latest 25 Managed AI requests for this account. Times in UTC.</p>
    {error ? <div role="alert" className="workspace-empty">
      <p>Managed AI activity could not be loaded.</p>
      <button type="button" className="workspace-button mt-2" onClick={() => { setError(false); setAttempt(value => value + 1); }}>Retry</button>
    </div> : !items ? <p role="status" className="workspace-empty">Loading Managed AI activity…</p>
      : !items.length ? <p className="workspace-empty">No Managed AI activity recorded for this account.</p>
      : <div className="design-table workspace-table-scroll max-h-[60vh] overflow-auto" role="region" tabIndex={0} aria-label="Managed AI activity">
        <table aria-label="Managed AI requests">
          <thead><tr>{["Time", "Operation", "Model", "Tokens", "Spend"].map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
          <tbody>{items.map(run => <tr key={run.usage_id}>
            <td className="whitespace-nowrap"><time dateTime={run.started_at}>{utc.format(new Date(run.started_at))}</time></td>
            <td className="min-w-36">
              <strong>{operationLabels[run.operation_type] || readable(run.operation_type)}</strong>
              <p className="workspace-row-subtitle">{run.project_id} · {readable(run.status)}</p>
              {run.story_id && <p className="workspace-row-subtitle">Story {run.story_id}</p>}
              {run.scenario_id && <p className="workspace-row-subtitle">Scenario {run.scenario_id}</p>}
            </td>
            <td className="min-w-28 break-all">{run.model || "—"}</td>
            <td className="whitespace-nowrap tabular-nums">
              <strong>{formatTokens(run.total_tokens)} total</strong>
              <p className="workspace-row-subtitle">{formatTokens(run.input_tokens)} in / {formatTokens(run.output_tokens)} out</p>
            </td>
            <td className="whitespace-nowrap tabular-nums">{run.reservation ? <>
              <strong>{readable(run.reservation.state)}</strong>
              <p className="workspace-row-subtitle">{formatCost(run.reservation.reserved_micro_usd)} initial reserve</p>
              {run.reservation.actual_micro_usd != null && <p className="workspace-row-subtitle">{formatCost(run.reservation.actual_micro_usd)} actual cost</p>}
            </> : "No reservation"}</td>
          </tr>)}</tbody>
        </table>
      </div>}
  </WorkspaceDialog>;
}
