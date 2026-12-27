"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/utils/api";
import { useFeatures } from "@/components/providers/FeatureFlagsProvider";
import OrangeHRMRun from "./OrangeHRMRun";

type CaseOption = { testcase_id: string; title: string; approved_version_id?: string };
type EnvironmentOption = { env_id: string; name?: string; env_type?: string };
type Check = { expected: string; proposed_check: string | null };
const casePageSize = 50;
type Preview = {
  title: string;
  target_url: string;
  version_id: string;
  environment_revision: number;
  steps: (Check & { action: string; proposed_actions: string[] })[];
  additional_expectations: Check[];
};

export default function AutomationPreview({ projectId }: { projectId: string }) {
  const [open, setOpen] = useState(false);
  return <details className="workspace-card" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer font-semibold">Preview automation</summary>
    {open && <PreviewForm projectId={projectId} />}
  </details>;
}

function PreviewForm({ projectId }: { projectId: string }) {
  const { enabled } = useFeatures();
  const [options, setOptions] = useState<{ cases: CaseOption[]; environments: EnvironmentOption[]; hasNext: boolean }>();
  const [page, setPage] = useState(0);
  const [testcase, setTestcase] = useState("");
  const [environment, setEnvironment] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const project = encodeURIComponent(projectId);

  useEffect(() => {
    const controller = new AbortController();
    const request = { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]) };
    Promise.all([
      apiFetch(`/testcases/project-list?project_id=${project}&skip=${page * casePageSize}&limit=${casePageSize + 1}`, request),
      apiFetch(`/projects/${project}/test-design/automation-preview/environments`, request),
    ]).then(([cases, environments]) => {
      if (!cases.ok || !environments.ok || !Array.isArray(cases.data) || !Array.isArray(environments.data)) throw new Error();
      if (!controller.signal.aborted) setOptions({
        cases: cases.data.slice(0, casePageSize).filter((item: CaseOption) => item.approved_version_id),
        environments: environments.data,
        hasNext: cases.data.length > casePageSize,
      });
    }).catch(() => {
      if (!controller.signal.aborted) setError("Could not load test cases and environments.");
    });
    return () => controller.abort();
  }, [project, page]);

  function changePage(nextPage: number) {
    setOptions(undefined);
    setTestcase("");
    setPreview(undefined);
    setError("");
    setPage(nextPage);
  }

  async function loadPreview() {
    setBusy(true);
    setError("");
    setPreview(undefined);
    try {
      const response = await apiFetch(`/projects/${project}/test-design/cases/${encodeURIComponent(testcase)}/automation-preview?environment_id=${encodeURIComponent(environment)}`, {
        cache: "no-store", signal: AbortSignal.timeout(15000),
      });
      if (response.ok) setPreview(response.data);
      else setError(typeof response.data?.detail === "string" ? response.data.detail : "Could not load the automation preview.");
    } catch {
      setError("Could not load the automation preview.");
    } finally {
      setBusy(false);
    }
  }

  return <div className="mt-3 space-y-4">
    <p>Review proposed actions and checks for the OrangeHRM sign-in pilot. Previewing does not open a browser.</p>
    {!options && !error && <p role="status">Loading test cases and environments…</p>}
    {options && <div className="flex flex-wrap items-end gap-3">
      <label>Approved test case<select className="workspace-input block" value={testcase} disabled={busy} onChange={event => { setTestcase(event.target.value); setPreview(undefined); setError(""); }}>
        <option value="">{options.cases.length ? "Choose a test case" : "No approved cases on this page"}</option>
        {options.cases.map(item => <option key={item.testcase_id} value={item.testcase_id}>{item.testcase_id} — {item.title}</option>)}
      </select></label>
      <label>Test environment<select className="workspace-input block" value={environment} disabled={busy} onChange={event => { setEnvironment(event.target.value); setPreview(undefined); setError(""); }}>
        <option value="">{options.environments.length ? "Choose an environment" : "No OrangeHRM environment configured"}</option>
        {options.environments.map(item => <option key={item.env_id} value={item.env_id}>{item.name || item.env_type || "Environment"} ({item.env_id})</option>)}
      </select></label>
      <button className="workspace-button" type="button" disabled={busy || !testcase || !environment} onClick={() => void loadPreview()}>{busy ? "Preparing preview…" : "Show preview"}</button>
    </div>}
    {options && (page > 0 || options.hasNext) && <div aria-label="Test case pages" className="flex gap-2">
      <button className="workspace-button" type="button" disabled={busy || page === 0} onClick={() => changePage(page - 1)}>Previous cases</button>
      <button className="workspace-button" type="button" disabled={busy || !options.hasNext} onClick={() => changePage(page + 1)}>Next cases</button>
    </div>}
    {error && <p role="alert">{error}</p>}
    {preview && <section className="space-y-3" aria-label="Proposed automation plan">
      <h3 className="font-semibold">{preview.title}</h3>
      <p className="break-all">{preview.target_url}</p>
      <ol className="list-decimal space-y-3 pl-5">
        {preview.steps.map((step, index) => <li key={index}>
          <p className="font-medium">{step.action}</p>
          <p>Expected result: {step.expected}</p>
          {step.proposed_actions.length ? <ul className="list-disc pl-5">{step.proposed_actions.map(action => <li key={action}>{action}</li>)}</ul> : <p>Action needs review.</p>}
          <p>{step.proposed_check ? `Proposed check: ${step.proposed_check}` : "Expected result needs a supported browser check."}</p>
        </li>)}
      </ol>
      {preview.additional_expectations.length > 0 && <div>
        <h4 className="font-semibold">Additional approved expectations</h4>
        <ul className="list-disc pl-5">{preview.additional_expectations.map((check, index) => <li key={index}>{check.expected} · {check.proposed_check || "Needs a supported browser check"}</li>)}</ul>
      </div>}
    </section>}
    {testcase && enabled("orangehrm_automation") && <OrangeHRMRun key={testcase}
      projectId={projectId} testcaseId={testcase} environmentId={environment} preview={preview} />}
  </div>;
}
