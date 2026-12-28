"use client";
import { useCallback, useId, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { WorkspaceDialog } from "@/components/ui/workspace-dialog";
import { apiFetch } from "@/utils/api";
import ExecutionEnvironmentFields, { emptyEnvironmentSelection, type EnvironmentSelection } from "./ExecutionEnvironmentFields";
import { DesignBadge } from "./DesignWorkspace";

type SelectedCase = { testcase_id: string; version_id: string; title: string };
type ReadinessCase = Omit<SelectedCase, "title"> & { issues: string[] };
type Mode = "manual" | "automated";

function caseIds(items: SelectedCase[]) {
  return items.map(({ testcase_id, version_id }) => ({ testcase_id, version_id }));
}

export default function CreateManualExecution({ projectId, cases, onClose, automationEnabled = false }: {
  projectId: string; cases: SelectedCase[]; onClose: () => void; automationEnabled?: boolean;
}) {
  const router = useRouter();
  const formId = useId();
  const [title, setTitle] = useState(""); const [release, setRelease] = useState("");
  const [busy, setBusy] = useState(false); const [error, setError] = useState("");
  const [mode, setMode] = useState<Mode>("manual");
  const [selection, setSelection] = useState(emptyEnvironmentSelection);
  const [readiness, setReadiness] = useState<ReadinessCase[]>();
  const [approvals, setApprovals] = useState<ReadinessCase[]>();
  const [excluded, setExcluded] = useState<string[]>([]);
  const [created, setCreated] = useState<Partial<Record<Mode, string>>>({});
  const automated = mode === "automated";
  const root = `/projects/${encodeURIComponent(projectId)}`;
  const included = cases.filter(item => !excluded.includes(item.testcase_id));
  const approved = included.length > 0 && !included.some(item => approvals?.some(row =>
    row.testcase_id === item.testcase_id && row.issues.length > 0));
  const ready = included.filter(item => readiness?.some(row => row.testcase_id === item.testcase_id && !row.issues.length));
  const manualOnly = readiness ? included.filter(item => !ready.includes(item)) : [];
  const split = ready.length > 0 && manualOnly.length > 0;
  const locked = Boolean(created.automated || created.manual);
  const validTitle = Boolean(title.trim() && release.trim());
  const keys = useRef(new Map<string, string>());
  const usedInitialSelection = useRef(false);
  const applySuggestedSelection = useCallback((suggestion: EnvironmentSelection) => {
    if (usedInitialSelection.current) return;
    usedInitialSelection.current = true;
    setSelection(suggestion);
  }, []);

  function reviewHref(testcaseId: string, approvalIssue: boolean) {
    const query = new URLSearchParams({ review: testcaseId });
    if (!approvalIssue && selection.environment_id) {
      query.set("automation", "1");
      query.set("environment", selection.environment_id);
      if (selection.credential_role) query.set("credential_role", selection.credential_role);
    }
    return `${root}/testcases?${query}`;
  }

  async function checkReadiness() {
    setBusy(true); setError("");
    try {
      const response = await apiFetch(`${root}/test-results/automation-readiness`, {
        method: "POST", body: JSON.stringify({ ...selection, cases: caseIds(included) }), signal: AbortSignal.timeout(30000),
      });
      if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Could not check automation readiness.");
      const rows: ReadinessCase[] = response.data.cases;
      if (!Array.isArray(rows) || rows.length !== included.length || !included.every(item => rows.some(row =>
        row.testcase_id === item.testcase_id && row.version_id === item.version_id && Array.isArray(row.issues)))) {
        throw new Error("Could not confirm readiness for all selected cases.");
      }
      setReadiness(rows);
    } catch (failure) { setError(failure instanceof Error ? failure.message : "Could not check automation readiness."); }
    finally { setBusy(false); }
  }

  async function create(target: Mode, items: SelectedCase[]) {
    setBusy(true); setError("");
    const content = { title: title.trim(), release_cycle: release.trim(), cases: caseIds(items),
      ...(target === "automated" ? { ...selection, require_ready: true } : automated ? { environment_id: selection.environment_id } : {}) };
    const fingerprint = JSON.stringify([target, content]);
    const key = keys.current.get(fingerprint) || crypto.randomUUID().replaceAll("-", "");
    keys.current.set(fingerprint, key);
    try {
      const response = await apiFetch(`${root}/test-results/executions${target === "automated" ? "/automated" : ""}`, { method: "POST", body: JSON.stringify({ ...content, idempotency_key: key }), signal: AbortSignal.timeout(30000) });
      if (!response.ok) {
        const detail = response.data?.detail;
        if (Array.isArray(detail?.cases)) {
          const updated: ReadinessCase[] = detail.cases;
          setApprovals(previous => [...(previous || []).filter(row => !updated.some(item => item.testcase_id === row.testcase_id)), ...updated]);
          setReadiness(undefined);
        }
        throw new Error(typeof detail === "string" ? detail : detail?.message || "Execution creation was not confirmed. Retry unchanged content to recover the same execution.");
      }
      const url = `${root}/test-execution?execution=${encodeURIComponent(response.data.execution_id)}`;
      if (split) setCreated(previous => ({ ...previous, [target]: url }));
      else {
        router.push(url);
        onClose();
      }
    } catch (failure) { setError(failure instanceof Error ? failure.message : "Could not create the execution."); }
    finally { setBusy(false); }
  }
  return <WorkspaceDialog open visibleHeader title={automationEnabled ? "Create test execution" : "Create manual test execution"}
    heading="Create Test Execution" description="Pin up to 10 current approved cases." onClose={onClose} busy={busy}
    className="workspace-dialog-wide" actions={<>
      {readiness && !validTitle && <p className="text-sm">Enter an execution title and release or cycle details above.</p>}
      <button type="button" className="workspace-button" disabled={busy} onClick={onClose}>{locked ? "Close" : "Cancel"}</button>
      {!automated && <button type="submit" form={formId} className="workspace-button workspace-primary" disabled={busy || !validTitle || !approved}>Create manual execution</button>}
      {ready.length > 0 && (created.automated ? <Link className="workspace-button workspace-primary" href={created.automated}>Open automated execution</Link>
        : <button type="button" className="workspace-button workspace-primary" disabled={busy || !validTitle || !approved} onClick={() => void create("automated", ready)}>{split ? "Create execution for ready cases" : "Create automated execution"}</button>)}
      {manualOnly.length > 0 && (created.manual ? <Link className="workspace-button" href={created.manual}>Open manual execution</Link>
        : <button type="button" className="workspace-button" disabled={busy || !validTitle || !approved} onClick={() => void create("manual", manualOnly)}>Create manual execution for remaining cases</button>)}
    </>}>
    <form id={formId} className="design-page manual-results" onSubmit={event => {
      event.preventDefault();
      if (!busy && !automated && validTitle && approved) void create("manual", included);
    }}>
      <label>Execution title<input required maxLength={240} value={title} disabled={busy || locked} onChange={event => setTitle(event.target.value)} /></label>
      <label>Release / Cycle details<textarea required rows={4} maxLength={2000} value={release} disabled={busy || locked} onChange={event => setRelease(event.target.value)} placeholder="Release, sprint, build and testing context. No credentials or personal data." /></label>
      {automationEnabled ? <label>Mode<select aria-label="Mode" value={mode} disabled={busy || locked} onChange={event => { setError(""); setReadiness(undefined); setMode(event.target.value === "automated" ? "automated" : "manual"); }}>
        <option value="manual">Manual</option><option value="automated">Automated</option>
      </select></label> : <p>Mode: <strong>Manual</strong></p>}
      {automated && <><ExecutionEnvironmentFields projectId={projectId} value={selection} onChange={value => { setSelection(value); setReadiness(undefined); setError(""); }} disabled={busy || locked}
        onSuggestedSelection={applySuggestedSelection} />
        <button type="button" className="workspace-button workspace-primary" disabled={busy || locked || !approved || !selection.environment_id || !selection.browser}
          onClick={() => void checkReadiness()}>{readiness ? "Check readiness again" : "Check automation readiness"}</button></>}
      {readiness && <p role="status">{ready.length ? `${ready.length} ready for automation` : "No cases ready for automation"} · {manualOnly.length} {manualOnly.length === 1 ? "needs" : "need"} attention</p>}
      <ul className="space-y-2">{included.map(item => {
        const approval = approvals?.find(row => row.testcase_id === item.testcase_id);
        const check = approval?.issues.length ? approval : readiness?.find(row => row.testcase_id === item.testcase_id);
        return <li key={item.testcase_id}><div className="flex flex-wrap items-center gap-2">
          <strong>{item.title}</strong>
          {check && <DesignBadge tone={check.issues.length ? "warning" : "positive"}>{check.issues.length ? "Needs attention" : "Ready for automation"}</DesignBadge>}
          {!!check?.issues.length && <Link className="design-source-link" href={reviewHref(item.testcase_id, Boolean(approval?.issues.length))} onNavigate={onClose}>Review test design</Link>}
          {!!approval?.issues.length && <button type="button" className="workspace-button" disabled={busy || locked}
            onClick={() => { setExcluded(previous => [...previous, item.testcase_id]); setReadiness(undefined); setError(""); }}>Remove from execution</button>}
        </div>{!!check?.issues.length && <ul className="list-disc pl-5">{check.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}</li>;
      })}</ul>
      {error && <p role="alert">{error}</p>}
    </form>
  </WorkspaceDialog>;
}
