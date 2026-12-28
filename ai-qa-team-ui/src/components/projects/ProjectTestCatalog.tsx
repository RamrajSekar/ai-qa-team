"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { apiFetch } from "@/utils/api";
import type { Scenario } from "@/types/scenario";
import { useProjects } from "@/hooks/useProjects";
import { useFeatures } from "@/components/providers/FeatureFlagsProvider";
import CreateManualExecution from "./CreateManualExecution";
import { useAuth } from "@/components/providers/AuthProvider";
import ScenarioModal from "@/components/scenarios/ScenarioModal";
import TestCaseEditor from "@/components/projects/TestCaseEditor";
import CatalogCreation from "./CatalogCreation";
import ScenarioViewer from "@/components/scenarios/ScenarioViewer";
import { DesignStats, DesignToolbar, DesignState, DesignBadge, designStatusLabel } from "./DesignWorkspace";
import { WorkspaceDialog } from "@/components/ui/workspace-dialog";
import { IconAction } from "@/components/ui/icon-action";
import TestDesignReview from "./TestDesignReview";

export interface CatalogCase {
  archived_at?: string | null;
  updated_at?: string;
  created_by?: string;
  created_at?: string;
  approved_version_id?: string | null;
  approved_by_display_name?: string | null;
  rejected_by?: string | null;
  requirements_context_id?: string;
  requirements_review_required?: boolean;
  requirements_review_release?: string;
  design_basis?: string;
  target_release?: string;
  testcase_id: string;
  scenario_id: string;
  title: string;
  description?: string;
  complexity?: string;
  status: string;
  purpose?: string;
  role?: string | null;
  preconditions?: string[];
  public_data?: Record<string, string>;
  assertions?: string[];
  cleanup?: string[];
  knowledge_version_id?: string;
  acceptance_criteria_refs?: string[];
  rule_references?: string[];
  automation_generation_check?: {
    status: "needs_manual" | "supported_wording";
    wording_fixes: number;
    issues: string[];
  } | null;
  business_flow_check?: {
    status: "checked" | "needs_review" | "not_checked";
    title?: string | null;
    role?: string | null;
    conditions?: string | null;
    expected_results_complete?: boolean | null;
    issues: { message: string; test_step?: number | null; flow_step?: number | null }[];
  } | null;
  steps: { description?: string; action: string; expected?: string | null }[];
}

function HistoryDate({ value, includeTime = false }: { value?: string; includeTime?: boolean }) {
  const date = value ? new Date(value) : null;
  if (!date || Number.isNaN(date.getTime())) return "Not recorded";
  return <time dateTime={date.toISOString()}>{includeTime ? date.toLocaleString() : date.toLocaleDateString()}</time>;
}

function HistoryField({ label, children }: { label: string; children: React.ReactNode }) {
  return <div>
    <dt className="inline font-semibold">{label}:</dt>{" "}
    <dd className="m-0 inline [overflow-wrap:anywhere]">{children}</dd>
  </div>;
}

function CatalogHistory({ createdAt, createdBy, review, children }: {
  createdAt?: string; createdBy?: string; review?: { label: string; actor?: string | null };
  children?: React.ReactNode;
}) {
  return <dl className="m-0 text-xs leading-tight">
    <HistoryField label="Created date"><HistoryDate value={createdAt} /></HistoryField>
    <HistoryField label="Created by">{createdBy || "Not recorded"}</HistoryField>
    {review && <HistoryField label={review.label}>{review.actor || "Not recorded"}</HistoryField>}
    {children}
  </dl>;
}

type LatestExecution = { verdict: string; recorded_at: string; execution_id?: string | null };
type ResultSummary = { design_status?: string | null; approved_version_id: string | null; approved_by_display_name?: string | null; manual: LatestExecution | null; automated: LatestExecution | null };

function ExecutionHistory({ label, dateLabel, result, empty, executionLink, testcaseId }: {
  label: string; dateLabel: string; result?: LatestExecution | null; empty: string; executionLink?: string; testcaseId: string;
}) {
  return <>
    <HistoryField label={label}>
      {result ? <>
        {executionLink && <>
          <Link className="design-source-link" aria-label={`Execution for ${testcaseId}`} href={executionLink}>View</Link>
          <span aria-hidden="true"> · </span>
        </>}
        <span>{designStatusLabel(result.verdict)}</span>
      </> : empty}
    </HistoryField>
    {result && <HistoryField label={dateLabel}><HistoryDate value={result.recorded_at} includeTime /></HistoryField>}
  </>;
}

export default function ProjectTestCatalog({ kind }: { kind: "scenarios" | "testcases" }) {
  return <Suspense fallback={<DesignState title="Loading test design…" />}><Catalog kind={kind} /></Suspense>;
}

function Catalog({ kind }: { kind: "scenarios" | "testcases" }) {
  const { projectId } = useParams<{ projectId: string }>();
  const router = useRouter();
  const params = useSearchParams();
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [cases, setCases] = useState<CatalogCase[]>([]);
  const { user } = useAuth();
  const { enabled } = useFeatures();
  const { projects } = useProjects();
  const canApprove = projects.find(project => project.project_id === projectId)?.current_user_role === "ADMIN";
  const [editingScenario, setEditingScenario] = useState<Scenario | null>(null);
  const [editingCase, setEditingCase] = useState<CatalogCase | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [archiveCase, setArchiveCase] = useState<CatalogCase | null>(null);
  const [archived, setArchived] = useState(false);
  const [executionReview, setExecutionReview] = useState(false);
  const [actionError, setActionError] = useState("");
  const [approvalMessage, setApprovalMessage] = useState("");
  const [selected, setSelected] = useState<Scenario | null>(null);
  const [page, setPage] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedCases, setSelectedCases] = useState<{ testcase_id: string; version_id: string; title: string }[]>([]);
  const [creatingExecution, setCreatingExecution] = useState(false);
  const [reviewCase, setReviewCase] = useState<CatalogCase | null>(null);
  const [summaries, setSummaries] = useState<Record<string, ResultSummary> | null>(null);
  const [summaryError, setSummaryError] = useState("");
  const manualEnabled = kind === "testcases" && enabled("manual_test_results");
  const canSelectCases = manualEnabled && !archived;
  const automationEnabled = enabled("automation_execution_ui");
  const loadSummaries = useCallback(async (rows: CatalogCase[], signal?: AbortSignal) => {
    if (!manualEnabled || !rows.length) return;
    setSummaryError("");
    try {
      const ids = rows.map(row => row.testcase_id).join(",");
      const response = await apiFetch(`/projects/${encodeURIComponent(projectId)}/test-results?case_ids=${encodeURIComponent(ids)}`, { signal, cache: "no-store" });
      if (!response.ok || !response.data || Array.isArray(response.data)) throw new Error("Results unavailable. Test specifications remain available.");
      if (!signal?.aborted) setSummaries(response.data);
    } catch { if (!signal?.aborted) { setSummaries(null); setSummaryError("Results unavailable. Test specifications remain available."); } }
  }, [manualEnabled, projectId]);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const title = kind === "scenarios" ? "Scenarios" : "Test Cases";

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError("");
    setSummaries(null);
    try {
      const response = await apiFetch(`/${kind}/project-list?project_id=${encodeURIComponent(projectId)}&skip=${page * 50}&limit=50${archived ? "&archived=true" : ""}`, { signal });
      if (!response.ok || !Array.isArray(response.data)) {
        throw new Error(`Could not load ${kind === "scenarios" ? "scenarios" : "test cases"} (HTTP ${response.status}).`);
      }
      if (signal?.aborted) return;
      if (kind === "scenarios") setScenarios(response.data);
      // Render specifications as soon as they arrive. Result/approval metadata
      // has its own unavailable state and must not hold the entire table open.
      else { setCases(response.data); void loadSummaries(response.data, signal); }
    } catch (failure) {
      if (!signal?.aborted) setError(failure instanceof Error ? failure.message : "Could not load records.");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [archived, kind, page, projectId, loadSummaries]);

  useEffect(() => {
    const controller = new AbortController();
    queueMicrotask(() => { if (!controller.signal.aborted) void load(controller.signal); });
    return () => controller.abort();
  }, [load]);

  const openedReview=useRef("");
  useEffect(()=>{
    if(loading)return;
    const edit = kind === "testcases" ? params.get("edit") : null;
    if (edit && !user?.email) return;
    const identity = edit || params.get("review");
    if (!identity) { openedReview.current = ""; return; }
    if (!/^[-A-Za-z0-9_]{1,80}$/.test(identity)) return;
    const key=`${projectId}:${kind}:${identity}:${edit ? "edit" : "review"}`;
    if(openedReview.current===key)return;
    const controller=new AbortController();
    const local=kind==="scenarios"?scenarios.find(item=>item.scenario_id===identity):cases.find(item=>item.testcase_id===identity);
    void (async()=>{
      try{
        const response=local?{ok:true,data:local}:await apiFetch(kind==="scenarios"?`/scenarios/${encodeURIComponent(identity)}?project_id=${encodeURIComponent(projectId)}`:`/testcases/testcases/${encodeURIComponent(identity)}`,{signal:controller.signal});
        if(!response.ok||response.data?.project_id!==projectId)throw new Error("Review item is unavailable in this project.");
        if (!controller.signal.aborted) {
          openedReview.current = key;
          if (kind === "scenarios") setSelected(response.data);
          else if (edit && !response.data.archived_at && response.data.created_by === user?.email) setEditingCase(response.data);
          else {
            setCreatingExecution(false);
            setExecutionReview(params.get("automation") === "1");
            setReviewCase(response.data);
          }
        }
      }catch{if(!controller.signal.aborted)setActionError("Review item is unavailable in this project.");}
    })();
    return()=>controller.abort();
  },[loading,projectId,kind,scenarios,cases,user?.email,params]);

  async function removeRecord(id: string) {
    setDeleting(true);
    setActionError("");
    try {
      const response = await apiFetch(`/${kind}/${encodeURIComponent(id)}?project_id=${encodeURIComponent(projectId)}`, { method: "DELETE" });
      if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Could not delete record.");
      setDeleteId(null);
      await load();
    } catch (failure) {
      setActionError(failure instanceof Error ? failure.message : "Could not delete record.");
    } finally { setDeleting(false); }
  }

  async function archiveRecord(testcase: CatalogCase) {
    setDeleting(true);
    setActionError("");
    try {
      const response = await apiFetch(`/testcases/${encodeURIComponent(testcase.testcase_id)}/archive?project_id=${encodeURIComponent(projectId)}`, { method: "POST" });
      if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Could not archive this test case.");
      setSelectedCases(rows => rows.filter(row => row.testcase_id !== testcase.testcase_id));
      setArchiveCase(null);
      setApprovalMessage(`${testcase.testcase_id} archived.`);
      if (page > 0 && cases.length === 1) setPage(page - 1);
      else await load();
    } catch (failure) {
      setActionError(failure instanceof Error ? failure.message : "Could not archive this test case.");
    } finally { setDeleting(false); }
  }

  const count = kind === "scenarios" ? scenarios.length : cases.length;
  const visibleScenarios = scenarios.filter(item => `${item.scenario_id} ${item.title} ${item.story_id}`.toLowerCase().includes(query.toLowerCase()) && (statusFilter === "all" || (statusFilter === "approved" ? item.approved : !item.approved)));
  const designStatus = (item: CatalogCase) => {
    if (item.requirements_review_required) return "needs_review";
    const summary = summaries?.[item.testcase_id];
    if (manualEnabled) return summary ? summary.design_status || (summary.approved_version_id ? "approved" : "draft") : (summaryError ? "unavailable" : "loading");
    return item.status?.toLowerCase() || "draft";
  };
  const visibleCases = cases.filter(item => `${item.testcase_id} ${item.title} ${item.scenario_id}`.toLowerCase().includes(query.toLowerCase()) && (statusFilter === "all" || designStatus(item) === statusFilter));
  const caseStatuses = Array.from(new Set(cases.map(item => designStatus(item)).filter(Boolean)));
  const visibleCount = kind === "scenarios" ? visibleScenarios.length : visibleCases.length;
  const projectPath = `/projects/${encodeURIComponent(projectId)}`;
  function closeTestReview() {
    if (params.get("review") === reviewCase?.testcase_id) {
      const next = new URLSearchParams(params);
      for (const key of ["review", "automation", "environment", "credential_role"]) next.delete(key);
      router.replace(`${projectPath}/testcases${next.size ? `?${next}` : ""}`, { scroll: false });
    }
    setReviewCase(null);
    setExecutionReview(false);
  }
  return (
    <div className="design-page catalog-page">
      <div className="workspace-page-header">
        <div><p className="workspace-eyebrow">Test design</p><h1>{title}</h1><p className="workspace-description">{kind === "scenarios" ? "Review scenario coverage before designing test cases." : "Review, approve and export test cases."}</p></div>
        {kind!=="scenarios"&&<Link className="workspace-button" href={`${projectPath}/stories`}>Open stories to create or generate</Link>}
      </div>
      <CatalogCreation key={projectId} kind={kind} projectId={projectId} onSaved={async () => { await load(); }} />
      {!loading && !error && <DesignStats items={[{ label: "On this page", value: count }, { label: kind === "scenarios" ? "Approved coverage" : "With expected results", value: kind === "scenarios" ? scenarios.filter(item => item.approved).length : cases.filter(item => item.assertions?.length || item.steps?.some(step => step.expected?.trim())).length }, { label: "Matching records", value: visibleCount }]} />}
      <DesignToolbar query={query} onQuery={setQuery} placeholder={`Search ${title.toLowerCase()} on this page`}>
        {kind === "testcases" && <label>Catalog<select value={archived ? "archived" : "active"}
          onChange={event => { setArchived(event.target.value === "archived"); setPage(0); setQuery(""); setStatusFilter("all"); setSelectedCases([]); }}>
          <option value="active">Active test cases</option><option value="archived">Archived test cases</option>
        </select></label>}
        <label>Status<select aria-label="Status" value={statusFilter} onChange={event => setStatusFilter(event.target.value)}><option value="all">All statuses</option>
          {kind === "scenarios" ? <><option value="approved">Approved</option><option value="pending">In Review</option></> : caseStatuses.map(status => <option key={status} value={status}>{designStatusLabel(status)}</option>)}
        </select></label>
      </DesignToolbar>
      {manualEnabled && !archived && <div className="design-selection-bar"><span>{selectedCases.length}/10 approved cases selected</span><button className="workspace-button workspace-primary" disabled={!selectedCases.length} onClick={() => setCreatingExecution(true)}>Create Test Execution</button><Link className="design-back-link" href={`${projectPath}/test-execution`}>{enabled("project_automation") ? "View test executions" : "View manual executions"}</Link></div>}
      {summaryError && <div role="alert"><p>{summaryError}</p><button className="workspace-button" onClick={() => void loadSummaries(cases)}>Refresh result summaries</button></div>}
      {approvalMessage && <p role="status">{approvalMessage}</p>}
      {actionError && !deleteId && <p role="alert">{actionError}</p>}
      {loading ? <p role="status">Loading {title.toLowerCase()}…</p> : error ? (
        <div role="alert"><p>{error}</p><button className="workspace-button" onClick={() => void load()}>Try again</button></div>
      ) : <>
        {visibleCount === 0 && <DesignState title={count ? "No matching records" : `No ${title.toLowerCase()} on this page`}><p>{count ? "Adjust your search or status filter." : "Add a record or generate from a source above. Scenarios describe coverage; test cases define steps and explicit expected results."}</p></DesignState>}
        {visibleCount > 0 && <div className="workspace-table-scroll design-table" role="region" aria-label={`${title} table; scroll for all columns`} tabIndex={0}>
          <table><thead><tr>{canSelectCases && <th>Select</th>}<th>{kind === "scenarios" ? "Scenario" : "Test case"}</th><th>Source</th><th>{kind === "scenarios" ? "Status" : "Design status"}</th>
            <th scope="col">History</th><th>Actions</th></tr></thead>
          <tbody>{kind === "scenarios" ? visibleScenarios.map(scenario => <tr key={scenario.scenario_id}>
            <td><span className="design-record-id">{scenario.scenario_id}</span><button className="design-title-link" onClick={() => setSelected(scenario)}>{scenario.title}</button><p className="design-excerpt">{scenario.purpose || scenario.description || "Coverage intent"}</p></td>
            <td><Link className="design-back-link" href={`${projectPath}/stories/${encodeURIComponent(scenario.story_id)}`}>{scenario.story_id}</Link></td>
            <td><DesignBadge tone={scenario.approved && !scenario.requirements_review_required ? "positive" : "warning"}>{scenario.requirements_review_required ? "Needs review" : scenario.approved ? "Approved" : scenario.status === "rejected" ? "Rejected" : "In Review"}</DesignBadge></td>
            <td className="min-w-44 align-top"><CatalogHistory createdAt={scenario.created_at} createdBy={scenario.created_by}
              review={scenario.approved ? { label: "Approved by", actor: scenario.approved_by }
                : scenario.status === "rejected" ? { label: "Rejected by", actor: scenario.rejected_by } : undefined} /></td>
            <td><div className="design-row-actions"><IconAction action="review" label="Review scenario" onClick={() => setSelected(scenario)} />{scenario.created_by === user?.email && <><IconAction action="edit" label="Edit scenario" onClick={() => setEditingScenario(scenario)} /><IconAction action="delete" label="Delete scenario" disabled={deleting} onClick={() => { setActionError(""); setDeleteId(scenario.scenario_id); }} /></>}</div></td>
          </tr>) : visibleCases.map(testcase => {
            const result = summaries?.[testcase.testcase_id];
            const manualExecutionId = result?.manual?.execution_id;
            return <tr key={testcase.testcase_id}>
            {canSelectCases && <td><input type="checkbox" aria-label={`Select ${testcase.testcase_id}`} checked={selectedCases.some(item => item.testcase_id === testcase.testcase_id)} disabled={!!testcase.archived_at || !summaries?.[testcase.testcase_id]?.approved_version_id || (selectedCases.length >= 10 && !selectedCases.some(item => item.testcase_id === testcase.testcase_id))} onChange={event => { const version = summaries?.[testcase.testcase_id]?.approved_version_id; if (version) setSelectedCases(rows => event.target.checked ? [...rows, { testcase_id: testcase.testcase_id, version_id: version, title: testcase.title }] : rows.filter(item => item.testcase_id !== testcase.testcase_id)); }} /></td>}
            <td><span className="design-record-id">{testcase.testcase_id} · {testcase.complexity || "Unspecified complexity"}</span><button className="design-title-link" onClick={() => setReviewCase(testcase)}>{testcase.title}</button>{testcase.description && <p className="design-excerpt">{testcase.description}</p>}</td>
            <td><Link className="design-back-link design-source-link" href={`${projectPath}/scenarios?review=${encodeURIComponent(testcase.scenario_id)}`}>{testcase.scenario_id}</Link></td>
            <td><DesignBadge>{designStatusLabel(designStatus(testcase))}</DesignBadge>
              {!testcase.approved_version_id && testcase.automation_generation_check?.status === "needs_manual" &&
                <div className="mt-1"><DesignBadge tone="warning">Manual checks</DesignBadge></div>}
            </td>
            <td className="min-w-44 align-top">
              <CatalogHistory createdAt={testcase.created_at} createdBy={testcase.created_by}
                review={testcase.status === "rejected" ? { label: "Rejected by", actor: testcase.rejected_by }
                  : testcase.approved_version_id || result?.approved_version_id ? { label: "Approved by", actor: result?.approved_by_display_name || testcase.approved_by_display_name } : undefined}>
                {manualEnabled && <ExecutionHistory label="Latest Execution" dateLabel="Last Execution Date" result={result?.manual}
                  empty={summaries ? "Not run" : summaryError ? "Unavailable" : "Loading…"} testcaseId={testcase.testcase_id}
                  executionLink={manualExecutionId ? `${projectPath}/test-execution?execution=${encodeURIComponent(manualExecutionId)}` : undefined} />}
                {automationEnabled && <ExecutionHistory label="Latest automated execution" dateLabel="Last Automated Execution Date" result={result?.automated}
                  empty="Not recorded in this result system" testcaseId={testcase.testcase_id} />}
              </CatalogHistory>
            </td>
            <td><div className="design-row-actions"><IconAction action="review" label="Review test case" onClick={() => setReviewCase(testcase)} />
              {!archived && !testcase.archived_at && (canApprove || testcase.created_by === user?.email) &&
                <IconAction action="archive" label="Archive test case" disabled={deleting} onClick={() => { setActionError(""); setArchiveCase(testcase); }} />}
              {!archived && !testcase.archived_at && testcase.created_by === user?.email && <><IconAction action="edit" label="Edit test case" onClick={() => setEditingCase(testcase)} /><IconAction action="delete" label="Delete test case" disabled={deleting} onClick={() => { setActionError(""); setDeleteId(testcase.testcase_id); }} /></>}
            </div></td>
          </tr>;
          })}</tbody></table>
        </div>}
        <nav className="design-pagination" aria-label="Catalog pages">
          <button className="workspace-button" disabled={page === 0} onClick={() => { setPage(page - 1); setSelectedCases([]); setQuery(""); setStatusFilter("all"); }}>Previous</button>
          <span>Page {page + 1}</span>
          <button className="workspace-button" disabled={count < 50} onClick={() => { setPage(page + 1); setSelectedCases([]); setQuery(""); setStatusFilter("all"); }}>Next</button>
        </nav>
      </>}
      {creatingExecution && <CreateManualExecution projectId={projectId} cases={selectedCases}
        automationEnabled={canApprove && enabled("project_automation")} onClose={() => setCreatingExecution(false)} />}
      {reviewCase && <WorkspaceDialog open visibleHeader title={`Review test case: ${reviewCase.title}`} heading={reviewCase.title}
        description={`${reviewCase.testcase_id} · ${reviewCase.archived_at ? "Archived" : "Test design"}`} onClose={() => { closeTestReview(); void loadSummaries(cases); }} className="workspace-dialog-wide">
        <div className="design-page">{(reviewCase.description || reviewCase.purpose) && <p>{reviewCase.description || reviewCase.purpose}</p>}
          {reviewCase.automation_generation_check && <details open={reviewCase.automation_generation_check.status === "needs_manual"}>
            <summary>Generated draft automation check</summary>
            {reviewCase.automation_generation_check.wording_fixes > 0 && <p>Standardized {reviewCase.automation_generation_check.wording_fixes} {reviewCase.automation_generation_check.wording_fixes === 1 ? "action or check" : "actions or checks"}.</p>}
            {reviewCase.automation_generation_check.issues.length > 0
              ? <><p>Review these items for manual testing.</p>
                <ul className="list-disc pl-5">{reviewCase.automation_generation_check.issues.map(issue => <li key={issue}>{issue}</li>)}</ul></>
              : <p>The draft wording matched the available actions and checks. Check readiness against your saved environment before running.</p>}
          </details>}
          <details open><summary>Steps and expected results</summary><ol className="list-decimal pl-6 space-y-2">{reviewCase.steps.map((step, i) => <li key={i}><p>{step.description || step.action}</p><p>Expected result — {step.expected || "No explicit expected result recorded"}</p></li>)}</ol></details>
          {(reviewCase.knowledge_version_id || reviewCase.requirements_context_id) && <details>
            <summary>Test context</summary>
            <p>Release: {reviewCase.target_release || "Current"}</p>
            <p>Purpose: {reviewCase.purpose}</p>
            <p>Role: {reviewCase.role || "Not specified"}</p>
            <p>Preconditions: {reviewCase.preconditions?.join("; ")}</p>
            <p>Assertions: {reviewCase.assertions?.join("; ")}</p>
          </details>}
          {(manualEnabled || enabled("product_knowledge", "story_analysis")) && <TestDesignReview key={`${reviewCase.testcase_id}:${reviewCase.updated_at || ""}`} testcase={reviewCase} projectId={projectId} canApprove={canApprove} executionReview={executionReview} onApproved={() => {
            closeTestReview();
            setApprovalMessage("Test case approved.");
            setCases(rows => rows.map(row => row.testcase_id === reviewCase.testcase_id ? { ...row, status: "approved" } : row));
            void load();
          }} />}
        </div>
      </WorkspaceDialog>}
      {archiveCase && <WorkspaceDialog open visibleHeader title={`Archive ${archiveCase.testcase_id}?`}
        description="This removes the case from the active catalog and new execution selection. Saved approvals and execution history remain available."
        onClose={() => setArchiveCase(null)} busy={deleting} actions={<>
          <button type="button" className="workspace-button" disabled={deleting} onClick={() => setArchiveCase(null)}>Cancel</button>
          <button type="button" className="workspace-button workspace-primary" disabled={deleting} onClick={() => void archiveRecord(archiveCase)}>{deleting ? "Archiving…" : "Archive test case"}</button>
        </>}>{actionError && <p role="alert">{actionError}</p>}</WorkspaceDialog>}
      {deleteId && <WorkspaceDialog open title="Delete record" onClose={() => setDeleteId(null)} busy={deleting}>
        <h2 className="text-lg font-semibold">Delete {deleteId}?</h2><p>This cannot be undone. Records with dependent tests, approvals or execution history are protected.</p>
        {actionError && <p role="alert">{actionError}</p>}<div className="catalog-actions"><button className="workspace-button" disabled={deleting} onClick={() => setDeleteId(null)}>Cancel</button><button className="workspace-button design-danger" disabled={deleting} onClick={() => void removeRecord(deleteId)}>{deleting ? "Deleting…" : "Delete record"}</button></div>
      </WorkspaceDialog>}
      {editingScenario && <ScenarioModal key={editingScenario.scenario_id} open scenario={editingScenario}
        projectId={projectId} storyId={editingScenario.story_id} onClose={() => setEditingScenario(null)}
        onSaved={async () => { await load(); }} />}
      {editingCase && <TestCaseEditor testcase={editingCase} projectId={projectId}
        onClose={() => setEditingCase(null)} onSaved={async () => { setEditingCase(null); await load(); }} />}
      <ScenarioViewer key={selected?.scenario_id || "closed"} open={!!selected} scenario={selected}
        onClose={() => setSelected(null)} onApproved={scenario => {
          setSelected(scenario);
          setScenarios(rows => rows.map(row => row.scenario_id === scenario.scenario_id ? scenario : row));
        }} />
    </div>
  );
}
