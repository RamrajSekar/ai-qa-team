const {test,before,after}=require('node:test');const assert=require('node:assert/strict');

test('current table hides history, shows name/topic and permits discarding a stale removal',async t=>{
 const {page,reviews,versions}=await fixture(browser,t);await page.goto(base+'/projects/P1/knowledge');
 await teach(page,'Landing page','Rule one.');await confirmAll(page);await saveApprove(page);
 await page.getByRole('table',{name:'Current approved knowledge'}).waitFor();
 await page.getByText('Approved by Fixture',{exact:true}).waitFor();
 assert.equal(await page.getByText('History and sources',{exact:true}).count(),0);
 await page.getByRole('cell',{name:'Landing page',exact:true}).waitFor();
 page.once('dialog',dialog=>dialog.accept());await page.getByRole('button',{name:'Remove',exact:true}).click();
 await page.getByRole('heading',{name:'Review removal',exact:true}).waitFor();
 reviews[0].base_version_id='f'.repeat(32);await page.reload();
 await page.getByText('Knowledge changed.',{exact:false}).waitFor();
 page.once('dialog',dialog=>dialog.accept());await page.getByRole('button',{name:'Discard request',exact:true}).click();
 await page.getByRole('tab',{name:'Approved',exact:true}).click();
 assert.equal(await page.getByRole('row',{name:'Approved rule',exact:true}).count(),1);
 assert.equal(versions.length,1);assert.equal(reviews[0].state,'rejected');
});

test('Teach extraction uses the shared page-level AI progress indicator',async t=>{
 const {page,context}=await fixture(browser,t);
 let release;
 const held=new Promise(resolve=>{release=resolve;});
 t.after(release);
 await context.route(url=>url.pathname.endsWith('/extract'),async route=>{
  if(route.request().method()==='POST')await held;
  return route.fallback();
 });
 await page.goto(base+'/projects/P1/knowledge');
 await page.getByLabel('Training title',{exact:true}).fill('Pending extraction');
 await page.getByLabel('What should your QA Agent know?',{exact:true}).fill('Rule one.');
 await page.getByRole('button',{name:'Teach agent',exact:true}).click();
 const progress=page.getByRole('progressbar',{name:'AI request progress'});
 await progress.waitFor();
 await page.getByText('Extracting knowledge…',{exact:true}).waitFor();
 release();
 await progress.waitFor({state:'hidden'});
 await page.getByRole('row',{name:'Proposal 1',exact:true}).waitFor();
});

test('autosave keeps focus and edits typed while the previous save is in flight',async t=>{
 const f=await fixture(browser,t);const {page,context,reviews}=f;
 await page.goto(base+'/projects/P1/knowledge');await teach(page,'Typing review','Rule four.');
 await page.getByRole('row',{name:'Proposal 1',exact:true}).getByRole('button',{name:'Approve proposal',exact:true}).click();
 await page.getByRole('status').filter({hasText:/^Review progress saved$/}).waitFor();
 let release;let delayed=true;
 await context.route('**/knowledge/training/*/review',async route=>{
  if(delayed){delayed=false;await new Promise(resolve=>{release=resolve;});}await route.fallback();
 });
 const input=page.getByLabel('When does rule four apply?',{exact:true});
 const request=page.waitForRequest(r=>r.url().endsWith('/review')&&r.method()==='POST');
 await input.fill('First text');await request;
 assert.equal(await input.isEnabled(),true);assert.equal(await input.evaluate(node=>node===document.activeElement),true);
 await input.fill('Newest text typed during save');
 while(!release)await new Promise(resolve=>setTimeout(resolve,10));release();
 await page.getByRole('status').filter({hasText:/^Review progress saved$/}).waitFor();
 assert.equal(await input.inputValue(),'Newest text typed during save');
 assert.equal(await input.evaluate(node=>node===document.activeElement),true);
 assert.equal(reviews[0].clarification_answers['When does rule four apply?'],'Newest text typed during save');
 await page.reload();await page.getByLabel('When does rule four apply?',{exact:true}).waitFor();
 assert.equal(await page.getByLabel('When does rule four apply?',{exact:true}).inputValue(),'Newest text typed during save');
});

test('bulk reject permits discard without answering questions and removes pending review',async t=>{
 const {page,reviews,versions,calls}=await fixture(browser,t);await page.goto(base+'/projects/P1/knowledge');
 await teach(page,'Discard me','Rule four.');
 assert.equal(await page.getByRole('row',{name:'Proposal 1',exact:true}).locator('details').evaluate(node=>node.open),false);
 await page.getByRole('button',{name:'Reject all undecided',exact:true}).click();
 await page.getByRole('status').filter({hasText:/^Review progress saved$/}).waitFor();
 assert.equal(await page.getByLabel('When does rule four apply?',{exact:true}).count(),0);
 page.once('dialog',dialog=>dialog.accept());await page.getByRole('button',{name:'Discard review',exact:true}).click();
 await page.getByRole('tab',{name:'Review (0)',exact:true}).click();
 assert.equal(await page.getByRole('button',{name:'Resume review',exact:true}).count(),0);
 assert.equal(reviews[0].state,'rejected');assert.equal(versions.length,0);assert.equal(calls.filter(c=>c.path.endsWith('/extract')).length,1);
});
const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH||'playwright');
const {fixture,teach,confirmAll,saveApprove,base}=require('./qa-agent-fixture.cjs');let browser;
before(async()=>{browser=await chromium.launch({headless:true,channel:process.env.PLAYWRIGHT_CHANNEL||'msedge'});});after(async()=>browser?.close());
test('Teach shows examples and reviews manually entered flows with comparisons on the proposal',async t=>{
 const {page,calls,reviews}=await fixture(browser,t);
 await page.goto(base+'/projects/P1/knowledge');
 const source=page.getByLabel('Training source',{exact:true});
 const notes=page.getByLabel('What should your QA Agent know?',{exact:true});
 assert.match(await notes.getAttribute('placeholder'),/account owners/);
 await source.selectOption({label:'Transcript'});
 assert.equal(await page.getByLabel('Start seconds',{exact:true}).count(),0);
 assert.equal(await page.getByLabel('End seconds',{exact:true}).count(),0);
 assert.match(await notes.getAttribute('placeholder'),/\[00:12\]/);
 await source.selectOption({label:'Business flow'});
 assert.match(await notes.getAttribute('placeholder'),/^1\. Open/);
 assert.equal(await notes.inputValue(),'');
 await page.getByLabel('Training title').fill('Save a draft');
 const flow='1. Validate fields\n- Click Save';
 await notes.fill(flow);
 assert.equal(await notes.evaluate(element=>element.matches(':placeholder-shown')),false);
 await page.getByRole('button',{name:'Teach agent',exact:true}).click();
 await page.getByRole('table',{name:'Knowledge review proposals'}).getByText('workflow',{exact:true}).waitFor();
 assert.equal(calls.filter(call=>call.path.endsWith('/extract')).length,0);
 assert.equal(calls.find(call=>call.path.endsWith('/training')&&call.method==='POST').body.business_flow_text,flow);

 const row=page.getByRole('row',{name:'Proposal 1',exact:true});
 assert.equal(await row.getByText('Source excerpt',{exact:true}).count(),0);
 assert.equal(await row.getByText('Possible duplicate',{exact:true}).count(),0);
 assert.equal(await row.getByRole('button',{name:'Approve proposal',exact:true}).isEnabled(),true);

 reviews[0].business_flow_review.similar=[{title:'Save a record',evidence:'1. Validate optional fields\n2. Click Save',conflict:false}];
 await page.goto(base+'/projects/P1/knowledge?review='+reviews[0].review_id);
 await row.getByText('Possible duplicate',{exact:true}).click();
 await row.getByText('Approved flow',{exact:true}).waitFor();
 assert.equal(await row.getByText(/Validate optional fields/).isVisible(),true);
 assert.equal(await row.getByRole('button',{name:'Approve proposal',exact:true}).isEnabled(),true);

 reviews[0].business_flow_review.similar=[{title:'Save before validating',evidence:'1. Click Save\n2. Validate fields',conflict:true}];
 await page.reload();
 await row.getByText('Conflict',{exact:true}).click();
 await row.getByText('Proposed flow',{exact:true}).waitFor();
 assert.match(await row.getByRole('alert').innerText(),/conflicts with approved steps/);
 assert.equal(await row.getByRole('button',{name:'Approve proposal',exact:true}).isDisabled(),true);
 assert.equal(await row.getByRole('button',{name:'Reject',exact:true}).isEnabled(),true);
});

test('Teach sends a pasted transcript verbatim without asking for timestamps',async t=>{
 const {page,calls}=await fixture(browser,t);
 await page.goto(base+'/projects/P1/knowledge');
 await page.getByLabel('Training source',{exact:true}).selectOption({label:'Transcript'});
 await page.getByLabel('Training title').fill('Recorded walkthrough');
 const notes=page.getByLabel('What should your QA Agent know?',{exact:true});
 assert.equal(await notes.inputValue(),'');
 const pasted='[00:12] Open the draft.\nClick Save after editing.';
 await notes.fill(pasted);
 assert.equal(await notes.evaluate(element=>element.matches(':placeholder-shown')),false);
 await page.getByRole('button',{name:'Teach agent',exact:true}).click();
 await page.getByRole('row',{name:'Proposal 1',exact:true}).getByText('Source excerpt',{exact:true}).waitFor();
 const submitted=calls.find(call=>call.path.endsWith('/training')&&call.method==='POST').body.source;
 assert.deepEqual(submitted,{title:'Recorded walkthrough',kind:'recording_transcript',text:pasted,segments:[]});
});
test('proposal approval stays local to review and failed publication preserves the saved draft',async t=>{
 const {page,context,calls,versions}=await fixture(browser,t);
 await page.goto(base+'/projects/P1/knowledge');await teach(page,'One rule','Rule one.');
 const review=page.getByRole('region',{name:'Training review'});
 const row=review.getByRole('table',{name:'Knowledge review proposals'}).getByRole('row',{name:'Proposal 1'});
 assert.equal(await row.getByRole('button',{name:'Approve proposal'}).innerText(),'');
 await confirmAll(page);await row.getByText('Approved',{exact:true}).waitFor();
 assert.equal(calls.filter(call=>call.path.endsWith('/approve')).length,0);
 await context.route('**/knowledge/versions/*/approve',route=>route.request().method()==='OPTIONS'?route.fallback():route.fulfill({status:503,
  headers:{'access-control-allow-origin':base,'access-control-allow-credentials':'true'},json:{detail:'Synthetic approval unavailable.'}}));
 await review.getByRole('button',{name:'Approve changes',exact:true}).click();
 await review.getByRole('alert').filter({hasText:'Synthetic approval unavailable.'}).waitFor();
 await review.getByRole('region',{name:'Saved knowledge changes'}).waitFor();
 assert.equal(await review.getByRole('button',{name:'Approve changes',exact:true}).isDisabled(),true);
 assert.equal(versions[0].status,'draft');
 await context.unroute('**/knowledge/versions/*/approve');
 await page.getByRole('button',{name:'Refresh status',exact:true}).click();
 await saveApprove(page);
 assert.equal(versions[0].status,'approved');
 assert.equal(calls.filter(call=>call.path.endsWith('/save')).length,1);
});
test('admin creates project, teaches three rules, adds fourth, resumes clarification and corrects one',async t=>{
 const {page,calls,versions,reviews}=await fixture(browser,t,{empty:true});
 await page.goto(base+'/dashboard');await page.getByRole('button',{name:'+ Create Project',exact:true}).click();
 await page.getByLabel('Project Name',{exact:true}).fill('Synthetic project');await page.getByRole('button',{name:'Create Project',exact:true}).click();
 await page.getByText('Synthetic project',{exact:true}).first().waitFor();
 await page.goto(base+'/projects/P1/knowledge');await page.getByRole('link',{name:'QA Agent',exact:true}).waitFor();
 await teach(page,'Three rules','Rule one.\nRule two.\nRule three.');await confirmAll(page);await saveApprove(page);
 assert.equal(await page.getByRole('row',{name:'Approved rule',exact:true}).count(),3);
 await page.reload();await page.getByRole('row',{name:'Approved rule',exact:true}).first().waitFor();assert.equal(await page.getByRole('row',{name:'Approved rule',exact:true}).count(),3);
 await teach(page,'Fourth rule','Rule four.');await confirmAll(page);
 assert.equal(await page.getByRole('button',{name:'Approve changes',exact:true}).isDisabled(),true);
 const extracts=()=>calls.filter(c=>c.path.endsWith('/extract')).length;assert.equal(extracts(),2);
 await page.goto(base+'/projects');await page.goBack();await page.getByLabel('When does rule four apply?',{exact:true}).waitFor();assert.equal(await page.getByLabel('When does rule four apply?',{exact:true}).inputValue(),'');assert.equal(extracts(),2);
 const answerSaved=page.waitForResponse(response=>response.url().endsWith('/review')&&response.request().method()==='POST');await page.getByLabel('When does rule four apply?',{exact:true}).fill('After saving.');await answerSaved;
 await page.getByRole('status').filter({hasText:/^Review progress saved$/}).waitFor();
 await page.goto(base+'/projects');await page.goBack();
 await page.getByLabel('When does rule four apply?',{exact:true}).waitFor();assert.equal(await page.getByLabel('When does rule four apply?',{exact:true}).inputValue(),'After saving.');assert.equal(extracts(),2);
 await saveApprove(page);assert.equal(await page.getByRole('row',{name:'Approved rule',exact:true}).count(),4);
 const before=structuredClone(versions[0].claims);await page.getByRole('row',{name:'Approved rule',exact:true}).first().getByRole('button',{name:'Edit',exact:true}).click();
 const card=page.getByRole('row',{name:'Proposal 1',exact:true});await card.getByRole('button',{name:'Edit',exact:true}).click();const correctionSaved=page.waitForResponse(response=>response.url().endsWith('/review')&&response.request().method()==='POST');await page.getByLabel('Rule statement',{exact:true}).fill('Rule one, clarified.');await correctionSaved;
 await page.getByRole('status').filter({hasText:/^Review progress saved$/}).waitFor();await card.getByRole('button',{name:'Approve proposal',exact:true}).click();await page.getByRole('status').filter({hasText:/^Review progress saved$/}).waitFor();await saveApprove(page);
 assert.equal(versions[0].claims[0].statement,'Rule one, clarified.');assert.deepEqual(versions[0].claims.slice(1),before.slice(1));assert.equal(extracts(),2);
 await page.getByRole('row',{name:'Approved rule',exact:true}).first().getByRole('button',{name:'Review',exact:true}).click();await page.getByRole('dialog',{name:'Source evidence',exact:true}).waitFor();await page.getByRole('button',{name:'Close evidence',exact:true}).click();
 if(process.env.QA_AGENT_SCREENSHOT){await page.evaluate(()=>window.scrollTo(0,0));await page.screenshot({path:process.env.QA_AGENT_SCREENSHOT,fullPage:true});}
 await page.setViewportSize({width:390,height:844});assert.ok(await page.locator('main').evaluate(node=>node.scrollWidth<=node.clientWidth+1));
});
test('member can save review, cannot approve, and admin can resume it',async t=>{
 const f=await fixture(browser,t,{role:'TESTER'});const {page}=f;await page.goto(base+'/projects/P1/knowledge');
 await teach(page,'Member training','Rule one.');await confirmAll(page);await page.getByRole('button',{name:'Submit for approval',exact:true}).click();
 await page.getByText('A Project Admin must approve these saved changes.',{exact:false}).waitFor();assert.equal(await page.getByRole('button',{name:'Approve changes',exact:true}).count(),0);
 await page.reload();await page.getByText('A Project Admin must approve these saved changes.',{exact:false}).waitFor();assert.equal(f.calls.filter(c=>c.path.endsWith('/extract')).length,1);
 f.setRole('ADMIN');await page.reload();await page.getByRole('button',{name:'Approve changes',exact:true}).click();await page.getByRole('tab',{name:'Approved',exact:true}).click();
});
test('rejecting proposals preserves knowledge and removal requires explicit confirmation',async t=>{
 const {page}=await fixture(browser,t);await page.goto(base+'/projects/P1/knowledge');await teach(page,'Original','Rule one.');await confirmAll(page);await saveApprove(page);
 await teach(page,'Rejected addition','Unwanted rule.');await page.getByRole('row',{name:'Proposal 1',exact:true}).getByRole('button',{name:'Reject',exact:true}).click();await page.getByRole('status').filter({hasText:/^Review progress saved$/}).waitFor();
 page.once('dialog',dialog=>dialog.accept());await page.getByRole('button',{name:'Discard review',exact:true}).click();await page.getByRole('tab',{name:'Approved',exact:true}).click();assert.equal(await page.getByRole('row',{name:'Approved rule',exact:true}).count(),1);
 page.once('dialog',dialog=>dialog.dismiss());await page.getByRole('button',{name:'Remove',exact:true}).click();assert.equal(await page.getByRole('row',{name:'Approved rule',exact:true}).count(),1);
 page.once('dialog',dialog=>dialog.accept());await page.getByRole('button',{name:'Remove',exact:true}).click();const reasonSaved=page.waitForResponse(r=>r.url().endsWith('/review')&&r.request().method()==='POST');await page.getByLabel('Reason for removal').fill('Feature retired');await reasonSaved;await page.getByRole('status').filter({hasText:/^Review progress saved$/}).waitFor();await saveApprove(page);
 assert.equal(await page.getByRole('row',{name:'Approved rule',exact:true}).count(),0);
});


test('uncertain extraction is not repeated on reload and retry requires confirmation',async t=>{
 const f=await fixture(browser,t);const {page,context,reviews}=f;let attempts=0;
 await context.route('**/knowledge/training/*/extract',async route=>{
  attempts++;if(attempts===1){reviews[0].extraction_state='uncertain';reviews[0].attempt=1;return route.fulfill({status:500,headers:{'access-control-allow-origin':base,'access-control-allow-credentials':'true'},json:{detail:'Extraction outcome uncertain.'}});}return route.fallback();
 });
 await page.goto(base+'/projects/P1/knowledge');await page.getByLabel('Training title',{exact:true}).fill('Interrupted');await page.getByLabel('What should your QA Agent know?',{exact:true}).fill('Rule one.');await page.getByRole('button',{name:'Teach agent',exact:true}).click();
 await page.getByRole('alert').filter({hasText:'Extraction outcome uncertain.'}).waitFor();
 await page.reload();const retry=page.getByRole('button',{name:'Retry extraction explicitly',exact:true});await retry.waitFor();assert.equal(attempts,1);
 page.once('dialog',dialog=>dialog.dismiss());await retry.click();assert.equal(attempts,1);
 page.once('dialog',dialog=>dialog.accept());await retry.click();await page.getByRole('row',{name:'Proposal 1',exact:true}).waitFor();assert.equal(attempts,2);
});


test('Clarify persists a reviewer question and answer across refresh before approval',async t=>{
 const {page,versions,calls}=await fixture(browser,t);await page.goto(base+'/projects/P1/knowledge');await teach(page,'Clarify rule','Rule one.');
 await page.getByRole('row',{name:'Proposal 1',exact:true}).getByRole('button',{name:'Clarify',exact:true}).click();
 await page.getByRole('status').filter({hasText:/^Review progress saved$/}).waitFor();
 const questionSaved=page.waitForResponse(response=>response.url().endsWith('/review')&&response.request().method()==='POST');await page.getByLabel('Clarification question',{exact:true}).fill('Who saves?');await questionSaved;await page.getByRole('status').filter({hasText:/^Review progress saved$/}).waitFor();
 await page.reload();await page.getByLabel('Clarification question',{exact:true}).waitFor();assert.equal(await page.getByLabel('Clarification question',{exact:true}).inputValue(),'Who saves?');
 const answerSaved=page.waitForResponse(response=>response.url().endsWith('/review')&&response.request().method()==='POST');await page.getByLabel('Clarification answer',{exact:true}).fill('The reviewer.');await answerSaved;await page.getByRole('status').filter({hasText:/^Review progress saved$/}).waitFor();
 await confirmAll(page);await saveApprove(page);assert.equal(versions[0].clarification_answers['Who saves?'],'The reviewer.');assert.equal(calls.filter(c=>c.path.endsWith('/extract')).length,1);
});

