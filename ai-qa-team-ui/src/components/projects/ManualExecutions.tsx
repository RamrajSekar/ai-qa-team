"use client";
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch } from "@/utils/api";
import { DesignBadge, DesignState } from "./DesignWorkspace";
import { IconAction } from "@/components/ui/icon-action";
import ManualResultPanel from "./ManualResultPanel";
import AttemptBugPanel from "./AttemptBugPanel";
import ManualSnapshotDialog from "./ManualSnapshotDialog";
import AutomatedExecutionResults, { type AutomatedExecution } from "./AutomatedExecutionResults";
import { useFeatures } from "@/components/providers/FeatureFlagsProvider";
import ChangeExecutionMode from "./ChangeExecutionMode";
import CloneTestExecution, { type ExecutionToClone } from "./CloneTestExecution";

interface Entry extends ExecutionToClone { case_count: number; completed_count?: number; lifecycle?: string; result_counts?: Record<string, number>; created_at: string; can_clone?: boolean }
interface Case { testcase_id: string; specification: { approved_by?: string; approved_by_display_name?: string; approved_at?: string; version_id: string; case: { title: string } } }
interface Execution { execution_id: string; lifecycle: string; completed_count: number; can_change_mode?: boolean; can_clone?: boolean; manifest: { title: string; release_cycle: string; mode: string; cases: Case[] }; results: { run_id: string; testcase_id: string; verdict: string; actual_result: string; executor_display_name?: string | null; recorded_at?: string }[] }

export default function ManualExecutions({ projectId, executionId }: { projectId: string; executionId: string | null }) {
  const [entries, setEntries] = useState<Entry[]>([]); const [execution, setExecution] = useState<Execution | AutomatedExecution | null>(null);
  const { enabled } = useFeatures();
  const automation = enabled("project_automation");
  const automated = execution && "case_runs" in execution ? execution : null;
  const manual = execution && "results" in execution && !("case_runs" in execution) ? execution : null;
  const [selected, setSelected] = useState<Case | null>(null); const [skip, setSkip] = useState(0); const [more, setMore] = useState(false);
  const [snapshotRunId, setSnapshotRunId] = useState<string | null>(null);
  const [changingMode, setChangingMode] = useState(false);
  const [cloning, setCloning] = useState<ExecutionToClone | null>(null);
  const [loading, setLoading] = useState(true); const [error, setError] = useState("");
  const root = `/projects/${encodeURIComponent(projectId)}`;
  const showCloneActions = entries.some(item => item.can_clone);
  const load = useCallback(async (signal?: AbortSignal) => {
    const response = await apiFetch(`/projects/${encodeURIComponent(projectId)}/test-results/executions${executionId ? `/${encodeURIComponent(executionId)}` : `?skip=${skip}`}`, { signal, cache: "no-store" });
    if (!response.ok) throw new Error("Could not load manual test executions.");
    if (!signal?.aborted) { if (executionId) setExecution(response.data); else { setEntries(response.data.records); setMore(response.data.has_more); } }
  }, [projectId, executionId, skip]);
  useEffect(() => {
    const controller = new AbortController();
    async function fetchExecution() {
      try { await load(controller.signal); }
      catch { if (!controller.signal.aborted) setError("Could not load manual test executions."); }
      finally { if (!controller.signal.aborted) setLoading(false); }
    }
    void fetchExecution();
    return () => controller.abort();
  }, [load]);
  return <div className="design-page"><header className="workspace-page-header"><div>{!automation && <p className="workspace-eyebrow">Manual testing</p>}<h1>Test Execution</h1><p className="workspace-description">Run approved cases by release or cycle and record results.</p></div><Link className="workspace-button workspace-primary" href={`${root}/testcases`}>Select approved test cases</Link></header>
    {error && <DesignState error title={error}><button className="workspace-button" onClick={() => { setError(""); void load().catch(() => setError("Could not reload executions.")); }}>Try again</button></DesignState>}
    {execution && (execution.can_change_mode || execution.can_clone) && <div className="flex flex-wrap gap-2">
      {execution.can_change_mode && <button className="workspace-button" type="button" onClick={() => setChangingMode(true)}>Change mode</button>}
      {execution.can_clone && <button className="workspace-button" type="button"
        onClick={() => setCloning({ ...execution.manifest, execution_id: execution.execution_id })}>Clone execution</button>}
    </div>}
    {loading ? <DesignState title="Loading test executions…" /> : automated ?
      <AutomatedExecutionResults projectId={projectId} execution={automated} reload={load} /> : manual ? <>
      <section><div className="design-record-heading"><h2 className="text-xl font-semibold">{manual.manifest.title}</h2><DesignBadge>{manual.lifecycle.replaceAll("_", " ")}</DesignBadge></div><p className="whitespace-pre-wrap">Release / Cycle: {manual.manifest.release_cycle}</p><p>Mode: Manual · {manual.completed_count}/{manual.manifest.cases.length} case results recorded</p><p className="workspace-metadata">Completion means results were recorded; it does not mean every case passed.</p>
        <button type="button" className="workspace-button mt-3" onClick={() => setSnapshotRunId("")}>Attach snapshots</button>
      </section>
      <div className="workspace-table-scroll design-table" role="region" aria-label="Execution cases" tabIndex={0}>
        <table>
          <thead><tr><th>Test case</th><th>Actual result</th><th>Result</th><th>Executed By</th><th>Result recorded</th><th>Actions</th><th>Bugs</th></tr></thead>
          <tbody>{manual.manifest.cases.map(item => {
            const result = manual.results.find(row => row.testcase_id === item.testcase_id);
            return <tr key={item.testcase_id}>
              <td>{item.specification.case.title}{item.specification.approved_by && <p className="workspace-metadata">Approved by {item.specification.approved_by_display_name || "Project member"}{item.specification.approved_at ? ` · ${new Date(item.specification.approved_at).toLocaleString()}` : ""}</p>}</td>
              <td><span className="design-excerpt">{result?.actual_result || "Not recorded"}</span></td>
              <td><DesignBadge>{result?.verdict.replaceAll("_", " ") || "Not run"}</DesignBadge></td>
              <td>{result ? result.executor_display_name || "Name not recorded" : "Not executed"}</td>
              <td>{result?.recorded_at ? <time dateTime={result.recorded_at}>{new Date(result.recorded_at).toLocaleString()}</time> : "—"}</td>
              <td><IconAction action={result ? "view" : "record"} label={result ? "View result" : "Record result"} onClick={() => setSelected(item)} /></td>
              <td>{result && ["failed", "blocked"].includes(result.verdict) ? <AttemptBugPanel compact projectId={projectId} runId={result.run_id} /> : <span aria-label="No bug actions">—</span>}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
      <Link className="design-back-link" href={`${root}/test-execution`}>All manual executions</Link>
    </> : !error && <>
      {!entries.length ? <DesignState title={automation ? "No test executions on this page" : "No manual executions on this page"}>
        <p>Select approved Test Cases and enter Release/Cycle details to create one.</p>
      </DesignState> : <div className="workspace-table-scroll design-table" role="region"
        aria-label={automation ? "Test executions" : "Manual test executions"} tabIndex={0}>
        <table>
          <thead><tr><th>Execution</th><th>Release / Cycle</th><th>Status</th><th>Progress</th><th>Results</th><th>Mode</th><th>Created</th>
            {showCloneActions && <th>Actions</th>}</tr></thead>
          <tbody>{entries.map(item => <tr key={item.execution_id}>
            <td><Link className="design-back-link" href={`${root}/test-execution?execution=${item.execution_id}`}>{item.title}</Link></td>
            <td><span className="design-excerpt">{item.release_cycle}</span></td>
            <td><DesignBadge>{item.lifecycle?.replaceAll("_", " ") || "Unavailable"}</DesignBadge></td>
            <td>{item.completed_count === undefined ? `${item.case_count} cases` : `${item.completed_count}/${item.case_count} recorded`}</td>
            <td>{item.result_counts ? <div className="workspace-metadata">{["passed", "failed", "blocked", "needs_review", "cancelled", "not_run"]
              .filter(key => ["passed", "failed", "not_run"].includes(key) || item.result_counts![key] > 0)
              .map(key => <div key={key}>{key === "not_run" ? "Not run" : key === "needs_review" ? "Needs review" : key.charAt(0).toUpperCase() + key.slice(1)}: {item.result_counts![key] ?? 0}</div>)}</div> : "Unavailable"}</td>
            <td>{item.mode === "automated" ? "Automated" : "Manual"}</td>
            <td>{new Date(item.created_at).toLocaleString()}</td>
            {showCloneActions && <td>{item.can_clone ? <IconAction action="clone" label={`Clone ${item.title}`}
              onClick={() => setCloning(item)} /> : "—"}</td>}
          </tr>)}</tbody>
        </table>
      </div>}
      <nav className="design-pagination" aria-label="Manual execution pages"><button className="workspace-button" disabled={skip === 0} onClick={() => { setLoading(true); setSkip(skip - 20); }}>Previous</button><span>Page {skip / 20 + 1}</span><button className="workspace-button" disabled={!more} onClick={() => { setLoading(true); setSkip(skip + 20); }}>Next</button></nav>
    </>}
    {execution && changingMode && <ChangeExecutionMode projectId={projectId} executionId={execution.execution_id}
      currentMode={execution.manifest.mode} onClose={() => setChangingMode(false)} onSaved={() => load()} />}
    {cloning && <CloneTestExecution projectId={projectId} source={cloning} onClose={() => setCloning(null)} />}
    {manual && snapshotRunId !== null ? <ManualSnapshotDialog
      base={`${root}/test-results/executions/${encodeURIComponent(manual.execution_id)}`}
      initialRunId={snapshotRunId}
      results={manual.manifest.cases.flatMap(item => {
        const result = manual.results.find(row => row.testcase_id === item.testcase_id);
        if (result) return [{ runId: result.run_id, title: item.specification.case.title }];
        return [];
      })}
      onClose={() => setSnapshotRunId(null)} /> :
      selected && manual && <ManualResultPanel key={selected.testcase_id} projectId={projectId}
        testcaseId={selected.testcase_id} title={selected.specification.case.title} executionId={manual.execution_id}
        onClose={() => setSelected(null)} onSaved={load} onSnapshots={setSnapshotRunId} />}
  </div>;
}
