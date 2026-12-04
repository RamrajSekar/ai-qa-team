// Actual browser UX with intercepted auth/API; not a live Mongo/model check.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH||'playwright');
const {fixture,base}=require('./qa-agent-fixture.cjs');

test('story-only review without acceptance criteria is labelled and survives refresh',async t=>{
 const browser=await chromium.launch({headless:true,channel:process.env.PLAYWRIGHT_CHANNEL||'msedge'});t.after(()=>browser.close());
 const f=await fixture(browser,t,{withoutCriteria:true});
 let release;
 const held=new Promise(resolve=>{release=resolve;});
 t.after(release);
 await f.context.route(url=>url.pathname.endsWith('/analyze'),async route=>{
  if(route.request().method()==='POST')await held;
  return route.fallback();
 });
 await f.page.goto(base+'/projects/P1/stories/ST1');
 await f.page.getByRole('heading',{name:'Review story clarity'}).waitFor();
 assert.equal(f.calls.filter(c=>c.path.endsWith('/analyze')).length,0);
 await f.page.getByRole('button',{name:'Analyze with AI'}).click();
 const progress=f.page.getByRole('progressbar',{name:'AI request progress'});
 await progress.waitFor();
 await f.page.getByText('Analyzing story…',{exact:true}).waitFor();
 release();
 await progress.waitFor({state:'hidden'});
 await f.page.getByText('Knowledge comparison: Not compared.',{exact:true}).waitFor();
 assert.equal(await f.page.getByRole('link',{name:'Inspect approved knowledge version'}).count(),0);
 const findings = f.page.getByRole('table', {name: 'Findings'});
 const decision = findings.getByLabel('Decision', {exact: true});
 const clarification = findings.getByLabel('Clarification', {exact: true});
 const approve = f.page.getByRole('button', {name: 'Approve analysis review (project admin)'});
 await decision.waitFor();
 assert.equal(await clarification.count(), 0);
 await decision.selectOption({label: 'Dismissed'});
 assert.equal(await clarification.count(), 0);
 assert.equal(await approve.isEnabled(), true);
 await decision.selectOption('clarified');
 assert.equal(await clarification.getAttribute('required'), '');
 assert.equal(await approve.isDisabled(), true);
 await clarification.fill('Confirm after the user saves.');
 await f.page.getByRole('button',{name:'Approve analysis review (project admin)'}).click();
 await f.page.getByRole('status').filter({hasText:/^Approved$/}).waitFor();
 await f.page.reload();
 await f.page.getByRole('status').filter({hasText:/^Approved$/}).waitFor();
 assert.equal(f.calls.filter(c=>c.path.endsWith('/analyze')).length,1);
 await f.page.getByText('Reviewed: Confirm after the user saves.',{exact:true}).waitFor();
});


test('comparison without applicable rules hides exclusion details and refresh never repeats analysis',async t=>{
 const browser=await chromium.launch({headless:true,channel:'msedge'});t.after(()=>browser.close());
 const {page,context}=await fixture(browser,t);let latest=null;const modes=[];
 const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'content-type','access-control-allow-methods':'GET,POST,OPTIONS'};
 await context.route(url=>url.pathname.endsWith('/stories/ST1/analysis'),route=>route.fulfill({headers,json:latest}));
 await context.route(url=>url.pathname.endsWith('/stories/ST1/analyze'),route=>{
  if(route.request().method()==='OPTIONS')return route.fulfill({status:204,headers});
  const mode=new URL(route.request().url()).searchParams.get('analysis_mode');modes.push(mode);
  latest={analysis_id:'a'.repeat(32),status:'needs_review',stale:false,summary:'Review independent rules',analysis_mode:mode,comparison_state:'not_compared',knowledge_version_id:mode==='knowledge_aware'?'b'.repeat(32):null,findings:[],excluded_knowledge_claims:mode==='knowledge_aware'?[{claim_id:'K2',statement:'Show Signup.',source_id:'c'.repeat(32),reason:'Supported only by this story; not independent evidence.'}]:[]};
  return route.fulfill({headers,json:latest});
 });
 await page.goto(base+'/projects/P1/stories/ST1');await page.getByLabel('Analysis mode',{exact:true}).waitFor();
 assert.equal(await page.getByLabel('Analysis mode',{exact:true}).inputValue(),'story_only');
 await page.getByLabel('Analysis mode',{exact:true}).selectOption('knowledge_aware');assert.equal(modes.length,0);
 await page.getByRole('button',{name:'Analyze with AI'}).click();
 await page.getByText('No findings proposed. Explicit review is still required.',{exact:true}).waitFor();
 await page.getByText('Knowledge comparison: Not compared.',{exact:true}).waitFor();
 assert.equal(await page.getByText('Excluded source rules',{exact:true}).count(),0);
 assert.equal(await page.getByText('Review independent rules',{exact:true}).count(),0);
 await page.reload();await page.getByText('No findings proposed. Explicit review is still required.',{exact:true}).waitFor();assert.deepEqual(modes,['knowledge_aware']);
 await page.getByLabel('Analysis mode',{exact:true}).selectOption('story_only');await page.getByRole('button',{name:'Analyze with AI'}).click();
 await page.getByText('Knowledge comparison: Not compared.',{exact:true}).waitFor();
 assert.deepEqual(modes,['knowledge_aware','story_only']);
});

test('no eligible rules offers explicit story clarity without a silent retry',async t=>{
 const browser=await chromium.launch({headless:true,channel:'msedge'});t.after(()=>browser.close());
 const {page,context}=await fixture(browser,t);const calls=[];
 await context.route(url=>url.pathname.endsWith('/stories/ST1/analyze'),route=>{
  if(route.request().method()==='OPTIONS')return route.fallback();
  const mode=new URL(route.request().url()).searchParams.get('analysis_mode');calls.push(mode);
  if(mode==='story_only')return route.fallback();
  return route.fulfill({status:409,headers:{'access-control-allow-origin':base,'access-control-allow-credentials':'true'},json:{detail:'Choose Story clarity to analyze this story.'}});
 });
 await page.goto(base+'/projects/P1/stories/ST1');await page.getByLabel('Analysis mode',{exact:true}).selectOption('knowledge_aware');
 await page.getByRole('button',{name:'Analyze with AI'}).click();await page.getByRole('alert').filter({hasText:'Choose Story clarity to analyze this story.'}).waitFor();
 assert.deepEqual(calls,['knowledge_aware']);
 await page.getByLabel('Analysis mode',{exact:true}).selectOption('story_only');await page.getByRole('button',{name:'Analyze with AI'}).click();
 await page.getByText('Knowledge comparison: Not compared.',{exact:true}).waitFor();assert.deepEqual(calls,['knowledge_aware','story_only']);
});


test('story description evidence is labelled separately from acceptance criteria',async t=>{
 const browser=await chromium.launch({headless:true,channel:'msedge'});t.after(()=>browser.close());
 const {page,context}=await fixture(browser,t);
 const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true'};
 const analysis={analysis_id:'a'.repeat(32),status:'needs_review',stale:false,summary:'Clarify record types',analysis_mode:'story_only',knowledge_version_id:null,findings:[{finding_id:'F1',category:'ambiguity',severity:'warning',description:'Default type is missing',question:'Which type is the default?',criterion_quote:null,story_quote:'Employee, Guest, Agent',story_field:'description'}]};
 await context.route(url=>url.origin==='http://feature-api.test'&&url.pathname.endsWith('/stories/ST1/analysis'),route=>route.fulfill({headers,json:analysis}));
 await page.goto(base+'/projects/P1/stories/ST1');
 await page.getByText('Story description: Employee, Guest, Agent',{exact:true}).waitFor();
 await page.locator('blockquote strong').filter({hasText:/^Story description:$/}).waitFor();
 assert.equal(await page.getByText('Acceptance criterion: Employee, Guest, Agent',{exact:true}).count(),0);
});

test('findings paginate in tens and preserve decisions while filtering',async t=>{
 const browser=await chromium.launch({headless:true,channel:'msedge'});t.after(()=>browser.close());
 const {page,context}=await fixture(browser,t);
 const analysis={analysis_id:'b'.repeat(32),status:'needs_review',stale:false,summary:'Review the findings.',analysis_mode:'story_only',knowledge_version_id:null,
  findings:Array.from({length:12},(_,index)=>({finding_id:`F${index+1}`,category:index===11?'gap':'ambiguity',severity:'warning',description:`Finding ${index+1}`,question:'What should happen?'}))};
 await context.route(url=>url.origin==='http://feature-api.test'&&url.pathname.endsWith('/stories/ST1/analysis'),route=>route.fulfill({
  headers:{'access-control-allow-origin':base,'access-control-allow-credentials':'true'},json:analysis,
 }));
 await page.goto(base+'/projects/P1/stories/ST1');
 const table=page.getByRole('table',{name:'Findings'}), paging=page.getByRole('navigation',{name:'Findings pagination'});
 const first=table.getByRole('row').filter({has:page.getByText('Finding 1',{exact:true})});
 await first.getByLabel('Decision',{exact:true}).selectOption('clarified');
 await first.getByLabel('Clarification',{exact:true}).fill('The original edit.');
 const category=page.getByLabel('Finding category',{exact:true});
 assert.equal(await category.evaluate(select=>getComputedStyle(select.closest('label')).display),'flex');
 const headerWeight=await table.getByRole('columnheader',{name:'Category'}).evaluate(cell=>Number(getComputedStyle(cell).fontWeight));
 const styles=await first.getByRole('cell').first().evaluate(cell=>({weight:Number(getComputedStyle(cell).fontWeight),align:getComputedStyle(cell).verticalAlign}));
 assert.ok(headerWeight>styles.weight);
 assert.equal(styles.align,'top');
 assert.equal(await table.locator('tbody tr').count(),10);
 await paging.getByRole('button',{name:'Next'}).click();
 await paging.getByText('Showing 11–12 of 12 findings').waitFor();
 assert.equal(await table.locator('tbody tr').count(),2);
 assert.equal(await paging.getByRole('button',{name:'Next'}).isDisabled(),true);
 await category.selectOption('gap');
 await table.getByText('Finding 12',{exact:true}).waitFor();
 assert.equal(await table.locator('tbody tr').count(),1);
 assert.equal(await paging.count(),0);
 await category.selectOption('all');
 assert.equal(await first.getByLabel('Clarification',{exact:true}).inputValue(),'The original edit.');
});
