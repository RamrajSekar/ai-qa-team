"use client";
import { useEffect, useRef, useState } from "react";
import { knowledgeRequest, type Claim, type Source, type TrainingSession, type TrainingProposal } from "./knowledgeApi";
import { DesignBadge } from "@/components/projects/DesignWorkspace";
import { IconAction } from "@/components/ui/icon-action";

function BusinessFlowEvidence({ review, proposed }: {
  review: NonNullable<TrainingSession["business_flow_review"]>;
  proposed: string;
}) {
  return <>
    {review.previous && <details className="rounded-lg border border-[var(--ws-border)] p-3">
      <summary className="cursor-pointer font-semibold">Current approved flow</summary>
      <p className="mt-2 whitespace-pre-wrap [overflow-wrap:anywhere]">{review.previous}</p>
      <p className="mt-2">Approving this correction replaces the current flow for this role and conditions.</p>
    </details>}
    {review.similar.map(match => <details key={match.title} className="rounded-lg border border-[var(--ws-border)] p-3">
      <summary className="cursor-pointer font-semibold">
        <DesignBadge tone={match.conflict ? "negative" : "warning"}>{match.conflict ? "Conflict" : "Possible duplicate"}</DesignBadge>
        <span className="ml-2 [overflow-wrap:anywhere]">{match.title}</span>
      </summary>
      <div className="mt-3 grid gap-3 lg:grid-cols-2">
        <div className="min-w-0"><h4 className="font-semibold">Proposed flow</h4><p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{proposed}</p></div>
        <div className="min-w-0"><h4 className="font-semibold">Approved flow</h4><p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{match.evidence}</p></div>
      </div>
    </details>)}
    {review.similar.some(match => match.conflict) && <p role="alert">
      This flow conflicts with approved steps. Reject it or submit a correction in Teach using the approved flow’s title.
    </p>}
  </>;
}

export default function TrainingReview({ initial, base, canApprove, onSession, onRefresh, onInspect, onPendingChange, currentVersionId, sources }: {
  initial: TrainingSession; base: string; canApprove: boolean; onSession: (session: TrainingSession) => void;
  onRefresh: () => Promise<void>; onInspect: (id: string) => void;
  onPendingChange: (pending: boolean) => void;
  currentVersionId: string | null;
  sources: Source[];
}) {
  const [session, setSession] = useState(initial);
  const [proposals, setProposals] = useState(initial.proposals);
  const [answers, setAnswers] = useState(initial.clarification_answers);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [autoSaving, setAutoSaving] = useState(false);
  const edits = useRef(0);
  const [reason, setReason] = useState(initial.removal_reason || "");
  const [error, setError] = useState("");
  const [editId, setEditId] = useState<string | null>(null);
  const [saveNote, setSaveNote] = useState("Review progress saved");
  const path = `${base}/training/${session.review_id}`;
  const editable = session.state === "reviewing" && session.extraction_state === "completed";
  useEffect(() => { onPendingChange(dirty || saving || autoSaving); }, [dirty, saving, autoSaving, onPendingChange]);
  useEffect(() => () => onPendingChange(false), [onPendingChange]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); };
    const guard = (event: MouseEvent) => {
      const link = (event.target as Element)?.closest("a");
      if (link && new URL(link.href).pathname !== window.location.pathname) {
        event.preventDefault(); event.stopPropagation();
        setSaveNote("Wait for Review progress saved before navigating away.");
      }
    };
    window.addEventListener("beforeunload", warn);
    document.addEventListener("click", guard, true);
    return () => { window.removeEventListener("beforeunload", warn); document.removeEventListener("click", guard, true); };
  }, [dirty]);

  useEffect(() => {
    if (!dirty || saving || autoSaving || !editable || error) return;
    const timer = setTimeout(() => {
      const submittedEdit = edits.current;
      setAutoSaving(true); setSaveNote("Saving review progress…");
      void knowledgeRequest<TrainingSession>(path + "/review", {
        expected_revision: session.revision, proposals, clarification_answers: answers, removal_reason: reason,
      }).then(result => {
        setSession(result); onSession(result);
        const unchanged = edits.current === submittedEdit;
        setDirty(!unchanged); setSaveNote(unchanged ? "Review progress saved" : "Unsaved changes");
      }).catch(failure => { setError(failure instanceof Error ? failure.message : "Could not save review. Refresh status before continuing.");
        setSaveNote("Changes not saved. Refresh status to reconcile before continuing.");
      }).finally(() => setAutoSaving(false));
    }, 450);
    return () => clearTimeout(timer);
  }, [dirty, saving, autoSaving, editable, error, path, session.revision, proposals, answers, reason, onSession]);

  function update(id: string, changes: Partial<TrainingProposal>, claimChanges?: Partial<Claim>) {
    edits.current++;
    setProposals(items => items.map(item => item.claim.claim_id === id ? {
      ...item, ...changes, claim: { ...item.claim, ...claimChanges },
    } : item)); setDirty(true); setError(""); setSaveNote("Unsaved changes");
  }

  async function perform(work: () => Promise<TrainingSession>) {
    setSaving(true); setError("");
    try { const result = await work(); setSession(result); setProposals(result.proposals); setAnswers(result.clarification_answers);
      setDirty(false); if (result.state !== "reviewing") setEditId(null);
      setSaveNote("Review progress saved"); onSession(result); await onRefresh(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "Could not complete request. Refresh status."); }
    finally { setSaving(false); }
  }
  const unresolved = proposals.some(item => (item.decision !== "confirmed" && item.decision !== "rejected") ||
    (item.decision === "confirmed" && item.clarification_question?.trim() && !item.clarification_answer?.trim())) || Object.values(answers).some(value => !value.trim());
  const accepted = proposals.some(item => item.decision === "confirmed") || session.removed_claim_ids.length > 0;
  const noChanges = !session.removed_claim_ids.length && proposals.every(item => item.decision === "rejected");
  const hasUndecided = proposals.some(item => item.decision === "pending");
  const flowReview = session.business_flow_review;
  const flowConflict = flowReview?.similar.some(item => item.conflict) ?? false;
  const singleProposal = proposals.length === 1 && session.removed_claim_ids.length === 0;
  const draftVersion = session.saved_version?.status === "draft" ? session.saved_version : undefined;
  const canApproveDraft = canApprove && !!draftVersion;
  const stale = session.base_version_id !== currentVersionId;
  const decisionBlocked = dirty || saving || autoSaving || !!error;
  const unansweredQuestions = Object.values(answers).some(value => !value.trim());

  async function approveVersion(versionId: string) {
    await knowledgeRequest(`${base}/versions/${versionId}/approve`, {});
    return knowledgeRequest<TrainingSession>(path);
  }

  async function finishReview(revision: number) {
    const saved = await knowledgeRequest<TrainingSession>(path + "/save", { expected_revision: revision });
    if (!canApprove || !saved.saved_version || saved.saved_version.status === "approved") return saved;
    // Keep the immutable draft visible if publication fails or its outcome is uncertain.
    setSession(saved);
    onSession(saved);
    return approveVersion(saved.saved_version.version_id);
  }

  async function acceptSingleProposal(item: TrainingProposal) {
    const reviewed = await knowledgeRequest<TrainingSession>(path + "/review", {
      expected_revision: session.revision,
      proposals: [{ ...item, decision: "confirmed" }],
      clarification_answers: answers,
      removal_reason: reason,
    });
    setSession(reviewed);
    setProposals(reviewed.proposals);
    onSession(reviewed);
    return finishReview(reviewed.revision);
  }
  return <section aria-label="Training review" className="workspace-card p-5 space-y-4">
    <div><h2>{session.mode === "removal" ? "Review removal" : session.mode === "correction" ? "Review correction" : "Review knowledge"}</h2>{session.mode === "training" && <p>{session.title}</p>}</div>

    {session.state !== "rejected" && stale && session.saved_version?.status !== "approved" && <div className="design-state">
      {flowReview ? <p>Approved knowledge changed. Submit the flow again in Teach to check it against the current version.</p> : <>
      <p>Knowledge changed. Review your saved proposals against the current version; no new AI request is needed.</p>
      <button className="workspace-button" disabled={dirty || saving} onClick={() => void perform(() => knowledgeRequest(path + "/rebase", {
        request_id: crypto.randomUUID().replaceAll("-", ""), expected_revision: session.revision,
      }))}>Review against current knowledge</button>
      </>}
    </div>}
    {session.extraction_state !== "completed" && <>
      <p role="status">{session.extraction_state === "running" ? "Extraction is running. Refresh status; no automatic retry will occur." : session.extraction_state === "uncertain" ? "The extraction outcome is uncertain. Refresh first. An explicit retry may spend another AI request." : "Training is saved. Extraction has not started."}</p>
      {session.extraction_state !== "running" && <button className="workspace-button" disabled={saving} onClick={() => {
        const uncertain = session.extraction_state === "uncertain";
        if (uncertain && !window.confirm("Retry extraction? The previous request may already have been charged. This explicit retry may use another AI request.")) return;
        void perform(() => knowledgeRequest(path + "/extract", { retry_uncertain: uncertain, expected_attempt: session.attempt }, "Extracting knowledge…"));
      }}>{session.extraction_state === "uncertain" ? "Retry extraction explicitly" : "Start extraction"}</button>}
    </>}
    {session.mode === "removal" && <div>
      <label>Reason for removal<textarea aria-label="Reason for removal" disabled={!editable || saving} className="border rounded w-full" maxLength={2000} value={reason} onChange={event=>{edits.current++;setReason(event.target.value);setDirty(true);setError("");}} /></label>
      <h3>Affected scenarios and test cases</h3><p>Affected designs need review. Execution history stays unchanged.</p>
      {Object.entries(session.removal_impact || {}).map(([kind,rows])=><div key={kind}><strong>{kind === "scenarios" ? "Scenarios" : "Test cases"}</strong>{rows.length ? rows.map(row=><p key={row.id}>{row.title}</p>) : <p>No linked items found.</p>}</div>)}
    </div>}
    <div className="flex flex-wrap items-center gap-2">
    {session.state === "reviewing" && session.extraction_state !== "running" && !(singleProposal && editable) && <IconAction action="delete" label="Discard request" disabled={dirty || saving || autoSaving} onClick={()=>{
      if(!window.confirm("Discard this pending request? Current approved knowledge will not change."))return;
      void perform(()=>knowledgeRequest(path+"/discard",{expected_revision:session.revision}));
    }} />}
      {editable && proposals.length > 1 && <>{(["confirmed","rejected"] as const).map(decision=><IconAction key={decision}
        action={decision === "confirmed" ? "approveAll" : "rejectAll"} label={decision === "confirmed" ? "Approve all undecided" : "Reject all undecided"}
        disabled={saving || !hasUndecided || (flowConflict && decision === "confirmed")} onClick={()=>{edits.current++;setProposals(items=>items.map(item=>item.decision === "pending" ? {...item,decision} : item));setDirty(true);setError("");}} />)}</>}
    </div>
    {proposals.length > 0 && <h3>{session.mode === "correction" ? "Corrections" : "Additions"}</h3>}
    <fieldset disabled={saving} className="space-y-4 border-0 p-0 m-0">
      {proposals.length > 0 && <div className="design-table workspace-table-scroll" role="region" aria-label="Knowledge proposals" tabIndex={0}>
        <table aria-label="Knowledge review proposals"><thead><tr><th scope="col">Knowledge</th><th scope="col">Category</th><th scope="col">Information type</th><th scope="col">Status</th>{(editable || (singleProposal && canApproveDraft)) && <th scope="col">Actions</th>}</tr></thead>
        <tbody>{proposals.map((item, index) => {
          const isBusinessFlow = item.claim.claim_id.startsWith("FLOW_");
          const needsClarification = unansweredQuestions || !!(item.clarification_question?.trim() && !item.clarification_answer?.trim());
          const acceptBlocked = decisionBlocked || stale || flowConflict || needsClarification;
          return <tr key={item.claim.claim_id} aria-label={`Proposal ${index + 1}`}>
        <td className="min-w-64 space-y-2">
        <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{item.claim.statement}</p>
        {(!isBusinessFlow || item.claim.quote !== item.claim.statement) && <details><summary>Source excerpt</summary><blockquote className="[overflow-wrap:anywhere]">{item.claim.quote}</blockquote><IconAction action="view" label="Inspect source" onClick={() => onInspect(item.claim.source_id)} /></details>}
        {item.claim.segment_index !== null && <p>Transcript segment {item.claim.segment_index + 1}</p>}
        {isBusinessFlow && flowReview && <BusinessFlowEvidence review={flowReview} proposed={item.claim.statement} />}
        {singleProposal && editable && needsClarification && <p>Answer the clarification before approving.</p>}
        {item.decision === "clarify" && <p>{isBusinessFlow ? "Review the flow to clarify, then approve or reject." : "Use the source evidence to clarify, then approve or reject."}</p>}
        {editable && (singleProposal || item.decision !== "rejected") && (item.decision === "clarify" || item.clarification_question) && <div className="space-y-2">
          <label className="block">Clarification question<textarea aria-label="Clarification question" className="border rounded w-full" maxLength={1000} value={item.clarification_question || ""} onChange={event => update(item.claim.claim_id, { clarification_question: event.target.value, decision: "clarify" })} /></label>
          <label className="block">Clarification answer<textarea aria-label="Clarification answer" className="border rounded w-full" maxLength={2000} value={item.clarification_answer || ""} onChange={event => update(item.claim.claim_id, { clarification_answer: event.target.value, decision: "clarify" })} /></label>
        </div>}
        {editable && editId === item.claim.claim_id && <div className="space-y-3">
          <label className="block">Rule statement<textarea aria-label="Rule statement" className="border rounded w-full" maxLength={1500} value={item.claim.statement} onChange={event => update(item.claim.claim_id, { decision: "pending" }, { statement: event.target.value })} /></label>
          <label className="block">Information type<select value={item.claim.epistemic_status} onChange={event => update(item.claim.claim_id, { decision: "pending" }, { epistemic_status: event.target.value as Claim["epistemic_status"] })}>{["expected", "observed", "inferred", "unknown"].map(value => <option key={value}>{value}</option>)}</select></label>
          <p>Corrections need source evidence. Preserve exact quotes.</p>
          <label className="block">Supporting source<select value={item.claim.source_id} onChange={event => update(item.claim.claim_id, {decision:"pending"}, {source_id:event.target.value, segment_index:sources.find(source=>source.source_id===event.target.value)?.segments.length ? 0 : null})}>
            {!sources.some(source=>source.source_id===item.claim.source_id) && <option value={item.claim.source_id}>Current source evidence</option>}
            {sources.map(source=><option key={source.source_id} value={source.source_id}>{source.title}</option>)}
          </select></label>
          {!!sources.find(source=>source.source_id===item.claim.source_id)?.segments.length && <label>Transcript segment<select value={item.claim.segment_index ?? 0} onChange={event=>update(item.claim.claim_id,{decision:"pending"},{segment_index:Number(event.target.value)})}>{sources.find(source=>source.source_id===item.claim.source_id)?.segments.map((segment,index)=><option key={index} value={index}>{segment.start_seconds}–{segment.end_seconds}s</option>)}</select></label>}
          <label className="block">Exact source quote<textarea aria-label="Exact source quote" className="border rounded w-full" maxLength={1200} value={item.claim.quote} onChange={event => update(item.claim.claim_id, { decision: "pending" }, { quote: event.target.value })} /></label>
        </div>}
        </td>
        <td>{item.claim.category.replaceAll("_", " ")}</td>
        <td>{item.claim.epistemic_status}</td>
        <td><DesignBadge tone={item.decision === "confirmed" ? (session.saved_version?.status === "approved" ? "positive" : "neutral") : item.decision === "rejected" ? "negative" : "warning"}>
          {item.decision === "confirmed" ? (session.saved_version?.status === "approved" ? "Approved" : draftVersion ? "Awaiting approval" : "Accepted") : item.decision === "clarify" ? "Needs clarification" : item.decision}
        </DesignBadge></td>
        {editable && <td><div className="flex w-max items-center gap-2">
          {singleProposal && !canApprove ? <button type="button" className="workspace-button"
            disabled={acceptBlocked} onClick={() => void perform(() => acceptSingleProposal(item))}>
            Submit for approval
          </button> : <IconAction action="approve" label="Approve proposal"
            disabled={singleProposal ? acceptBlocked : isBusinessFlow && flowConflict}
            onClick={() => singleProposal ? void perform(() => acceptSingleProposal(item)) : update(item.claim.claim_id, { decision: "confirmed" })} />}
          {!isBusinessFlow && <IconAction action="edit" label="Edit" onClick={() => setEditId(editId === item.claim.claim_id ? null : item.claim.claim_id)} />}
          <IconAction action="reject" label="Reject" disabled={singleProposal && decisionBlocked} onClick={() => {
            if (singleProposal) {
              void perform(() => knowledgeRequest(path + "/discard", { expected_revision: session.revision }));
            } else {
              update(item.claim.claim_id, { decision: "rejected" }, session.proposals.find(proposal => proposal.claim.claim_id === item.claim.claim_id)?.claim);
            }
          }} />
          <IconAction action="clarify" label="Clarify" onClick={() => update(item.claim.claim_id, { decision: "clarify" })} />
        </div></td>}
        {singleProposal && canApprove && draftVersion && <td><IconAction action="approve" label="Approve proposal"
          disabled={decisionBlocked || stale} onClick={() => void perform(() => approveVersion(draftVersion.version_id))} /></td>}
      </tr>;
      })}</tbody></table></div>}
      {(!noChanges || singleProposal) && session.clarification_questions.map(question => <label className="block" key={question}>{question}<textarea aria-label={question} disabled={!editable} className="border rounded w-full" maxLength={2000} value={answers[question] || ""} onChange={event => { edits.current++;setAnswers(current => ({ ...current, [question]: event.target.value })); setDirty(true); setError(""); setSaveNote("Unsaved changes"); }} /></label>)}
    </fieldset>
    {editable && <p role="status">{saveNote}</p>}
    {editable && !singleProposal && <>{noChanges && <p>No changes selected.</p>}
      {!noChanges && !unresolved && accepted && !flowConflict && <p>{canApprove
        ? "Approve changes to publish them and clear this review from the queue."
        : "Submit these changes for a Project Admin to approve."}</p>}
      <button type="button" className={noChanges ? "workspace-button" : "workspace-button workspace-primary"}
        disabled={saving || autoSaving || dirty || (!noChanges && (unresolved || !accepted || flowConflict)) || (session.mode === "removal" && !reason.trim()) || !!error}
        onClick={() => { if (noChanges && !window.confirm("Discard this review? Approved knowledge will not change.")) return; void perform(() => finishReview(session.revision)); }}>
        {noChanges ? "Discard review" : canApprove ? "Approve changes" : "Submit for approval"}
      </button></>}
    {session.state === "rejected" && <p role="status">Review completed — no changes accepted. Approved knowledge is unchanged.</p>}
    {session.saved_version && <section aria-label="Saved knowledge changes" className="space-y-3">
      <h3>Saved knowledge changes</h3>
      {([['add','Additions'],['replace','Corrections'],['remove','Removals']] as const).map(([action,label])=>{
        const changes=(session.saved_version!.changes || []).filter(change=>change.action===action);
        return changes.length ? <section key={action}><h4>{label}</h4>{changes.map(change=><div key={change.claim_id} className="border rounded p-3">{change.before&&<p>Before: {change.before.statement}</p>}{change.after&&<p>After: {change.after.statement}</p>}{action==='remove'&&<p>Reason: {reason}</p>}</div>)}</section> : null;
      })}
      <p>{session.saved_version.claims.length} rules after approval.</p>
      {session.saved_version.status === "approved" && <p role="status">Knowledge approved and saved.</p>}
      {draftVersion && !canApprove && <p>A Project Admin must approve these saved changes.</p>}
      {draftVersion && canApprove && !singleProposal && <button type="button" className="workspace-button workspace-primary"
        disabled={saving || !!error} onClick={() => void perform(() => approveVersion(draftVersion.version_id))}>Approve changes</button>}
    </section>}
    {error && <p role="alert">{error} Your saved review is retained. Use Refresh status before further actions.</p>}
  </section>;
}

