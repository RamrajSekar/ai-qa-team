"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "@/utils/api";
import type { CatalogCase } from "./ProjectTestCatalog";
import ExecutionEnvironmentFields, { emptyEnvironmentSelection } from "./ExecutionEnvironmentFields";

interface Design {
  title: string; purpose: string; role: string | null; preconditions: string[];
  public_data: Record<string, string>; procedure: { instruction: string; expected: string }[];
  assertions: string[]; cleanup: string[]; acceptance_criteria_refs: string[]; rule_references: string[];
}
interface Version {
  created_by?: string; created_by_display_name?: string; created_at?: string;
  approved_by?: string; approved_by_display_name?: string; approved_at?: string;
  parent_version_id?: string | null;
  version_id: string; status: string; stale: boolean; case: Design;
}
interface ReviewState {
  archived?: boolean;
  automation_wording?: string;
  approval_policy?: { admin_only: boolean; can_approve: boolean };
  active_version_id: string | null; review_required: boolean; context_ready: boolean; context_error: string | null;
  current_context: { design_basis?: string; target_release?: string; criteria_basis?: string; story_snapshot: { acceptance_criteria: string }; knowledge_version_id: string | null; story_analysis_id: string | null; source_digest: string; source_context_changed: boolean } | null;
  approved_expected_rules: { claim_id: string; statement: string }[]; versions: Version[];
}
type StepReplacement = {
  step_index: number;
  field: "instruction" | "expected";
  issue: string;
  suggestion: string | null;
};
type DraftReadiness = { issues: string[]; replacements?: StepReplacement[] };
const clean = (values: string[]) => values.map(item => item.trim()).filter(Boolean);

type ReviewProps = { testcase: CatalogCase; projectId: string; canApprove: boolean; executionReview?: boolean; onApproved?: () => void };

function ChangeHistory({ versions }: { versions: Version[] }) {
  const names = new Map<string, string>();
  for (const version of versions) {
    if (version.created_by && version.created_by_display_name && !names.has(version.created_by)) {
      names.set(version.created_by, version.created_by_display_name);
    }
    if (version.approved_by && version.approved_by_display_name && !names.has(version.approved_by)) {
      names.set(version.approved_by, version.approved_by_display_name);
    }
  }
  return <section aria-label="Change history" className="space-y-2">
    <h3 className="font-semibold">Change history</h3>
    <ul className="divide-y">
      {versions.map(version => <li key={version.version_id} className="py-2">
        <p>Saved by {version.created_by_display_name || names.get(version.created_by || "") || version.created_by || "Unknown user"}
          {version.created_at && <> · <time dateTime={version.created_at}>{new Date(version.created_at).toLocaleString()}</time></>}</p>
        {version.approved_by && <p>Approved by {version.approved_by_display_name || names.get(version.approved_by) || version.approved_by}
          {version.approved_at && <> · <time dateTime={version.approved_at}>{new Date(version.approved_at).toLocaleString()}</time></>}</p>}
      </li>)}
    </ul>
  </section>;
}

export function TestCasePreview({ testcase, version }: { testcase: CatalogCase; version?: Version }) {
  const saved = version?.case;
  const purpose = saved?.purpose || testcase.description || testcase.purpose;
  const procedure = saved?.procedure || testcase.steps.map(step => ({
    instruction: step.description || step.action,
    expected: step.expected,
  }));
  const generationCheck = saved ? undefined : testcase.automation_generation_check;
  return <>
    {purpose && <p>{purpose}</p>}
    {generationCheck && <details open={generationCheck.status === "needs_manual"}>
      <summary>Generated draft automation check</summary>
      {generationCheck.wording_fixes > 0 && <p>Standardized {generationCheck.wording_fixes} {generationCheck.wording_fixes === 1 ? "action or check" : "actions or checks"}.</p>}
      {generationCheck.issues.length > 0
        ? <><p>Review these items for manual testing.</p>
          <ul className="list-disc pl-5">{generationCheck.issues.map(issue => <li key={issue}>{issue}</li>)}</ul></>
        : <p>The draft wording matched the available actions and checks. Check readiness against your saved environment before running.</p>}
    </details>}
    <details open>
      <summary>{version?.status === "approved" ? "Approved steps and expected results" : version ? "Saved draft steps and expected results" : "Steps and expected results"}</summary>
      <ol className="list-decimal pl-6 space-y-2">{procedure.map((step, index) => <li key={index}><p>{step.instruction}</p><p>Expected result — {step.expected || "No explicit expected result recorded"}</p></li>)}</ol>
    </details>
    {(testcase.knowledge_version_id || testcase.requirements_context_id) && <details>
      <summary>Test context</summary>
      {!saved && <p>Release: {testcase.target_release || "Current"}</p>}
      <p>Purpose: {purpose}</p>
      <p>Role: {(saved ? saved.role : testcase.role) || "Not specified"}</p>
      <p>Preconditions: {(saved ? saved.preconditions : testcase.preconditions)?.join("; ")}</p>
      <p>Assertions: {(saved ? saved.assertions : testcase.assertions)?.join("; ")}</p>
    </details>}
  </>;
}

export default function TestDesignReview({ testcase, projectId, canApprove, executionReview, onApproved }: ReviewProps) {
  const [open, setOpen] = useState(Boolean(executionReview || testcase.archived_at));
  const base = `/projects/${encodeURIComponent(projectId)}/test-design/cases/${encodeURIComponent(testcase.testcase_id)}`;
  const [state, setState] = useState<ReviewState | null>(null);
  const [design, setDesign] = useState<Design>({ title: testcase.title, purpose: testcase.purpose || testcase.description || testcase.title,
    role: testcase.role || null, preconditions: testcase.preconditions || [], public_data: testcase.public_data || {},
    procedure: testcase.steps.map(step => ({ instruction: step.description || step.action, expected: step.expected || "" })),
    assertions: testcase.assertions || [], cleanup: testcase.cleanup || [], acceptance_criteria_refs: testcase.acceptance_criteria_refs || [], rule_references: testcase.rule_references || [] });
  const [parent, setParent] = useState<string | null>(null);
  const [acknowledged, setAcknowledged] = useState(false);
  const [dirty, setDirty] = useState(true);
  const [approvalId, setApprovalId] = useState<string | null>(null);
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false); const [error, setError] = useState(""); const [message, setMessage] = useState("");
  const [readiness, setReadiness] = useState<DraftReadiness>();
  const [replacementEdits, setReplacementEdits] = useState<Record<string, string>>({});
  const [showExecutionFields, setShowExecutionFields] = useState(Boolean(executionReview));
  const [executionTarget, setExecutionTarget] = useState(() => {
    if (!executionReview || typeof window === "undefined") return emptyEnvironmentSelection;
    const query = new URLSearchParams(window.location.search);
    return { ...emptyEnvironmentSelection, environment_id: query.get("environment") || "", credential_role: query.get("credential_role") };
  });
  const saveKey = useRef<{ fingerprint: string; key: string } | null>(null);
  const seeded = useRef(false);
  const approvalSection = useRef<HTMLDivElement>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    const response = await apiFetch(base, { signal });
    if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Could not load test design review.");
    if (!signal?.aborted) {
      const current: ReviewState = response.data;
      setState(current);
      setParent(current.active_version_id);
      if (!seeded.current) {
        const approved = current.versions.find(item => item.version_id === current.active_version_id);
        if (approved) setDesign(approved.case);
        seeded.current = true;
      }
    }
  }, [base]);
  useEffect(() => {
    const controller = new AbortController();
    queueMicrotask(() => {
      if (controller.signal.aborted) return;
      void load(controller.signal).catch(failure => {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "Could not load test design review.");
      });
    });
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    if (approvalId && !dirty) approvalSection.current?.scrollIntoView({ block: "end" });
  }, [approvalId, dirty]);

  async function action(work: () => Promise<void>) {
    setBusy(true); setError(""); setMessage("");
    try { await work(); } catch (failure) { setError(failure instanceof Error ? failure.message : "Request failed."); }
    finally { setBusy(false); }
  }
  async function post(path: string, body: object) {
    const response = await apiFetch(path, { method: "POST", body: JSON.stringify(body) });
    if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Check all required fields and source references.");
    return response.data;
  }
  function update(fields: Partial<Design>) { setDesign(current => ({ ...current, ...fields })); setDirty(true); setReviewed(false); setReadiness(undefined); }
  const archived = Boolean(testcase.archived_at || state?.archived);
  const assertions = clean(design.assertions);
  const criteria = state?.current_context?.story_snapshot.acceptance_criteria || "";
  const criterionOptions = Array.from(new Set([...criteria.split(/\r?\n/).map(item => item.trim()).filter(Boolean), ...design.acceptance_criteria_refs]));
  const rules = state?.approved_expected_rules || [];
  const unavailableRules = design.rule_references.filter(id => !rules.some(rule => rule.claim_id === id));
  const blockers: string[] = [];
  if (!state) blockers.push("Wait for test design review to load.");
  else if (!state.context_ready) blockers.push(state.context_error || "Review the source story and scenario first.");
  if (!design.title.trim()) blockers.push("Enter a test case title.");
  if (!design.purpose.trim()) blockers.push("Enter a purpose.");
  if (!design.procedure.length || design.procedure.some(step => !step.instruction.trim() || !step.expected.trim())) blockers.push("Each test step needs an action and an expected result.");
  if (design.acceptance_criteria_refs.some(quote => !criteria.includes(quote))) blockers.push("Replace acceptance-criteria links that are no longer in the story.");
  if (unavailableRules.length) blockers.push("Remove unavailable knowledge-rule links before saving.");
  if (state?.current_context?.source_context_changed && !acknowledged) blockers.push("Confirm that you reviewed the changed source context.");
  if (assertions.length > 20) blockers.push("Keep additional expected outcomes to 20 lines or fewer.");
  if (clean(design.cleanup).length > 15 || clean(design.preconditions).length > 15) blockers.push("Keep cleanup and preconditions to 15 lines each or fewer.");
  const activeVersion = state?.versions.find(version => version.version_id === state.active_version_id);
  const mayApprove = !archived && (state?.approval_policy?.can_approve ?? canApprove);
  const adminOnly = state?.approval_policy?.admin_only ?? true;
  const drafts = state?.versions.filter(version => version.status === "draft"
    && (version.parent_version_id ?? null) === state.active_version_id);
  const candidate = drafts?.find(version => version.version_id === approvalId) || drafts?.[0];

  function draftContent(current = design) {
    return { ...current, preconditions: clean(current.preconditions), assertions: clean(current.assertions),
      cleanup: clean(current.cleanup), acceptance_criteria_refs: clean(current.acceptance_criteria_refs), rule_references: clean(current.rule_references),
      public_data: Object.entries(current.public_data).map(([name, value]) => ({ name, value })) };
  }
  async function checkDraft(current = design) {
    setReadiness(undefined);
    setReplacementEdits({});
    const result: DraftReadiness = await post(`${base}/draft-readiness`, {
      environment_id: executionTarget.environment_id, credential_role: executionTarget.credential_role, case: draftContent(current),
    });
    setReadiness(result);
  }
  const replacements = readiness?.replacements || [];
  const replacementKey = (item: StepReplacement) => `${item.step_index}:${item.field}`;
  const replacementValue = (item: StepReplacement) => replacementEdits[replacementKey(item)] ?? item.suggestion ?? "";
  const changes = replacements.filter(item => {
    const original = design.procedure[item.step_index]?.[item.field];
    const value = replacementValue(item).trim();
    return original !== undefined && value && value !== original;
  });
  async function replaceAndRecheck() {
    const procedure = design.procedure.map(step => ({ ...step }));
    for (const item of changes) procedure[item.step_index][item.field] = replacementValue(item).trim();
    update({ procedure });
    await checkDraft({ ...design, procedure });
  }
  async function save() {
    if (blockers.length) throw new Error("Resolve the listed items before saving.");
    const content = draftContent();
    const fingerprint = JSON.stringify([content, parent, acknowledged, state?.current_context]);
    if (saveKey.current?.fingerprint !== fingerprint) saveKey.current = { fingerprint, key: crypto.randomUUID().replaceAll("-", "") };
    const version: Version = await post(base, { case: content, parent_version_id: parent, acknowledge_source_changes: acknowledged, idempotency_key: saveKey.current.key });
    await load(); setApprovalId(version.version_id); setDirty(false); setReviewed(false);
    setMessage("Draft saved. Review the saved steps and expected results below, then approve the test case.");
  }
  function reviewDraft(version: Version) {
    setDesign(version.case); setParent(state?.active_version_id || null);
    setAcknowledged(false); setReviewed(false); setDirty(false); setApprovalId(version.version_id); setReadiness(undefined); saveKey.current = null;
  }
  async function download(version: Version, format: "json" | "text") {
    const response = await apiFetch(`${base}/${version.version_id}/export?format=${format}`);
    if (!response.ok) throw new Error("Could not export this approved version.");
    const artifact = response.data;
    const url = URL.createObjectURL(new Blob([artifact.content], { type: artifact.media_type }));
    const link = document.createElement("a"); link.href = url; link.download = artifact.filename;
    document.body.appendChild(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 0);
    setMessage(version.stale ? "Historical approved version exported; its source context requires review." : "Approved test case exported for manual use.");
  }

  return <>
    {state ? <TestCasePreview testcase={testcase} version={activeVersion || candidate} />
      : error && !open ? <p role="alert">{error}</p> : <p>Loading saved test design…</p>}
    <details className="border rounded p-3" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer font-medium">{archived ? "Saved test designs" : "Review & approve test case"}</summary>
      {open && <div className="space-y-4 mt-3 test-design-review">
    {!archived && <div className="design-guide"><strong>1. Edit test steps → 2. Save draft → 3. Review &amp; approve</strong><p>Approval applies to an exact saved version. It does not start a test execution.</p></div>}
    {state && <p role="status">{archived ? "Archived test case" : state.review_required ? "Test case needs review" : "An approved version is available"}</p>}
    {!archived && !mayApprove && adminOnly && <p>A project administrator must approve the saved draft. You can prepare it for review.</p>}
    {error && <p role="alert">{error}</p>}{message && <p role="status">{message}</p>}
    {!archived && !adminOnly && <p>Any authorized project member can approve the saved version.</p>}
    {!archived && <><fieldset disabled={busy || !state} className="space-y-3"><legend className="font-semibold">Test case draft</legend>
      <label className="block">Test case title<input className="border rounded w-full p-2" value={design.title} maxLength={240} onChange={event => update({ title: event.target.value })} /></label>
      <label className="block">Purpose<textarea className="border rounded w-full p-2" value={design.purpose} maxLength={1500} onChange={event => update({ purpose: event.target.value })} /></label>
      <label className="block">Application role (optional)<input className="border rounded w-full p-2" value={design.role || ""} maxLength={100} onChange={event => update({ role: event.target.value || null })} /></label>
      <label className="block">Preconditions (optional, one per line)<textarea className="border rounded w-full p-2" value={design.preconditions.join("\n")} onChange={event => update({ preconditions: event.target.value.split("\n") })} /></label>
      {design.procedure.map((step, index) => <div className="border rounded p-2 space-y-2" key={index}>
        <label className="block">Test step {index+1}<textarea aria-label={`Test step ${index+1}`} className="border rounded w-full p-2" value={step.instruction} maxLength={2000} onChange={event => update({ procedure: design.procedure.map((item, i) => i === index ? { ...item, instruction: event.target.value } : item) })} /></label>
        <label className="block">Expected result {index+1}<textarea aria-label={`Expected result ${index+1}`} className="border rounded w-full p-2" value={step.expected} maxLength={2000} onChange={event => update({ procedure: design.procedure.map((item, i) => i === index ? { ...item, expected: event.target.value } : item) })} /></label>
        <button className="workspace-button" onClick={() => update({ procedure: design.procedure.filter((_, i) => i !== index) })}>Remove Test Step {index+1}</button>
      </div>)}
      <button className="workspace-button" disabled={design.procedure.length >= 40} onClick={() => update({ procedure: [...design.procedure, { instruction: "", expected: "" }] })}>Add Test Step</button>
      <details className="border rounded p-3 space-y-3" open={showExecutionFields} onToggle={event => setShowExecutionFields(event.currentTarget.open)}>
        <summary className="font-semibold">Execution checks and cleanup</summary>
        <label className="block">Additional expected results (one per line)<textarea className="border rounded w-full p-2" value={design.assertions.join("\n")}
          onChange={event => update({ assertions: event.target.value.split("\n") })} /></label>
        <label className="block">Cleanup (one per line)<textarea className="border rounded w-full p-2" value={design.cleanup.join("\n")}
          onChange={event => update({ cleanup: event.target.value.split("\n") })} /></label>
        {clean(design.cleanup).length > 0 && <p>Cases with required cleanup can run manually. Clear cleanup here only if the case needs none.</p>}
        {state?.automation_wording && <details><summary>Supported automation wording</summary><pre className="whitespace-pre-wrap text-sm">{state.automation_wording}</pre></details>}
        {showExecutionFields && canApprove && state?.automation_wording && <>
          <ExecutionEnvironmentFields projectId={projectId} value={executionTarget} disabled={busy} showBrowser={false}
            onChange={selection => { setExecutionTarget(selection); setReadiness(undefined); }} />
          <button type="button" className="workspace-button workspace-primary" disabled={busy || !executionTarget.environment_id || blockers.length > 0}
            onClick={() => void action(() => checkDraft())}>{readiness ? "Recheck draft automation readiness" : "Check draft automation readiness"}</button>
        </>}
        {readiness && (readiness.issues.length > 0
          ? <div className="space-y-3" aria-label="Draft readiness issues">
            {readiness.issues.filter(issue => !replacements.some(item => item.issue === issue)).map(issue => <p key={issue}>{issue}</p>)}
            {replacements.map(item => <div className="border rounded p-3 space-y-2" key={replacementKey(item)}>
              <p className="font-semibold">{item.issue}</p>
              <p>Current wording: {design.procedure[item.step_index]?.[item.field]}</p>
              <label className="block">{`Replacement for step ${item.step_index + 1} ${item.field === "instruction" ? "action" : "expected result"}`}
                <textarea aria-label={`Replacement for step ${item.step_index + 1} ${item.field === "instruction" ? "action" : "expected result"}`}
                  className="border rounded w-full p-2" maxLength={2000} value={replacementValue(item)}
                  onChange={event => setReplacementEdits(current => ({ ...current, [replacementKey(item)]: event.target.value }))} />
              </label>
              {!item.suggestion && <p>Enter supported wording if it preserves the test intent. Otherwise, run this step manually.</p>}
            </div>)}
            {!!replacements.length && <button type="button" className="workspace-button workspace-primary" disabled={busy || !changes.length}
              onClick={() => void action(replaceAndRecheck)}>Apply replacements and recheck</button>}
          </div>
          : <p role="status">The draft uses supported automation steps and checks. Save and approve it before creating an execution.</p>)}
      </details>
      <fieldset className="space-y-2"><legend className="font-semibold">{state?.current_context?.criteria_basis ? "Requirements covered (optional)" : "Acceptance criteria covered (optional)"}</legend><p>Optionally select relevant approved or provisional requirements.</p>
        {!criterionOptions.length && <p>No criteria available to link.</p>}
        {criterionOptions.map((quote, index) => <label className="review-choice" key={quote}><input type="checkbox" checked={design.acceptance_criteria_refs.includes(quote)} disabled={!design.acceptance_criteria_refs.includes(quote) && design.acceptance_criteria_refs.length >= 15} onChange={event => update({ acceptance_criteria_refs: event.target.checked ? [...design.acceptance_criteria_refs, quote] : design.acceptance_criteria_refs.filter(value => value !== quote) })} /><span>Criterion {index+1}: {quote}{!criteria.includes(quote) && " (no longer in source story)"}</span></label>)}
      </fieldset>
      {(rules.length > 0 || unavailableRules.length > 0) && <fieldset className="space-y-2"><legend className="font-semibold">{state?.current_context?.design_basis === "approved_change" ? "Approved release requirements (optional)" : "Related approved product rules (optional)"}</legend><p>Link only rules that define this case’s expected behavior. This is separate from approving the test case.</p>
        {rules.map(rule => <label className="review-choice" key={rule.claim_id}><input type="checkbox" checked={design.rule_references.includes(rule.claim_id)} disabled={!design.rule_references.includes(rule.claim_id) && design.rule_references.length >= 30} onChange={event => update({ rule_references: event.target.checked ? [...design.rule_references, rule.claim_id] : design.rule_references.filter(id => id !== rule.claim_id) })} /><span>{rule.statement}</span></label>)}
        {unavailableRules.length > 0 && <div><p>Some existing rule links are unavailable in the approved knowledge version.</p><button className="workspace-button" onClick={() => update({ rule_references: design.rule_references.filter(id => !unavailableRules.includes(id)) })}>Remove unavailable rule links</button></div>}
      </fieldset>}
      {state?.current_context?.source_context_changed && <label className="review-choice"><input type="checkbox" checked={acknowledged} onChange={event => { setAcknowledged(event.target.checked); setDirty(true); setReviewed(false); }} />I reviewed copied content against changed approved knowledge and story analysis.</label>}
      {blockers.length > 0 && <div className="design-guide" role="status"><strong>Before saving</strong><ul>{blockers.map(item => <li key={item}>{item}</li>)}</ul></div>}
      <button className="workspace-button workspace-primary" disabled={busy || blockers.length > 0} onClick={() => void action(save)}>Save test case draft</button>
    </fieldset>
    <div ref={approvalSection} className="design-guide space-y-3" role="region" aria-label="Test case approval">
      <h3 className="font-semibold">Review &amp; approve saved draft</h3>
      {!candidate ? <p>{state?.active_version_id ? "This test case already has an approved version. Save a successor draft only when changes are needed." : "Save a draft first. The approval action becomes available after an authorized reviewer reviews its saved content."}</p> : <>
        <p>{candidate.case.title}{candidate.stale ? " · source changed; save a reviewed successor draft" : " · saved draft"}</p>
        {dirty ? <button className="workspace-button" disabled={busy} onClick={() => reviewDraft(candidate)} aria-label="Review saved draft">Review</button> : <>
          <ol className="list-decimal pl-6">{candidate.case.procedure.map((step, index) => <li key={index}><p>{step.instruction}</p><p>Expected: {step.expected}</p></li>)}</ol>
          <p>Acceptance-criteria links: {candidate.case.acceptance_criteria_refs.join("; ") || "None selected"}</p>
          {(candidate.case.assertions.length > 0 || candidate.case.cleanup.length > 0) && <details><summary>Saved execution checks and cleanup</summary>
            {candidate.case.assertions.length > 0 && <ul>{candidate.case.assertions.map((item, index) => <li key={index}>{item}</li>)}</ul>}
            {candidate.case.cleanup.length > 0 && <p>Cleanup: {candidate.case.cleanup.join("; ")}</p>}
          </details>}
          <details><summary>Saved review fields</summary><pre className="whitespace-pre-wrap text-sm">{JSON.stringify(candidate.case,
            (key, value) => ["assertions", "cleanup", "public_data"].includes(key) ? undefined : value, 2)}</pre></details>
          {mayApprove && <label className="review-choice"><input type="checkbox" disabled={busy || candidate.stale} checked={reviewed} onChange={event => setReviewed(event.target.checked)} />I reviewed the saved test steps, expected results and source links.</label>}
        </>}
      </>}
      {mayApprove && <button className="workspace-button workspace-primary" disabled={busy || !candidate || candidate.stale || dirty || !reviewed} onClick={() => candidate && void action(async () => { await post(`${base}/${candidate.version_id}/approve`, {}); if (onApproved) { onApproved(); return; } await load(); setReviewed(false); setMessage("Test case approved. No execution was started."); })}>Approve Test Case</button>}
      {candidate && dirty && <p>Editor changes are not included in the saved draft. Save your changes, or choose Review saved draft to load that exact version.</p>}
    </div></>}
    <button className="workspace-button" disabled={busy} onClick={() => void action(load)}>Refresh design review</button>
    {activeVersion && <details><summary>Export approved test case</summary>
      <button className="workspace-button" disabled={busy} onClick={() => void action(() => download(activeVersion, "text"))}>Export approved text</button>
      <button className="workspace-button" disabled={busy} onClick={() => void action(() => download(activeVersion, "json"))}>Export approved JSON</button>
    </details>}
      </div>}
    </details>
    {!!state?.versions.length && <ChangeHistory versions={state.versions} />}
  </>;
}
