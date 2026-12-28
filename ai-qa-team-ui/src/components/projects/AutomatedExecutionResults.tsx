"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch } from "@/utils/api";
import { DesignBadge } from "./DesignWorkspace";
import ManualSnapshotDialog from "./ManualSnapshotDialog";

type Case = { testcase_id: string; issues: string[]; specification: { case: {
  title: string; procedure: { instruction: string; expected: string }[]; assertions?: string[];
} } };
type CaseRun = {
  verdict: string | null; checks: Record<string, string>; reason?: string;
  step_reasons?: Record<string, string>; automatic_snapshot_available?: boolean;
};

export interface AutomatedExecution {
  execution_id: string;
  manifest_digest: string;
  lifecycle: string;
  can_run?: boolean;
  can_change_mode?: boolean;
  can_clone?: boolean;
  browser_hold?: { closes_at: string; close_requested: boolean } | null;
  case_runs: CaseRun[];
  manifest: {
    title: string; release_cycle: string; mode: "automated"; browser: string; browserstack_connection?: "managed" | "own";
    environment: { name?: string; env_type?: string; env_id: string; base_url: string; headed?: boolean };
    cases: Case[];
  };
}

function label(value: string) {
  const text = value.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export default function AutomatedExecutionResults({ projectId, execution, reload }: {
  projectId: string; execution: AutomatedExecution; reload: (signal?: AbortSignal) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [snapshotCaseId, setSnapshotCaseId] = useState<string>();
  const active = ["queued", "running", "cancelling"].includes(execution.lifecycle);
  const root = `/projects/${encodeURIComponent(projectId)}`;
  const { manifest } = execution;
  const browserLabel = manifest.browser === "local" ? "Local Chrome" : manifest.browser === "device"
    ? "Bring Your Own Device" : manifest.browserstack_connection === "own" ? "Bring Your Own BrowserStack" : "Managed BrowserStack";
  const checkedCases = execution.case_runs.filter(run => Object.values(run.checks).some(check => check !== "not_run")).length;
  const attentionCases = execution.case_runs.filter(run => run.verdict === "needs_review" || run.verdict === "blocked").length;
  const hasUnreadyCases = manifest.cases.some(item => item.issues.length > 0);
  // The worker processes the first case without a verdict and queues the next one after recording it.
  const activeCaseIndex = execution.lifecycle === "running" || execution.lifecycle === "cancelling"
    ? execution.case_runs.findIndex(run => run.verdict === null) : -1;
  const executionStatus = execution.browser_hold ? "Browser Open"
    : execution.lifecycle === "running" ? "In Progress" : label(execution.lifecycle);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        await reload(AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]));
        if (!controller.signal.aborted) setError("");
      } catch {
        if (!controller.signal.aborted) setError("Could not refresh browser results.");
      }
      if (!controller.signal.aborted) timer = setTimeout(() => void refresh(), 2000);
    }
    timer = setTimeout(() => void refresh(), 1000);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [active, reload]);

  async function control(action: "start" | "cancel" | "close-browser") {
    setBusy(true);
    setError("");
    try {
      const result = await apiFetch(`${root}/test-results/executions/${encodeURIComponent(execution.execution_id)}/${action}`,
        { method: "POST", signal: AbortSignal.timeout(12000),
          body: action === "start" ? JSON.stringify({ manifest_digest: execution.manifest_digest }) : undefined });
      if (!result.ok) throw new Error(typeof result.data?.detail === "string" ? result.data.detail : "Execution request failed.");
      await reload(AbortSignal.timeout(8000));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Execution request could not be confirmed.");
    } finally {
      setBusy(false);
    }
  }

  return <>
    <section className="space-y-2">
      <div className="design-record-heading"><h2 className="text-xl font-semibold">{manifest.title}</h2><DesignBadge>{executionStatus}</DesignBadge></div>
      <p className="whitespace-pre-wrap">Release / Cycle: {manifest.release_cycle}</p>
      <p>Automated · {browserLabel} · {checkedCases}/{manifest.cases.length} cases with step results{attentionCases > 0 ? ` · ${attentionCases} need attention` : ""}</p>
      <p className="break-all">{manifest.environment.name || manifest.environment.env_type || manifest.environment.env_id} · {manifest.environment.base_url}</p>
      {manifest.browser === "local" && <p className="workspace-metadata">
        {manifest.environment.headed ? "Visible Chrome window on the worker’s desktop" : "Headless Chrome"}
      </p>}
      {execution.lifecycle === "queued" && manifest.browser === "local" && <p>Waiting for the Local Chrome worker to pick up this execution.</p>}
      {execution.lifecycle === "queued" && manifest.browser === "device" && <p>Waiting for the paired device.</p>}
      {execution.can_run && execution.lifecycle === "not_started" && <button className="workspace-button workspace-primary"
        type="button" disabled={busy} onClick={() => void control("start")}>{hasUnreadyCases ? "Run ready cases" : "Run automation"}</button>}
      {execution.browser_hold && <p role="status">
        {execution.browser_hold.close_requested ? "Closing Chrome…" : "Steps finished. Chrome closes automatically after the inspection window."}
      </p>}
      {execution.can_run && execution.browser_hold && <button className="workspace-button" type="button"
        disabled={busy || execution.browser_hold.close_requested} onClick={() => void control("close-browser")}>Close browser</button>}
      {execution.can_run && !execution.browser_hold && (execution.lifecycle === "queued" || execution.lifecycle === "running") && <button className="workspace-button"
        type="button" disabled={busy} onClick={() => void control("cancel")}>Cancel automation</button>}
      {error && <p role="alert">{error}</p>}
    </section>
    <div className="workspace-table-scroll design-table" role="region" aria-label="Automated execution cases" tabIndex={0}>
      <table><thead><tr><th className="font-bold">Test case</th><th className="font-bold">Result</th><th className="font-bold">Steps and checks</th></tr></thead>
        <tbody>{manifest.cases.map((item, index) => {
          const run = execution.case_runs[index];
          const caseIsActive = index === activeCaseIndex;
          const caseStatus = caseIsActive ? executionStatus : label(run?.verdict || "not_run");
          const pendingCheckLabel = caseIsActive ? "Awaiting result" : "Not run";
          return <tr key={item.testcase_id}>
            <td>{item.specification.case.title}</td>
            <td><DesignBadge>{caseStatus}</DesignBadge>{run?.reason && <p>{run.reason}</p>}
              {execution.lifecycle === "completed" && !item.issues.length &&
                ["failed", "blocked", "needs_review"].includes(run?.verdict || "") &&
                <button type="button" className="workspace-button mt-2" onClick={() => setSnapshotCaseId(item.testcase_id)}>
                  {run.automatic_snapshot_available ? "View failure snapshot" : "Attach or view snapshots"}
                </button>}
            </td>
            <td>
              {item.issues.length > 0 && <ul className="list-disc pl-5">{item.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
              {item.issues.length > 0 && <Link className="design-source-link" href={`${root}/testcases?edit=${encodeURIComponent(item.testcase_id)}`}>Review or edit case</Link>}
              {run?.verdict === "needs_review" && !item.issues.length && !run.reason && !Object.keys(run.step_reasons || {}).length &&
                <p>The browser could not confirm a required step or expected result. Review the first step marked Needs review.</p>}
              <details open={run?.step_reasons && Object.keys(run.step_reasons).length > 0}><summary>Step results</summary>
                <ol className="list-decimal space-y-2 pl-5">{item.specification.case.procedure.map((step, stepIndex) => <li key={stepIndex}>
                  <p>{step.instruction}</p><p>Expected: {step.expected}</p><p>{run?.checks[`step:${stepIndex}`] ? label(run.checks[`step:${stepIndex}`]) : pendingCheckLabel}</p>
                  {run?.step_reasons?.[`step:${stepIndex}`] && <p>{run.step_reasons[`step:${stepIndex}`]}</p>}
                </li>)}</ol>
                {item.specification.case.assertions?.map((assertion, assertionIndex) => <p key={assertionIndex}>
                  {assertion} · {run?.checks[`assertion:${assertionIndex}`] ? label(run.checks[`assertion:${assertionIndex}`]) : pendingCheckLabel}
                </p>)}
              </details>
            </td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    {snapshotCaseId && <ManualSnapshotDialog base={`${root}/test-results/executions/${encodeURIComponent(execution.execution_id)}`}
      initialRunId="" results={[]} caseId={snapshotCaseId} onClose={() => setSnapshotCaseId(undefined)} />}
    <Link className="design-back-link" href={`${root}/test-execution`}>All test executions</Link>
  </>;
}
