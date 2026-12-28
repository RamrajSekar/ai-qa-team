"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch } from "@/utils/api";
import { useFeatures } from "@/components/providers/FeatureFlagsProvider";
import ScenarioModal from "@/components/scenarios/ScenarioModal";
import TestCaseEditor from "./TestCaseEditor";
import ComplexitySelect, { type GenerationComplexity } from "./ComplexitySelect";

interface Source { id: string; title: string; description?:string; acceptance_criteria?:string }

interface ScenarioMatch {
  scenario_id: string;
  story_id: string;
  title: string;
  purpose: string;
  role: string | null;
  preconditions: string[];
  expected_outcome: string;
  approval_digest: string;
  linked: boolean;
  same_story: boolean;
}

interface ScenarioCoverage {
  revision: string;
  criteria: { criterion: string; covered: boolean; matches: ScenarioMatch[] }[];
}

const storyReviewErrors = new Set([
  "Review and approve the story before generating scenarios.",
  "Review the current story context before generating scenarios.",
  "Story changed. Review the updated story before generation.",
  "Knowledge changed or the approved change is not active. Review the current story context.",
]);

export default function CatalogCreation({ kind, projectId, onSaved }: {
  kind: "scenarios" | "testcases"; projectId: string; onSaved: () => Promise<void>;
}) {
  const { enabled } = useFeatures();
  const knowledgeEnabled=kind==="scenarios"&&enabled("product_knowledge","story_analysis");
  const [count, setCount] = useState(kind === "scenarios" ? 3 : 1);
  const [complexity, setComplexity] = useState<GenerationComplexity>("basic");
  const [open, setOpen] = useState(false);
  const [sources, setSources] = useState<Source[]>([]);
  const [source, setSource] = useState("");
  const [sourcePage, setSourcePage] = useState(0);
  const [more, setMore] = useState(false);
  const [operation, setOperation] = useState<"sources" | "generation" | "link" | null>(null);
  const busy = operation !== null;
  const generating = operation === "generation";
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [coverage, setCoverage] = useState<ScenarioCoverage | null>(null);
  const [coverageRevision, setCoverageRevision] = useState(0);
  const coveragePath = `/scenarios/coverage?project_id=${encodeURIComponent(projectId)}&story_id=${encodeURIComponent(source)}`;
  const uncovered = coverage?.criteria.filter(row => !row.covered).length ?? 0;
  const storyAnalysisHref = `/projects/${encodeURIComponent(projectId)}/stories/${encodeURIComponent(source)}#story-analysis`;
  const needsStoryReview = kind === "scenarios" && source && storyReviewErrors.has(error);

  const loadSources=useCallback(async (page = 0, preferred="") => {
    setOpen(true);
    setOperation("sources");
    setError("");
    setCoverage(null);
    setSources([]);
    setSource("");
    try {
      const path = kind === "scenarios" ? `/stories?project_id=${encodeURIComponent(projectId)}`
        : `/scenarios/project-list?project_id=${encodeURIComponent(projectId)}&skip=${page * 100}&limit=100`;
      const response = await apiFetch(path);
      if (!response.ok || !Array.isArray(response.data)) throw new Error("Could not load source records.");
      let rows: { story_id: string; scenario_id: string; title: string; approved?: boolean; description?:string; acceptance_criteria?:string }[] = response.data;
      if(kind==="scenarios"&&preferred&&!rows.some(row=>row.story_id===preferred)){
        const direct=await apiFetch(`/stories/${encodeURIComponent(preferred)}?project_id=${encodeURIComponent(projectId)}`);
        if(direct.ok&&direct.data?.story_id===preferred)rows=[...rows,direct.data];
      }
      setSources(rows.filter(row => kind === "scenarios" || row.approved).map(row => ({
        id: kind === "scenarios" ? row.story_id : row.scenario_id, title: row.title,description:row.description,acceptance_criteria:row.acceptance_criteria,
      })));
      if(preferred&&rows.some(row=>row.story_id===preferred))setSource(preferred);
      setMore(kind === "testcases" && rows.length === 100);
      setSourcePage(page);
    } catch (failure) { setError(failure instanceof Error ? failure.message : "Could not load source records."); }
    finally { setOperation(null); }
  },[kind,projectId]);
  useEffect(() => {
    if (kind !== "scenarios") return;
    let active = true;
    const preferred = new URL(window.location.href).searchParams.get("story_id");
    if (preferred) queueMicrotask(() => { if (active) void loadSources(0, preferred); });
    return () => { active = false; };
  }, [kind, loadSources]);

  useEffect(() => {
    if (!knowledgeEnabled || !open || !source) return;
    const controller = new AbortController();
    apiFetch(coveragePath, { signal: controller.signal }).then(response => {
      if (controller.signal.aborted) return;
      if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Could not check scenario coverage.");
      setCoverage(response.data);
    }).catch(failure => {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "Could not check scenario coverage.");
    });
    return () => controller.abort();
  }, [coveragePath, coverageRevision, knowledgeEnabled, open, source]);

  function refreshCoverage() {
    setCoverage(null);
    setCoverageRevision(revision => revision + 1);
  }

  async function linkScenario(criterion: string, match: ScenarioMatch) {
    if (!coverage) return;
    setOperation("link");
    setError("");
    setMessage("");
    try {
      const response = await apiFetch(coveragePath, { method: "POST", body: JSON.stringify({
        revision: coverage.revision, criterion, scenario_id: match.scenario_id, approval_digest: match.approval_digest,
      }) });
      if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Could not link the approved scenario.");
      setCoverage(response.data);
      setMessage(`${match.scenario_id} linked to this criterion.`);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not link the approved scenario.");
      refreshCoverage();
    } finally { setOperation(null); }
  }

  async function generate() {
    setOperation("generation");
    setError("");
    setMessage("");
    try {
      const requestId = crypto.randomUUID().replaceAll("-", "");
      const path = kind === "scenarios"
        ? `/scenarios/generate-from-story?story_id=${encodeURIComponent(source)}&project_id=${encodeURIComponent(projectId)}&count=${count}&complexity=${complexity}&request_id=${requestId}${knowledgeEnabled?"&approved_story=true":""}`
        : `/testcases/generate?scenario_id=${encodeURIComponent(source)}&project_id=${encodeURIComponent(projectId)}&count=${count}&complexity=${complexity}&request_id=${requestId}`;
      const response = await apiFetch(path, { method: "POST",
        aiProgress: kind === "scenarios" ? "Generating scenarios…" : "Generating test cases…" });
      if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : response.data?.detail?.message || "Generation could not be completed.");
      if (kind === "scenarios" && !response.data?.scenarios?.length) {
        setMessage(response.data?.summary?.message || "No scenarios were generated.");
        if (knowledgeEnabled) refreshCoverage();
        return;
      }
      if (kind === "scenarios") {
        setMessage(response.data.summary?.message || `${response.data.scenarios.length} scenarios generated.`);
      } else {
        const drafts: { automation_generation_check?: { status: string } }[] = Array.isArray(response.data) ? response.data : [];
        const manual = drafts.filter(item => item.automation_generation_check?.status === "needs_manual").length;
        setMessage(`${drafts.length} detailed test cases generated.${manual ? ` ${manual} ${manual === 1 ? "case has" : "cases have"} checks to review for manual testing.` : ""} Review before approval.`);
      }
      await onSaved();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Generation could not be completed.");
      if (knowledgeEnabled) refreshCoverage();
    }
    finally { setOperation(null); }
  }

  return <div className="design-create space-y-3">
    <button className="workspace-button workspace-primary" aria-expanded={open} disabled={busy} onClick={() => void loadSources()}>Add or generate {kind === "scenarios" ? "scenario" : "test case"}</button>
    {open && <div className="design-create-body space-y-3">
      <label className="block">{kind === "scenarios" ? "Source story" : "Approved source scenario"}
        <select aria-label={kind==="scenarios"?"Source story":"Approved source scenario"} className="border rounded p-2 ml-3" value={source} disabled={busy} onChange={event => {setSource(event.target.value);setCoverage(null);setError("");setMessage("");}}>
          <option value="">Select a source</option>
          {sources.map(row => <option key={row.id} value={row.id}>{row.id} — {row.title}</option>)}
        </select>
      </label>
      {!busy && sources.length === 0 && <p>No eligible sources on this page. Add a story or approve a scenario first.</p>}
      {kind==="scenarios"&&source&&<details><summary>Selected Story</summary><p>{sources.find(row=>row.id===source)?.description}</p><p className="whitespace-pre-wrap">{sources.find(row=>row.id===source)?.acceptance_criteria || "No acceptance criteria provided."}</p><Link className="workspace-button" href={storyAnalysisHref}>Review story</Link></details>}
      {knowledgeEnabled && source && <section aria-label="Scenario coverage" className="space-y-2">
        <h3 className="font-semibold">Scenario coverage</h3>
        {!coverage && (error
          ? <button type="button" className="workspace-button" disabled={busy} onClick={() => { setError(""); refreshCoverage(); }}>Retry coverage check</button>
          : <p role="status">Checking project scenarios…</p>)}
        {coverage && <p role="status">{coverage.criteria.length === 0 ? "No reviewed criteria available." : uncovered === 0 ? "All criteria have approved coverage." : `${uncovered} of ${coverage.criteria.length} criteria still need coverage.`}</p>}
        {coverage?.criteria.some(row => !row.covered && row.matches.length > 0) &&
          <p className="text-sm">Expand an approved match to review its conditions and expected outcome before linking it.</p>}
        {coverage?.criteria.map(row => <div key={row.criterion} className="space-y-2 rounded border p-3">
          <p className="break-words font-medium">{row.criterion}</p>
          <p className="text-sm">{row.covered ? "Covered" : row.matches.length ? "Approved matches available" : "Uncovered"}</p>
          {row.matches.map(match => <details key={match.scenario_id} className="text-sm">
            <summary className="cursor-pointer break-words">
              {match.scenario_id} · {match.title} · {match.linked ? "Linked" : match.same_story ? "Approved for this story" : `From ${match.story_id}`}
            </summary>
            <div className="space-y-2 py-2">
              <p>{match.purpose}</p>
              {match.role && <p>Role: {match.role}</p>}
              {match.preconditions.length > 0 && <p>Preconditions: {match.preconditions.join("; ")}</p>}
              <p>Expected outcome: {match.expected_outcome}</p>
              {!match.same_story && <div className="flex flex-wrap items-center gap-2">
                <Link className="underline" href={`/projects/${encodeURIComponent(projectId)}/stories/${encodeURIComponent(match.story_id)}`}>View source story</Link>
                {!match.linked && <button type="button" className="workspace-button" disabled={busy}
                  onClick={() => void linkScenario(row.criterion, match)}>Link scenario</button>}
              </div>}
            </div>
          </details>)}
        </div>)}
      </section>}
      <div className="story-generation-bar">
      {knowledgeEnabled&&source&&<p className="text-sm">Uses the approved story and its reviewed context. Generated drafts require review.</p>}
      <div className="space-y-3">
      <ComplexitySelect value={complexity} onChange={setComplexity} disabled={busy} />
      <label className="block">Requested count <input aria-label={kind==="scenarios"?"Requested scenarios":"Requested count"} type="number" min={1} max={20} value={count} onChange={event => setCount(Math.max(1, Math.min(20, Number(event.target.value) || 1)))} /></label>
      <div className="catalog-actions">
        <button className="workspace-button" disabled={busy || !source} onClick={() => setEditing(true)}>Add manually</button>
        <button className="workspace-button workspace-primary" aria-busy={generating} disabled={busy || !source || (knowledgeEnabled && (!coverage || !uncovered)) || (kind === "scenarios" && !enabled("story_management"))} onClick={() => void generate()}>
          {kind === "scenarios" ? "Generate scenarios with AI" : "Generate test case"}
        </button>
        <button className="workspace-button" disabled={busy} onClick={() => setOpen(false)}>Close</button>
      </div>
      </div></div>
      {kind === "testcases" && <p className="text-sm">Generate detailed steps and expected results from approved scenarios.</p>}
      {kind === "testcases" && <div className="catalog-actions">
        <button disabled={busy || sourcePage === 0} onClick={() => void loadSources(sourcePage - 1)}>Previous sources</button>
        <button disabled={busy || !more} onClick={() => void loadSources(sourcePage + 1)}>Next sources</button>
      </div>}
    </div>}
    {needsStoryReview ? <div className="space-y-2">
      <div role="alert">
        <p className="font-semibold">Story review required for {source}</p>
        <p>Open the story to check its review status. If the knowledge comparison needs a refresh, run Check against product knowledge and review the findings before retrying.</p>
      </div>
      <Link className="workspace-button" href={storyAnalysisHref}>Open story analysis</Link>
    </div> : error && <p role="alert">{error}</p>}{message && <p role="status">{message}</p>}
    {editing && kind === "scenarios" && <ScenarioModal open storyId={source} projectId={projectId}
      onClose={() => setEditing(false)} onSaved={onSaved} />}
    {editing && kind === "testcases" && <TestCaseEditor create projectId={projectId}
      testcase={{ testcase_id: "", scenario_id: source, title: "", status: "draft", steps: [] }}
      onClose={() => setEditing(false)} onSaved={async () => { setEditing(false); await onSaved(); }} />}
  </div>;
}
