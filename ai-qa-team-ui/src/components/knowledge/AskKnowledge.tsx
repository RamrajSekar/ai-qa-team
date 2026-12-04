"use client";
import {useRef,useState} from "react";
import { IconAction } from "@/components/ui/icon-action";
import {knowledgeRequest} from "./knowledgeApi";

interface Answer {
  status:"supported"|"not_covered"|"conflicting";answer:string;knowledge_version_id:string|null;
  citations:{claim_id:string;quote:string;source_id:string;source_quote:string;information_type:string;segment_index:number|null}[];
}

export default function AskKnowledge({base,onInspect,onCorrect}:{base:string;onInspect:(id:string)=>void;onCorrect:(id:string)=>void}) {
  const [question,setQuestion]=useState("");const [answer,setAnswer]=useState<Answer|null>(null);
  const [busy,setBusy]=useState(false);const [error,setError]=useState("");
  const request=useRef<string|null>(null);
  async function submit(retry=false){
    if(retry&&!window.confirm("Submit a new AI request? The previous attempt may have used your allowance."))return;
    if(retry)request.current=null;
    request.current ||=crypto.randomUUID().replaceAll("-","");
    setBusy(true);setError("");setAnswer(null);
    try{setAnswer(await knowledgeRequest<Answer>(base+"/ask",{question,request_id:request.current},"Looking up approved knowledge…"));request.current=null;}
    catch(failure){setError(failure instanceof Error?failure.message:"Could not answer. The request may have used your allowance.");}
    finally{setBusy(false);}
  }
  return <section className="workspace-card p-5 space-y-4" aria-label="Ask your QA Agent">
    <h2>Ask your QA Agent</h2><p>Ask about approved knowledge. Uses your AI allowance. Exclude credentials and personal data.</p>
    <label className="block">Your question<textarea className="border rounded w-full" rows={3} maxLength={2000} disabled={busy} value={question} onChange={event=>{setQuestion(event.target.value);request.current=null;setError("");}} /></label>
    <button className="workspace-button workspace-primary" disabled={busy||question.trim().length<3||!!error} onClick={()=>void submit()}>{busy?"Checking approved knowledge…":"Ask"}</button>
    {error&&<div role="alert"><p>{error}</p><p>Not retried automatically. Questions and answers are unsaved; resubmitting may use another request.</p><button className="workspace-button" disabled={busy} onClick={()=>void submit(true)}>Submit new request explicitly</button></div>}
    {answer && <section aria-label="Knowledge answer" className="space-y-3 border-t pt-4">
      <h3 className="font-semibold">{answer.status === "supported" ? "Answer from approved knowledge" : answer.status === "conflicting" ? "Conflicting knowledge" : "Not covered"}</h3>
      <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{answer.answer}</p>
      {answer.citations.length > 0 && <details className="mt-3 space-y-3">
        <summary>Sources ({answer.citations.length})</summary>
        <div className="design-table workspace-table-scroll" role="region" aria-label="Answer sources" tabIndex={0}>
          <table aria-label="Answer citations">
            <thead><tr><th scope="col">Evidence</th><th scope="col">Information type</th><th scope="col">Actions</th></tr></thead>
            <tbody>{answer.citations.map((item, index) => <tr key={`${item.claim_id}-${index}`}>
              <td className="min-w-52 space-y-2 [overflow-wrap:anywhere]">
                <p>{item.quote}</p>
                {(item.source_quote !== item.quote || item.segment_index !== null) && <details>
                  <summary>Source excerpt</summary>
                  {item.source_quote !== item.quote && <blockquote>{item.source_quote}</blockquote>}
                  {item.segment_index !== null && <p>Transcript segment {item.segment_index + 1}</p>}
                </details>}
              </td>
              <td className="capitalize">{item.information_type}</td>
              <td><div className="flex w-max items-center gap-2">
                <IconAction action="view" label="Review source" onClick={() => onInspect(item.source_id)} />
                <IconAction action="edit" label="Propose correction" onClick={() => onCorrect(item.claim_id)} />
              </div></td>
            </tr>)}</tbody>
          </table>
        </div>
      </details>}
    </section>}
  </section>;
}
