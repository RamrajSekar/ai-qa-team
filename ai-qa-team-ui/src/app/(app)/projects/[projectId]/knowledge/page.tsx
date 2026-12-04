"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { useFeatures } from "@/components/providers/FeatureFlagsProvider";
import { useProjects } from "@/hooks/useProjects";
import { IconAction } from "@/components/ui/icon-action";
import { WorkspaceDialog } from "@/components/ui/workspace-dialog";
import { DesignStats } from "@/components/projects/DesignWorkspace";
import AskKnowledge from "@/components/knowledge/AskKnowledge";
import TrainingReview from "@/components/knowledge/TrainingReview";
import BusinessFlowFields, { emptyBusinessFlow } from "@/components/knowledge/BusinessFlowFields";
import { knowledgeRequest, type Source, type KnowledgeVersion, type TrainingSession } from "@/components/knowledge/knowledgeApi";

interface Overview { sources: Source[]; versions: KnowledgeVersion[]; active_version_id: string | null }
export default function KnowledgePage() {
  const { projectId } = useParams<{projectId:string}>();
  return <QAAgentWorkspace key={projectId} projectId={projectId} />;
}

function QAAgentWorkspace({projectId}:{projectId:string}) {
  const { projects } = useProjects();
  const { enabled } = useFeatures();
  const storiesEnabled = enabled("story_management");
  const [stories,setStories] = useState<{story_id:string;title:string}[]>([]);
  const [storyId,setStoryId] = useState("");
  const canApprove = projects.find(item => item.project_id === projectId)?.current_user_role === "ADMIN";
  const base = `/projects/${encodeURIComponent(projectId)}/knowledge`;
  const [data, setData] = useState<Overview>({sources:[],versions:[],active_version_id:null});
  const [ready,setReady] = useState(false);
  const [sessions,setSessions] = useState<TrainingSession[]>([]);
  const [selected,setSelected] = useState<TrainingSession | null>(null);
  const [tab,setTab] = useState<"ask"|"teach"|"review"|"approved">("teach");
  const [epoch,setEpoch] = useState(0);
  const [title,setTitle] = useState(""); const [text,setText] = useState("");
  const [kind,setKind] = useState<Source["kind"] | "business_flow">("document");
  const [flow,setFlow] = useState(emptyBusinessFlow);
  const [start,setStart] = useState(0); const [end,setEnd] = useState(60);
  const [reviewPending,setReviewPending] = useState(false);
  const [busy,setBusy] = useState(false); const [error,setError] = useState("");
  const [evidence,setEvidence] = useState<Source | null>(null);
  const requestKey = useRef<string | null>(null);
  const load = useCallback(async () => {
    const [overview, reviews] = await Promise.all([knowledgeRequest<Overview>(base+"?current_only=true"),knowledgeRequest<TrainingSession[]>(base+"/training")]);
    if (overview.active_version_id && !overview.versions.some(item=>item.version_id===overview.active_version_id)) {
      overview.versions.unshift(await knowledgeRequest<KnowledgeVersion>(base+"/versions/"+overview.active_version_id));
    }
    setData(overview);setSessions(reviews);setReady(true);return reviews;
  },[base]);
  useEffect(()=>{
    if(!storiesEnabled)return;
    let active=true;void knowledgeRequest<{story_id:string;title:string}[]>(`/stories?project_id=${encodeURIComponent(projectId)}&skip=0&limit=100`).then(rows=>{if(active&&Array.isArray(rows))setStories(rows);}).catch(()=>{});
    return()=>{active=false;};
  },[projectId,storiesEnabled]);
  const onSession = useCallback((review:TrainingSession) => {
    setSelected(review);setSessions(items=>[review,...items.filter(item=>item.review_id!==review.review_id)]);
    if(review.state === "rejected")setTab("teach");
    if(review.saved_version?.status === "approved")setTab("approved");
  },[]);
  function choose(review:TrainingSession) {
    setTab("review");setReviewPending(false);onSession(review);setEpoch(value=>value+1);
    const url=new URL(window.location.href);url.searchParams.set("review",review.review_id);window.history.replaceState(window.history.state,"",url);
  }
  useEffect(()=>{
    let active=true;
    void load().then(async()=>{
      const identity=new URL(window.location.href).searchParams.get("review");
      const review=identity ? await knowledgeRequest<TrainingSession>(base+"/training/"+encodeURIComponent(identity)) : undefined;
      if(active && review && review.state!=="rejected"){setSelected(review);setTab(review.saved_version?.status === "approved" ? "approved" : "review");}
      if(active && window.location.hash)setTab("approved");
      if(active && !identity && new URL(window.location.href).searchParams.get("source")==="business_flow")setKind("business_flow");
    }).catch(()=>{if(active)setError("Could not load QA Agent reviews. Reload to try again.");});
    return()=>{active=false;};
  },[base,load]);
  async function act(work:()=>Promise<void>) {
    setBusy(true);setError("");try{await work();}catch(failure){setError(failure instanceof Error?failure.message:"Request failed. Refresh status before retrying.");}finally{setBusy(false);}
  }
  const pendingSelection=selected && selected.state!=="rejected" && selected.saved_version?.status!=="approved";
  const pendingReviews = sessions.filter(review => review.state !== "rejected" && review.saved_version?.status !== "approved");
  const current=data.versions.find(version=>version.version_id===data.active_version_id);
  async function inspect(id:string) {
    await act(async()=>setEvidence(data.sources.find(item=>item.source_id===id && item.details_loaded!==false) || await knowledgeRequest<Source>(base+"/sources/"+id)));
  }
  async function editFlow(sourceId: string) {
    await act(async()=>{
      const source = await knowledgeRequest<Source>(base+"/sources/"+encodeURIComponent(sourceId));
      const approvedFlow = source.origin?.business_flow;
      if(!approvedFlow)throw new Error("The approved flow source is unavailable.");
      setTitle(approvedFlow.title);setFlow(approvedFlow);setKind("business_flow");setTab("teach");requestKey.current=null;
    });
  }
  async function revise(claimId:string,mode:"correction"|"removal") {
    if(mode==="correction" && claimId.startsWith("FLOW_")){
      const claim = current?.claims.find(item=>item.claim_id===claimId);
      if(claim)await editFlow(claim.source_id);
      else setError("The approved flow source is unavailable. Reload knowledge and try again.");
      return;
    }
    if(mode==="removal"&&!window.confirm("Remove this approved rule? A removal draft will be created. The rule stays approved until a project administrator reviews and approves that removal."))return;
    await act(async()=>{
      const review=await knowledgeRequest<TrainingSession>(base+"/training",{request_id:crypto.randomUUID().replaceAll("-",""),title:mode==="correction"?"Correct an approved rule":"Remove an approved rule",mode,claim_id:claimId});
      choose(review);await load();
    });
  }

  return <div className="design-page">
    <header><p className="workspace-eyebrow">QA Agent</p><h1>Your QA Agent</h1><p className="workspace-description">Teach and approve project knowledge. The underlying AI model is not trained.</p></header>
    <div className="workspace-actions" role="tablist" aria-label="QA Agent workflow">{((enabled("knowledge_ask") ? ["teach","ask","review","approved"] : ["teach","review","approved"]) as ("ask"|"teach"|"review"|"approved")[]).map(value=><button key={value} id={`tab-${value}`} role="tab" aria-selected={tab===value} aria-controls={`panel-${value}`} className={`workspace-button ${tab===value ? "workspace-primary" : ""}`} disabled={reviewPending || busy || (!ready && value!=="teach")} onClick={()=>setTab(value)}>{value === "ask" ? "Ask" : value === "teach" ? "Teach" : value === "review" ? `Review (${sessions.filter(item=>item.state!=="rejected"&&item.saved_version?.status!=="approved").length})` : "Approved"}</button>)}</div>
    <DesignStats items={[{label:"Approved rules",value:ready?(current?.claims.length||0):"Loading…"},{label:"Pending reviews",value:ready?sessions.filter(item=>item.state!=="rejected"&&item.saved_version?.status!=="approved").length:"Loading…"}]} />
    {enabled("knowledge_ask")&&<div id="panel-ask" role="tabpanel" aria-labelledby="tab-ask" hidden={tab!=="ask"}>{tab==="ask"&&<AskKnowledge key={base} base={base} onInspect={id=>void inspect(id)} onCorrect={id=>void revise(id,"correction")} />}</div>}
    {!ready&&<p role={error?"alert":"status"}>{error||"Loading saved knowledge and reviews…"}{error&&<button className="workspace-button" onClick={()=>void act(async()=>{await load();})}>Reload knowledge</button>}</p>}
    <div id="panel-teach" role="tabpanel" aria-labelledby="tab-teach" hidden={tab!=="teach"}><section id="teach-agent" className="workspace-card p-5 space-y-4"><h2>Teach Agent</h2><p>Existing knowledge is retained. Exclude credentials and personal data. Uploads remain disabled.</p>
      <fieldset disabled={busy||reviewPending} className="space-y-3 border-0 p-0 m-0">
        <label className="block">Training title<input className="border rounded w-full" value={title} maxLength={200} onChange={event=>{setTitle(event.target.value);requestKey.current=null;}} /></label>
        <label className="block">Training source<select aria-label="Training source" value={kind} onChange={event=>{setKind(event.target.value as typeof kind);requestKey.current=null;}}><option value="document">Product notes</option><option value="recording_transcript">Transcript</option><option value="business_flow">Business flow</option></select></label>
        {kind==="recording_transcript"&&<div className="workspace-actions"><label>Start seconds<input type="number" min={0} max={1800} value={start} onChange={event=>{setStart(Number(event.target.value));requestKey.current=null;}} /></label><label>End seconds<input type="number" min={start} max={1800} value={end} onChange={event=>{setEnd(Number(event.target.value));requestKey.current=null;}} /></label></div>}
        {kind==="business_flow" ? <BusinessFlowFields flow={flow} onChange={value=>{setFlow(value);requestKey.current=null;}} />
          : <label className="block">What should your QA Agent know?<textarea className="border rounded w-full" rows={6} maxLength={kind==="document"?60000:12000} value={text} onChange={event=>{setText(event.target.value);requestKey.current=null;}} /></label>}
        <button className="workspace-button workspace-primary" disabled={!ready||!title.trim()||
          (kind==="business_flow" ? !flow.role.trim()||!flow.conditions.trim()||flow.steps.some(step=>!step.action.trim()||!step.expected.trim()) : !text.trim())} onClick={()=>void act(async()=>{
          requestKey.current ||=crypto.randomUUID().replaceAll("-","");
          if(kind==="business_flow"){
            choose(await knowledgeRequest<TrainingSession>(base+"/training",{request_id:requestKey.current,title,mode:"training",business_flow:{...flow,title}}));
            setFlow(emptyBusinessFlow);setTitle("");requestKey.current=null;await load();return;
          }
          const review=await knowledgeRequest<TrainingSession>(base+"/training",{request_id:requestKey.current,title,mode:"training",source:{title,kind,text:kind==="document"?text:"",segments:kind==="document"?[]:[{start_seconds:start,end_seconds:end,text}]}});
          choose(review);
          // Only this intentional submission starts extraction. Mount/refresh never does.
          try{choose(await knowledgeRequest<TrainingSession>(base+"/training/"+review.review_id+"/extract",{},"Extracting knowledge…"));setText("");setTitle("");requestKey.current=null;}
          finally{await load();}
        })}>{busy?"Working…":"Teach agent"}</button>
      </fieldset><p>{kind==="business_flow" ? "The flow goes straight to review. No AI request is used." : "Uses your AI allowance. Reviews and extraction results are saved for later."}</p>
    </section>
    {storiesEnabled&&<details className="workspace-card p-5"><summary>Suggest knowledge from a story</summary><p>Story suggestions need review and cannot validate their source story.</p><label>Source story<select value={storyId} onChange={event=>setStoryId(event.target.value)}><option value="">Select a story</option>{stories.map(story=><option key={story.story_id} value={story.story_id}>{story.title}</option>)}</select></label><button className="workspace-button" disabled={!ready||busy||reviewPending||!storyId} onClick={()=>void act(async()=>{
      const review=await knowledgeRequest<TrainingSession>(base+"/training",{request_id:crypto.randomUUID().replaceAll("-",""),title:"Knowledge from story",mode:"training",story_id:storyId});choose(review);
      try{choose(await knowledgeRequest(base+"/training/"+review.review_id+"/extract",{},"Extracting knowledge…"));}finally{await load();}
    })}>Suggest knowledge from story</button></details>}
    </div><div id="panel-review" role="tabpanel" aria-labelledby="tab-review" hidden={tab!=="review"}><section className="workspace-card p-5 space-y-3" aria-label="Saved training reviews">
      {pendingReviews.length ? <>
        <h2>Pending reviews</h2>
        <div className="design-table workspace-table-scroll" role="region" aria-label="Pending review list" tabIndex={0}>
          <table aria-label="Pending reviews"><thead><tr><th scope="col">Review</th><th scope="col">Status</th><th scope="col">Actions</th></tr></thead>
            <tbody>{pendingReviews.map(review => <tr key={review.review_id}>
              <th scope="row" className="[overflow-wrap:anywhere]">{review.title}</th>
              <td>{review.state === "saved" ? "Awaiting approval" : review.extraction_state === "completed" ? "Review in progress"
                : review.extraction_state === "uncertain" ? "Extraction needs attention" : review.extraction_state === "running" ? "Extracting knowledge" : "Training saved"}</td>
              <td><IconAction action="review" label="Resume review" disabled={busy || reviewPending}
                onClick={() => void act(async () => choose(await knowledgeRequest(base + "/training/" + review.review_id)))} /></td>
            </tr>)}</tbody>
          </table>
        </div>
      </> : <p>No pending training reviews.</p>}
    </section>
    <section id="review-training" className="workspace-card p-5 space-y-3">
      {selected&&pendingSelection&&<><IconAction action="refresh" label="Refresh status" disabled={busy} onClick={()=>{if(reviewPending&&!window.confirm("Reload saved review? Changes not yet saved may be lost."))return;void act(async()=>{choose(await knowledgeRequest(base+"/training/"+selected.review_id));await load();});}} /><TrainingReview key={`${selected.review_id}:${epoch}`} initial={selected} base={base} canApprove={canApprove} onSession={onSession} onRefresh={async()=>{await load();}} onInspect={id=>void inspect(id)} onPendingChange={setReviewPending} currentVersionId={data.active_version_id} sources={data.sources} /></>}
      {!pendingSelection && pendingReviews.length > 0 && <p>Select a review to continue.</p>}
    </section>
    </div><div id="panel-approved" role="tabpanel" aria-labelledby="tab-approved" hidden={tab!=="approved"}><section id="approved-knowledge" className="workspace-card p-5 space-y-4" aria-label="Approved knowledge"><h2>Approved knowledge</h2>
      {!current?.claims.length&&<p>No approved knowledge yet.</p>}
      {!!current?.claims.length&&<p>Approved by {current.approved_by_name || "Reviewer name unavailable"}</p>}
      {!!current?.claims.length && <div className="workspace-table-scroll design-table" role="region" aria-label="Approved knowledge list" tabIndex={0}><table aria-label="Current approved knowledge"><thead><tr><th className="p-3">Knowledge</th><th className="p-3">Source / topic</th><th className="p-3">Category</th><th className="p-3">Information type</th><th className="p-3">Actions</th></tr></thead><tbody>{current.claims.map(claim=><tr key={claim.claim_id} id={`claim-${current.version_id}-${claim.claim_id}`} aria-label="Approved rule"><td className="p-3 min-w-48 whitespace-normal break-words">{claim.statement}</td><td className="p-3">{data.sources.find(source=>source.source_id===claim.source_id)?.title || "Product knowledge"}</td><td className="p-3">{claim.category.replaceAll("_"," ")}</td><td className="p-3">{claim.epistemic_status}</td><td className="p-3"><div className="flex w-max flex-nowrap items-center gap-2"><IconAction action="review" label="Review" onClick={()=>void inspect(claim.source_id)} /><IconAction action="edit" label="Edit" disabled={busy||reviewPending} onClick={()=>void revise(claim.claim_id,"correction")} /><IconAction action="remove" label="Remove" disabled={busy||reviewPending} onClick={()=>void revise(claim.claim_id,"removal")} /></div></td></tr>)}</tbody></table></div>}
    </section>
    </div>{error&&<p role="alert">{error}{kind!=="business_flow" && " Completed extraction is retained. Refresh or resume the saved review; do not repeat an uncertain AI request blindly."}</p>}
    <WorkspaceDialog open={!!evidence} onClose={()=>setEvidence(null)} title="Source evidence"><h2>{evidence?.title}</h2><p className="whitespace-pre-wrap">{evidence?.kind==="document"?evidence.text:evidence?.segments.map(segment=>`[${segment.start_seconds}–${segment.end_seconds}s] ${segment.text}`).join("\n")}</p><button className="workspace-button" onClick={()=>setEvidence(null)}>Close evidence</button></WorkspaceDialog>
  </div>;
}
