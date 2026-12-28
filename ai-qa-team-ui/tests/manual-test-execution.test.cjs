// Intercepted UI only: no real authentication, Mongo, AI or browser-provider traffic.
const {test,before,after}=require('node:test');const assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH||'playwright');const {mkdirSync}=require('node:fs');
const base=process.env.FEATURE_UI_URL||'http://127.0.0.1:3123';let browser;
before(async()=>{browser=await chromium.launch({channel:'msedge',headless:true});});after(async()=>browser?.close());
async function fixture(t,{inReview=false,failedExecution=false,resultVerdict="failed",automation=false,openExecution=false,projectAutomation=false,splitReadiness=false,browserStackDisabled=false,automatedPhase}={}){
 const context=await browser.newContext({colorScheme:"light"});t.after(()=>context.close());await context.addCookies([{name:'access_token',value:'synthetic-only',url:base}]);
 const cases=[{testcase_id:'TC1',project_id:'P1',scenario_id:'SC1',title:'Save a draft',status:'draft',created_by:'fixture@example.test',steps:[{action:'Click Save',expected:'Draft saved'}]},{testcase_id:'TC2',project_id:'P1',scenario_id:'SC1',title:'Reject missing name',status:'draft',steps:[{action:'Save blank',expected:'Name required'}]}];
 const procedure=[{instruction:'Click Save',expected:'Draft saved'}];
 if(openExecution)procedure.push({instruction:'Open saved orders',expected:'Orders opened'},{instruction:'Read the list',expected:'Draft visible'});
 const approved=id=>({version_id:(id==='TC1'?'a':'b').repeat(32),case:{title:cases.find(x=>x.testcase_id===id).title,preconditions:['The draft is open'],procedure,assertions:['Draft saved appears']},expectations:[...procedure.map((step,index)=>({id:`step:${index}`,text:step.expected})),{id:'assertion:0',text:'Draft saved appears'}]});
 let manifest=failedExecution||openExecution?{title:'Release 2 regression',release_cycle:'Release 2 / Cycle A',mode:'manual',cases:[{testcase_id:'TC1',specification:{version_id:'a'.repeat(32),case:approved('TC1').case}}]}:null;
 let projectRunStarted = false;
 const executionId = 'e'.repeat(32);
 const executionPath = '/projects/P1/test-results/executions/' + executionId;
 const qaEnvironment = {env_id:'E1',name:'QA environment',base_url:'https://qa.example.com/sign-in',roles:['QA'],browsers:browserStackDisabled?['local']:['local','browserstack']};
 const results=failedExecution?[{run_id:'f'.repeat(32),execution_id:'e'.repeat(32),testcase_id:'TC1',verdict:resultVerdict,actual_result:'Confirmation absent',mode:'manual',lifecycle:'completed',recorded_at:'2026-11-13',specification:{version_id:'a'.repeat(32),case:approved('TC1').case}}]:[];const calls=[];const bugs=[];
 const bugDraft={title:'Failure: Save a draft',summary:'Reported confirmation absent',steps:['Click Save'],expected_result:'Draft saved',actual_result:'Confirmation absent',context:'Release 2',missing_information:['Severity not supplied']};
 await context.route('http://feature-api.test/**',async route=>{
  const req=route.request(),url=new URL(req.url()),path=url.pathname;calls.push({path,method:req.method(),body:req.postData() && !path.includes('/snapshots')?req.postDataJSON():null});
  const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'content-type','access-control-allow-methods':'GET,POST,PATCH,DELETE,OPTIONS'};
  if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});let json=[];
  if(path==='/features')json={manual_test_results:true,automation_execution_ui:automation,project_automation:projectAutomation,test_generation:true,scenario_generation:true,story_management:true,reusable_workflows:true,test_execution_ui:automation,approved_visual_run_admission:automation,visual_runner_lab:true};
  if(path==='/auth/me')json={user:{email:'fixture@example.test',name:'Fixture',onboarding:{onboarding_status:'completed'},subscription:{usage:{},limits:{}}}};
  if(path==='/projects')json=[{project_id:'P1',name:'Synthetic project',current_user_role:'ADMIN'}];
  if(path==='/testcases/project-list'||path==='/testcases/testcases')json=cases;
  if(path==='/projects/P1')json={project_id:'P1',current_user_role:'ADMIN'};
  if(path==='/environments')json=[];
  if(path.endsWith('/attempts/'+'f'.repeat(32)+'/bugs')){if(req.method()==='POST'){const body=req.postDataJSON();bugs.push({...body,bug_id:String(bugs.length+1)});json=bugs.at(-1);}else json={draft:bugDraft,links:bugs};}
  if(path.endsWith('/bug-draft-ai'))json={draft:{...bugDraft,summary:'AI suggested summary'},proposal_id:'d'.repeat(32),requires_review:true};
  if(path==='/projects/P1/test-results')json=Object.fromEntries(cases.map(row=>[row.testcase_id,{design_status:inReview&&row.testcase_id==='TC2'?'in_review':'approved',approved_version_id:approved(row.testcase_id).version_id,manual:results.filter(x=>x.testcase_id===row.testcase_id).at(-1)||null,automated:null}]));
  if(path==='/scenarios/project-list')json=[{scenario_id:'SC1',story_id:'ST1',title:'Draft coverage',steps:[],approved:true,created_by:'fixture@example.test'}];
  if(path==='/projects/P1/test-results/executions'){
   if(req.method()==='POST' && splitReadiness) return route.fulfill({headers,json:{execution_id:'f'.repeat(32)}});
   if(req.method()==='POST'){const body=req.postDataJSON();assert.equal(body.release_cycle,'Release 2 / Cycle A');assert.equal(body.cases.length,2);assert.equal(body.mode,undefined);manifest={title:body.title,release_cycle:body.release_cycle,mode:'manual',environment:null,cases:body.cases.map(item=>({testcase_id:item.testcase_id,specification:{version_id:item.version_id,case:approved(item.testcase_id).case}}))};json={execution_id:'e'.repeat(32)};}
   else json={records:manifest?[{execution_id:'e'.repeat(32),title:manifest.title,release_cycle:manifest.release_cycle,case_count:2,completed_count:results.length,lifecycle:results.length===2?'completed':results.length?'in_progress':'not_started',result_counts:{passed:results.filter(r=>r.verdict==='passed').length,failed:results.filter(r=>r.verdict==='failed').length,not_run:2-results.length},created_at:'2026-11-13T12:00:00Z'}]:[],has_more:false};
  }
  if(path==='/projects/P1/test-results/automation-environments') json=[qaEnvironment];
  if(path==='/projects/P1/test-results/automation-readiness' && req.method()==='POST'){
   json={cases:req.postDataJSON().cases.map(item=>({...item,issues:splitReadiness && item.testcase_id==='TC2'?['Step 2: action is unsupported.']:[]}))};
  }
  if(path==='/projects/P1/test-results/executions/automated' && req.method()==='POST'){
   const body=req.postDataJSON();
   manifest={title:body.title,release_cycle:body.release_cycle,mode:'automated',browser:body.browser,environment:qaEnvironment,
    cases:body.cases.map(item=>({testcase_id:item.testcase_id,issues:[],specification:{version_id:item.version_id,case:approved(item.testcase_id).case}}))};
   json={execution_id:executionId};
  }
  if(path===executionPath+'/mode' && req.method()==='PATCH'){
   const body=req.postDataJSON();
   const selected=body.mode==='automated'?manifest.cases.map(item=>({...item,issues:[]})):manifest.cases;
   manifest={...manifest,mode:body.mode,browser:body.browser,environment:qaEnvironment,cases:selected};
   json={execution_id:executionId,mode:body.mode};
  }
  if(path===executionPath+'/start' && req.method()==='POST'){ projectRunStarted=true; json={lifecycle:'queued'}; }
  if(path===executionPath){
   if(automatedPhase){
    const passed={verdict:'passed',checks:{'step:0':'passed','assertion:0':'passed'}};
    const pending={verdict:null,checks:{}};
    const holding=automatedPhase==='holding';
    return route.fulfill({headers,json:{
     execution_id:executionId,manifest_digest:'d'.repeat(64),can_run:true,
     lifecycle:holding?'running':automatedPhase,
     browser_hold:holding?{closes_at:'2026-12-29T12:00:00Z',close_requested:false}:null,
     manifest:{title:'Live browser fixture',release_cycle:'Cycle 1',mode:'automated',browser:'local',
      environment:qaEnvironment,cases:cases.map(item=>({testcase_id:item.testcase_id,issues:[],specification:{case:approved(item.testcase_id).case}}))},
     case_runs:automatedPhase==='completed'?[passed,passed]:[holding?passed:pending,pending],
    }});
   }
   json={execution_id:executionId,manifest,lifecycle:results.length===2?'completed':'in_progress',completed_count:results.length,results,expectations:{TC1:approved('TC1').expectations,TC2:approved('TC2').expectations}};
   if(projectAutomation)json.can_change_mode=!projectRunStarted;
   if(manifest?.mode==='automated'){
    json.manifest_digest='d'.repeat(64);
    json.can_run=true;
    json.lifecycle=projectRunStarted?'completed':'not_started';
    json.completed_count=projectRunStarted?manifest.cases.length:0;
    json.case_runs=manifest.cases.map(()=>projectRunStarted?{verdict:'passed',checks:{'step:0':'passed'}}:{verdict:null,checks:{}});
   }
  }
  const match=path.match(/^\/projects\/P1\/test-results\/cases\/(TC[12])$/);
  if(match){const id=match[1];if(req.method()==='POST'){const body=req.postDataJSON();if(body.verdict==='passed')assert.deepEqual(body.verified_expectation_ids,['step:0','assertion:0']);const row={...body,run_id:String(results.length+1).repeat(32),testcase_id:id,mode:'manual',lifecycle:'completed',recorded_at:'2026-11-13T12:00:00Z',executor_id:'fixture',executor_display_name:'Fixture Tester',specification:{version_id:body.version_id,case:approved(id).case}};results.push(row);json=row;}else json={eligible_version:approved(id),reason:null,records:results.filter(x=>x.testcase_id===id),has_more:false,environments:[]};}
  return route.fulfill({headers,json});
 });
 const page=await context.newPage();page.setDefaultTimeout(30000);page.setDefaultNavigationTimeout(90000);const errors=[];page.on('pageerror',e=>errors.push(e.message));t.after(()=>assert.deepEqual(errors,[]));return{page,calls,results,setAutomatedPhase:phase=>{automatedPhase=phase;}};
}
async function shot(page,name){if(process.env.MANUAL_UI_EVIDENCE){mkdirSync(process.env.MANUAL_UI_EVIDENCE,{recursive:true});await page.evaluate(()=>window.scrollTo(0,0));await page.screenshot({path:`${process.env.MANUAL_UI_EVIDENCE}/${name}.png`,fullPage:true});}}

test('automated case shows In Progress and Browser Open before its verdict arrives',async t=>{
 const {page,setAutomatedPhase}=await fixture(t,{projectAutomation:true,automatedPhase:'running'});
 await page.goto(base+'/projects/P1/test-execution?execution='+'e'.repeat(32));
 const rows=page.getByRole('region',{name:'Automated execution cases'});
 const first=rows.getByRole('row',{name:/Save a draft/});
 const second=rows.getByRole('row',{name:/Reject missing name/});
 await first.getByText('In Progress',{exact:true}).waitFor();
 await second.getByText('Not run',{exact:true}).first().waitFor();
 await first.getByText('Step results',{exact:true}).click();
 await first.getByText('Awaiting result',{exact:true}).waitFor();
 setAutomatedPhase('holding');
 await first.locator('.design-badge').getByText('Passed',{exact:true}).waitFor();
 await second.getByText('Browser Open',{exact:true}).waitFor();
 assert.equal(await second.locator('.design-badge').textContent(),'Browser Open');
 setAutomatedPhase('completed');
 await second.locator('.design-badge').getByText('Passed',{exact:true}).waitFor();
});

test('select mode at creation, change it on the same saved execution, and lock it after start',async t=>{
 const {page,calls}=await fixture(t,{projectAutomation:true});
 await page.goto(base+'/projects/P1/testcases');
 await page.getByLabel('Select TC1',{exact:true}).check();
 await page.getByLabel('Select TC2',{exact:true}).check();
 await page.getByRole('button',{name:'Create Test Execution',exact:true}).click();
 await page.getByLabel('Execution title').fill('Project browser smoke');
 await page.getByLabel('Release / Cycle details').fill('Release 2 / Cycle A');
 const mode=page.getByLabel('Mode',{exact:true});
 assert.equal(await mode.inputValue(),'manual');
 await mode.selectOption('automated');
 await page.getByLabel('Project environment',{exact:true}).selectOption('E1');
 assert.equal(await page.getByLabel('Browser',{exact:true}).inputValue(),'');
 await page.getByLabel('Browser',{exact:true}).selectOption('browserstack');
 await page.getByRole('button',{name:'Check automation readiness'}).click();
 await page.getByRole('button',{name:'Create automated execution',exact:true}).click();
 await page.getByText('Automated · BrowserStack · 0/2 cases with step results',{exact:true}).waitFor();
 const executionUrl=page.url();
 await page.getByRole('button',{name:'Change mode',exact:true}).click();
 await page.getByRole('button',{name:'Save mode',exact:true}).click();
 await page.getByRole('region',{name:'Execution cases',exact:true}).waitFor();
 assert.equal(page.url(),executionUrl);
 await page.getByRole('button',{name:'Change mode',exact:true}).click();
 await page.getByLabel('Project environment',{exact:true}).selectOption('E1');
 await page.getByLabel('Browser',{exact:true}).selectOption('local');
 await page.getByRole('button',{name:'Save mode',exact:true}).click();
 await page.getByText('Automated · Local Chrome · 0/2 cases with step results',{exact:true}).waitFor();
 await page.getByRole('button',{name:'Run automation',exact:true}).click();
 await page.getByText('Automated · Local Chrome · 2/2 cases with step results',{exact:true}).waitFor();
 assert.equal(await page.getByRole('button',{name:'Change mode',exact:true}).count(),0);
 assert.deepEqual(calls.filter(call=>call.method==='PATCH'&&call.path.endsWith('/mode')).map(call=>call.body.mode),['manual','automated']);
});

test('Change mode keeps its controls visible and explains unavailable BrowserStack on a short screen',async t=>{
 const {page}=await fixture(t,{projectAutomation:true,openExecution:true,browserStackDisabled:true});
 await page.setViewportSize({width:360,height:360});
 await page.goto(base+'/projects/P1/test-execution?execution='+'e'.repeat(32));
 await page.getByRole('button',{name:'Change mode',exact:true}).click();
 const dialog=page.getByRole('dialog',{name:'Change execution mode'});
 await dialog.getByRole('heading',{name:'Change execution mode'}).waitFor();
 const save=dialog.getByRole('button',{name:'Save mode'});
 assert.equal(await save.isDisabled(),true);
 await dialog.getByLabel('Project environment',{exact:true}).selectOption('E1');
 assert.equal(await dialog.getByRole('option',{name:'BrowserStack (unavailable)'}).isDisabled(),true);
 assert.match(await dialog.getByLabel('Browser',{exact:true}).getAttribute('aria-describedby'),/\S/);
 await dialog.getByText(/BrowserStack is unavailable in this deployment/).waitFor();
 const body=dialog.locator('.workspace-dialog-body');
 assert.equal(await body.evaluate(el=>el.scrollHeight>el.clientHeight),true);
 await body.evaluate(el=>{el.scrollTop=el.scrollHeight;});
 for(const button of [save,dialog.getByRole('button',{name:'Close',exact:true})]){
  const box=await button.boundingBox();
  assert.ok(box && box.y>=0 && box.y+box.height<=360);
 }
 await save.click();
 await page.getByRole('button',{name:'Run automation'}).waitFor();
});

test('readiness separates ready and manual cases before creating either execution',async t=>{
 const {page,calls}=await fixture(t,{projectAutomation:true,splitReadiness:true,browserStackDisabled:true});
 await page.goto(base+'/projects/P1/testcases');
 await page.getByLabel('Select TC1',{exact:true}).check();
 await page.getByLabel('Select TC2',{exact:true}).check();
 await page.getByRole('button',{name:'Create Test Execution',exact:true}).click();
 await page.getByLabel('Execution title').fill('Split run');
 await page.getByLabel('Release / Cycle details').fill('Cycle 1');
 await page.getByLabel('Mode',{exact:true}).selectOption('automated');
 const readiness = page.getByRole('button',{name:'Check automation readiness'});
 await page.waitForFunction(()=>document.querySelector('select[aria-label="Project environment"]')?.value==='E1');
 assert.equal(await page.getByLabel('Browser',{exact:true}).inputValue(),'local');
 assert.equal(await page.getByLabel('Credential role',{exact:true}).inputValue(),'QA');
 assert.match(await readiness.getAttribute('class'),/\bworkspace-primary\b/);
 const role = page.getByLabel('Credential role',{exact:true});
 assert.equal(await role.locator('option[value=""]').textContent(),'None');
 await role.selectOption('');
 await page.getByLabel('Mode',{exact:true}).selectOption('manual');
 await page.getByLabel('Mode',{exact:true}).selectOption('automated');
 await role.locator('option').filter({hasText:'QA'}).waitFor({state:'attached'});
 assert.equal(await role.inputValue(),'');
 await role.selectOption('QA');
 await readiness.click();
 await page.getByText('1 ready for automation · 1 needs attention',{exact:true}).waitFor();
 await page.getByText('Step 2: action is unsupported.',{exact:true}).waitFor();
 assert.equal(await page.getByRole('link',{name:'Review test design'}).getAttribute('href'),
  '/projects/P1/testcases?review=TC2&automation=1&environment=E1&credential_role=QA');
 assert.equal(calls.filter(item=>item.method==='POST' && item.path.endsWith('/executions')).length,0);
 await page.getByRole('button',{name:'Create execution for ready cases'}).click();
 await page.getByRole('link',{name:'Open automated execution'}).waitFor();
 await page.getByRole('button',{name:'Create manual execution for remaining cases'}).click();
 await page.getByRole('link',{name:'Open manual execution'}).waitFor();
 const automated=calls.find(item=>item.method==='POST' && item.path.endsWith('/executions/automated'));
 const manual=calls.find(item=>item.method==='POST' && item.path.endsWith('/executions'));
 assert.deepEqual(automated.body.cases.map(item=>item.testcase_id),['TC1']);
 assert.equal(automated.body.require_ready,true);
 assert.deepEqual(manual.body.cases.map(item=>item.testcase_id),['TC2']);
 assert.equal(manual.body.environment_id,'E1');
});

test('select approved cases, create Release/Cycle execution, record and retain separate results',async t=>{
 const{page,calls,results}=await fixture(t);await page.goto(base+'/projects/P1/testcases');await page.getByRole('button',{name:'Save a draft',exact:true}).waitFor();
 assert.equal(await page.getByRole('columnheader',{name:'Latest automated result'}).count(),0);assert.equal(await page.getByRole('link',{name:'Visual Runner Lab',exact:true}).count(),0);assert.equal(calls.filter(x=>x.path.includes('visual-specifications')).length,0);
 const approved=page.locator('.design-badge').filter({hasText:/^Approved$/}).first();await approved.waitFor();assert.equal(await approved.evaluate(el=>getComputedStyle(el).color),'rgb(22, 101, 52)');await page.getByLabel('Select TC1',{exact:true}).check();await page.getByLabel('Select TC2',{exact:true}).check();await shot(page,'cases-table');await page.getByRole('button',{name:'Create Test Execution',exact:true}).click();await page.getByLabel('Execution title').fill('Release 2 regression');await page.getByLabel('Release / Cycle details').fill('Release 2 / Cycle A');await page.getByRole('button',{name:'Create manual execution'}).click();
 await page.getByRole('heading',{name:'Release 2 regression'}).waitFor();
 const rows=page.getByRole('region',{name:'Execution cases'}).getByRole('row');
 await rows.nth(1).getByRole('button',{name:'Record result',exact:true}).click();
 const dialog=page.getByRole('dialog');
 const save=dialog.getByRole('button',{name:'Save result',exact:true});
 await dialog.getByLabel('Actual result',{exact:true}).fill('Draft saved appeared');
 await dialog.getByRole('button',{name:'Pass all',exact:true}).click();
 assert.equal(await dialog.getByLabel('Result for step 1').inputValue(),'passed');
 const procedureGroup=dialog.getByRole('group',{name:'Record Test Results',exact:true});
 await procedureGroup.getByRole('heading',{name:'Pre-requisites',exact:true}).waitFor();
 await procedureGroup.getByText('The draft is open',{exact:true}).waitFor();
 assert.equal(await dialog.getByText('Earlier versions remain historical evidence.',{exact:false}).count(),0);
 assert.equal(await dialog.getByText('Confirm additional approved expectations',{exact:true}).count(),0);
 assert.equal(await procedureGroup.getByRole('checkbox').count(),0);
 await procedureGroup.getByText('Expected: Draft saved appears',{exact:true}).waitFor();
 assert.equal(await save.getAttribute('aria-describedby'),'manual-result-confirmation');
 assert.equal(await save.isEnabled(),true);
 await dialog.getByRole('button',{name:'Clear all',exact:true}).click();
 assert.equal(await dialog.getByLabel('Result for step 1').inputValue(),'');
 assert.equal(await save.isDisabled(),true);
 await dialog.getByRole('button',{name:'Pass all',exact:true}).click();
 await save.click();
 await dialog.getByRole('status').filter({hasText:'Manual result saved'}).waitFor();
 await dialog.getByRole('button',{name:'Close',exact:true}).click();
 await rows.nth(1).getByText(/^passed$/i).waitFor();
 assert.equal(await rows.nth(1).getByRole('button',{name:'Create bug',exact:true}).count(),0);
 assert.equal(await rows.nth(2).getByRole('button',{name:'Create bug',exact:true}).count(),0);
 await rows.nth(2).getByRole('button',{name:'Record result',exact:true}).click();
 await dialog.getByLabel('Actual result',{exact:true}).fill('Required-field message absent');
 await dialog.getByRole('button',{name:'Fail all',exact:true}).click();
 assert.equal(await dialog.getByLabel('Result for step 1').inputValue(),'failed');
 await save.click();
 await dialog.getByRole('status').filter({hasText:'Manual result saved'}).waitFor();
 await dialog.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByText('2/2 case results recorded',{exact:false}).waitFor();await page.getByRole('columnheader',{name:'Executed By',exact:true}).waitFor();assert.equal(await page.getByRole('cell',{name:'Fixture Tester',exact:true}).count(),2);const completed=page.locator('.design-badge').filter({hasText:/^completed$/i});assert.equal(await completed.evaluate(el=>getComputedStyle(el).color),'rgb(22, 101, 52)');assert.equal(results.length,2);const outcomeBadges=page.getByRole('region',{name:'Execution cases'}).locator('.design-badge');assert.equal(await outcomeBadges.filter({hasText:/^passed$/i}).evaluate(el=>getComputedStyle(el).color),'rgb(22, 101, 52)');assert.equal(await outcomeBadges.filter({hasText:/^failed$/i}).evaluate(el=>getComputedStyle(el).color),'rgb(185, 28, 28)');await page.getByRole('columnheader',{name:'Result',exact:true}).waitFor();assert.equal(await page.getByRole('columnheader',{name:'Manual verdict',exact:true}).count(),0);assert.equal(await page.getByText('a'.repeat(32),{exact:true}).count(),0);await page.reload();await page.getByText('Required-field message absent',{exact:true}).waitFor();await shot(page,'execution-results');await page.setViewportSize({width:390,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));await shot(page,'execution-mobile');await page.goto(base+'/projects/P1/testcases');const executionLink=page.getByRole('link',{name:'Execution for TC1'}).first();await executionLink.waitFor();assert.equal(await executionLink.textContent(),'View');assert.ok((await executionLink.getAttribute('href')).endsWith('execution='+'e'.repeat(32)));const manualCell=page.getByRole('row').filter({hasText:'Save a draft'}).getByRole('cell').nth(4);assert.equal((await manualCell.innerText()).includes('Version'),false);await executionLink.click();await page.getByRole('heading',{name:'Release 2 regression'}).waitFor();await page.getByRole('link',{name:'All manual executions',exact:true}).click();await page.getByText('2/2 recorded',{exact:true}).waitFor();await page.getByText('Passed: 1',{exact:true}).waitFor();await page.getByText('Failed: 1',{exact:true}).waitFor();await page.getByText('Not run: 0',{exact:true}).waitFor();
 assert.equal(calls.filter(x=>/approved-visual|visual-specifications|\/execute|\/visual-lab/.test(x.path)).length,0);
});
test('a blocked step overrides a failed step and history retains the steps marked Not run',async t=>{
 const {page,results}=await fixture(t,{openExecution:true});
 await page.goto(base+'/projects/P1/test-execution?execution='+'e'.repeat(32));
 await page.getByRole('button',{name:'Record result',exact:true}).click();
 const dialog=page.getByRole('dialog');
 await dialog.getByLabel('Result for step 1').selectOption('failed');
 await dialog.getByLabel('Result for step 2').selectOption('blocked');
 await dialog.getByLabel('Actual result',{exact:true}).fill('Could not open saved orders.');
 assert.equal(await dialog.getByRole('button',{name:'Save result',exact:true}).isDisabled(),true);
 await dialog.getByLabel('Result for step 3').selectOption('not_run');
 await dialog.getByRole('status').filter({hasText:/Overall result.*Blocked/i}).waitFor();
 await dialog.getByRole('button',{name:'Save result',exact:true}).click();
 await dialog.getByRole('status').filter({hasText:'Manual result saved'}).waitFor();
 assert.equal(results[0].verdict,'blocked');
 assert.deepEqual(results[0].step_results,['failed','blocked','not_run']);
 await dialog.getByRole('button',{name:'Close',exact:true}).click();
 await page.reload();
 await page.getByRole('button',{name:'View result',exact:true}).click();
 await dialog.locator('.manual-attempt summary').click();
 await dialog.getByText('Read the list — Expected: Draft visible',{exact:false}).waitFor();
 await dialog.getByRole('listitem').filter({hasText:'Read the list'}).getByText('Not run',{exact:false}).waitFor();
});
test('Test Cases removes standalone result entry and retains execution creation',async t=>{
 const{page,calls}=await fixture(t);await page.goto(base+'/projects/P1/testcases');await page.getByRole('button',{name:'Review test case'}).first().waitFor();
 assert.deepEqual((await page.getByRole('columnheader').allTextContents()).slice(-2),['History','Actions']);
 assert.equal(await page.getByRole('button',{name:'Record manual result'}).count(),0);
 assert.equal(await page.getByText('Visual execution specification',{exact:true}).count(),0);
 assert.equal(calls.filter(call=>call.method==='POST').length,0);
});

test('automation direct routes stay hidden while manual Test Execution remains accessible',async t=>{
 const{page,calls}=await fixture(t);await page.goto(base+'/projects/P1/visual-lab');await page.getByText('Automation execution is hidden.',{exact:true}).waitFor();assert.equal(calls.filter(x=>x.path.includes('visual-lab')).length,0);await page.goto(base+'/projects/P1/test-execution');await page.getByText('No manual executions on this page',{exact:true}).waitFor();assert.equal(calls.filter(x=>x.method==='POST').length,0);
});

test('design statuses use clear labels and readable theme-aware text colors',async t=>{
 const{page}=await fixture(t,{inReview:true});await page.goto(base+'/projects/P1/testcases');const approved=page.locator('.design-badge').filter({hasText:/^Approved$/}).first();const review=page.locator('.design-badge').filter({hasText:/^In Review$/});await review.waitFor();assert.equal(await approved.evaluate(el=>getComputedStyle(el).color),'rgb(22, 101, 52)');await page.getByRole('button',{name:'Account and appearance'}).click();await page.getByRole('menuitemradio',{name:'Dark',exact:true}).click();await page.waitForFunction(()=>document.documentElement.dataset.workspaceTheme==='dark');assert.equal(await approved.evaluate(el=>getComputedStyle(el).color),'rgb(134, 239, 172)');await shot(page,'status-colors-dark');
});

for(const verdict of ['failed','blocked'])test(`${verdict} execution supports reviewed local bug drafts, explicit AI and HTTPS linking`,async t=>{
 const{page,calls}=await fixture(t,{failedExecution:true,resultVerdict:verdict});await page.goto(base+'/projects/P1/test-execution?execution='+'e'.repeat(32));
 await page.getByRole('columnheader',{name:'Bugs',exact:true}).waitFor();await shot(page,`bug-actions-${verdict}`);await page.getByRole('button',{name:'Create bug',exact:true}).click();
 await page.getByRole('dialog',{name:'Draft Bug',exact:true}).waitFor();assert.ok(await page.getByRole('dialog',{name:'Draft Bug',exact:true}).getByRole('button',{name:'Create bug',exact:true}).locator('svg').evaluate(el=>el.getBoundingClientRect().width>=16));await page.getByLabel('Bug title',{exact:true}).waitFor();assert.equal(await page.getByLabel('Bug context',{exact:true}).count(),0);await page.getByText('Edit steps and results',{exact:true}).click();await page.getByLabel('Actual result',{exact:true}).waitFor();
 assert.equal(calls.filter(call=>call.path.endsWith('bug-draft-ai')).length,0);
 const save=page.getByRole('button',{name:'Save bug draft',exact:true});assert.equal(await save.isDisabled(),true);
 await page.getByLabel('Bug title',{exact:true}).fill('Editable failure report');
 await page.evaluate(()=>{Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>{window.__copiedBugReport=text;}}});});await page.getByRole('button',{name:'Copy report',exact:true}).click();await page.getByRole('status').filter({hasText:'Report copied.'}).waitFor();assert.ok((await page.evaluate(()=>window.__copiedBugReport)).includes('Environment:\n\n'));await page.getByLabel('I reviewed this bug information and its link to this attempt.').check();assert.equal(await save.isDisabled(),true);assert.equal(await page.getByRole('button',{name:'Copy report',exact:true}).isEnabled(),true);await page.getByLabel('Environment',{exact:true}).fill('QA sandbox');await page.getByLabel('I reviewed this bug information and its link to this attempt.').check();await page.evaluate(()=>{Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>{window.__copiedBugReport=text;}}});});await page.getByRole('button',{name:'Copy report',exact:true}).click();await page.getByRole('status').filter({hasText:'Report copied.'}).waitFor();const report=await page.getByLabel('Report to copy',{exact:true}).inputValue();assert.equal(await page.evaluate(()=>window.__copiedBugReport),report);for(const text of ['Steps to reproduce:','Environment:\nQA sandbox','Expected result:','Actual result:'])assert.ok(report.includes(text));assert.equal(report.includes('Bug context'),false);await save.click();
 await page.getByText('Bug draft saved locally. Nothing was published externally.',{exact:true}).waitFor();
 await page.getByRole('button',{name:'Link existing bug',exact:true}).click();await page.getByLabel('Existing bug HTTPS URL').fill('http://bugs.example.test/1');assert.equal(await page.getByRole('button',{name:'Save bug link'}).isDisabled(),true);
 await page.getByLabel('Existing bug HTTPS URL').fill('https://bugs.example.test/1');await page.getByLabel('I reviewed this bug information and its link to this attempt.').check();await page.getByRole('button',{name:'Save bug link'}).click();
 await page.getByRole('link',{name:'Open linked bug'}).waitFor();assert.equal(await page.getByRole('link',{name:'Open linked bug'}).getAttribute('rel'),'noopener noreferrer');
 await page.getByRole('button',{name:'Create bug',exact:true}).click();await page.getByRole('button',{name:'Draft with AI',exact:true}).click();await page.waitForFunction(()=>document.querySelector('textarea[aria-label="Bug summary"]')?.value==='AI suggested summary');
 assert.equal(await page.getByLabel('Environment',{exact:true}).inputValue(),'QA sandbox');assert.equal(await page.getByLabel('Bug summary',{exact:true}).inputValue(),'AI suggested summary');assert.equal(await page.getByRole('button',{name:'Save bug draft'}).isDisabled(),true);
 assert.equal(calls.filter(call=>call.path.endsWith('/bug-draft-ai')&&call.method==='POST').length,1);
});
test('automation specifications live in explicitly opened execution setup only',async t=>{
 const{page,calls}=await fixture(t,{automation:true});await page.goto(base+'/projects/P1/test-execution');
 await page.getByText('Automation setup',{exact:true}).waitFor();assert.equal(calls.filter(call=>call.path.includes('visual-specifications')).length,0);
 await page.getByText('Automation setup',{exact:true}).click();await page.getByLabel('Test case for automation specification',{exact:true}).waitFor();
 await page.getByText('Visual execution specification',{exact:true}).waitFor();
 assert.equal(calls.filter(call=>call.method==='POST').length,0);
});

test('execution and saved result share the snapshot dialog with independent evidence scopes',async t=>{
 const {page}=await fixture(t,{failedExecution:true});
 const clock='2026-11-13';
 const runId='f'.repeat(32);
 const snapshotId='c'.repeat(64);
 const png='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a3ZsAAAAASUVORK5CYII=';
 const metadata={snapshot_id:snapshotId,media_type:'image/png',width:1,height:1,size_bytes:68};
 const uploads=new Map();
 const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'content-type','access-control-allow-methods':'GET,POST,OPTIONS'};
 await page.context().route(url=>url.hostname==='feature-api.test'&&url.pathname.includes('/snapshots'),async route=>{
  const request=route.request();const scope=new URL(request.url()).searchParams.get('run_id')||'';
  if(request.method()==='OPTIONS')return route.fulfill({headers,status:204});
  if(request.method()==='POST'){
   assert.equal(request.headers()['content-type'],'image/png');
   assert.deepEqual(request.postDataBuffer(),Buffer.from(png,'base64'));
   uploads.set(scope,metadata);
   return route.fulfill({headers,status:201,json:metadata});
  }
  if(new URL(request.url()).pathname.endsWith(snapshotId))return route.fulfill({headers,json:{media_type:'image/png',base64:png}});
  return route.fulfill({headers,json:{snapshots:uploads.has(scope)?[metadata]:[],max_images:3,max_bytes:2097152}});
 });
 await page.goto(base+'/projects/P1/test-execution?execution='+'e'.repeat(32));
 await page.getByRole('columnheader',{name:'Result recorded'}).waitFor();
 assert.equal(await page.getByRole('region',{name:'Execution cases'}).locator('time').getAttribute('datetime'),clock);
 const snapshots=page.getByRole('dialog',{name:'Execution snapshots'});
 async function attach(){
  await snapshots.getByRole('button',{name:'Upload snapshot'}).waitFor();
  await snapshots.locator('input[type=file]').setInputFiles({name:'evidence.png',mimeType:'image/png',buffer:Buffer.from(png,'base64')});
  await snapshots.getByText('Snapshot attached.').waitFor();
 }
 await page.getByRole('button',{name:'Attach snapshots'}).click();
 assert.equal(await snapshots.getByLabel('Attach to').inputValue(),'');
 await attach();
 await snapshots.getByRole('button',{name:'View snapshot 1'}).click();
 await snapshots.getByRole('img',{name:'Test evidence snapshot 1'}).waitFor();
 await snapshots.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('button',{name:'View result'}).click();
 const result=page.getByRole('dialog',{name:/Manual results/});
 await result.getByRole('button',{name:'Attach snapshots'}).click();
 assert.equal(await snapshots.getByLabel('Attach to').inputValue(),runId);
 await snapshots.getByText(/0 of 3 attached/).waitFor();
 await attach();
 assert.deepEqual([...uploads.keys()],['',runId]);
});

test('automated sign-in explains the timeout and attaches a snapshot to the affected case',async t=>{
 const {page}=await fixture(t,{projectAutomation:true});
 const executionId='e'.repeat(32);
 const endpoint=`/projects/P1/test-results/executions/${executionId}`;
 const reason='The login was submitted, but the Dashboard heading did not appear within the 15-second check window.';
 const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'content-type','access-control-allow-methods':'GET,POST,OPTIONS'};
 let uploadScope;
 await page.context().route(url=>url.hostname==='feature-api.test' && url.pathname.startsWith(endpoint),async route=>{
  const request=route.request(), url=new URL(request.url());
  if(request.method()==='OPTIONS')return route.fulfill({headers,status:204});
  if(url.pathname.endsWith('/snapshots')){
   if(request.method()==='POST'){
    uploadScope=url.searchParams.get('case_id');
    return route.fulfill({headers,status:201,json:{snapshot_id:'c'.repeat(64),width:1,height:1,size_bytes:68}});
   }
   return route.fulfill({headers,json:{snapshots:[],max_images:3,max_bytes:2097152}});
  }
  return route.fulfill({headers,json:{
   execution_id:executionId,lifecycle:'completed',can_run:true,can_change_mode:false,
   manifest:{title:'Sign-in validation',release_cycle:'Cycle 4',mode:'automated',browser:'local',
    environment:{name:'QA',env_id:'E1',base_url:'https://qa.example.com/login'},
    cases:[{testcase_id:'TC1',issues:[],specification:{case:{title:'Sign in',procedure:[{instruction:'Sign in using the selected environment role',expected:'Dashboard is visible'}]}}}]},
   case_runs:[{verdict:'needs_review',checks:{'step:0':'needs_review'},step_reasons:{'step:0':reason}}],
  }});
 });
 await page.goto(base+'/projects/P1/test-execution?execution='+executionId);
 await page.getByText(reason,{exact:true}).waitFor();
 await page.getByRole('button',{name:'Attach or view snapshots'}).click();
 const dialog=page.getByRole('dialog',{name:'Execution snapshots'});
 await dialog.getByRole('button',{name:'Upload snapshot'}).waitFor();
 await dialog.locator('input[type=file]').setInputFiles({name:'evidence.png',mimeType:'image/png',
  buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a3ZsAAAAASUVORK5CYII=','base64')});
 await dialog.getByText('Snapshot attached.').waitFor();
 assert.equal(uploadScope,'TC1');
});

test('latest execution details appear in History next to Actions',async t=>{
 const {page,results}=await fixture(t,{failedExecution:true});
 results[0].executor_display_name='Fixture Tester';
 results[0].recorded_at='2026-11-13T12:00:00Z';
 await page.goto(base+'/projects/P1/testcases');
 const row=page.getByRole('row').filter({has:page.getByRole('button',{name:'Save a draft',exact:true})});
 const history=row.getByRole('cell').nth(4);
 const execution=history.locator('dl > div').filter({has:page.getByText('Latest Execution:',{exact:true})});
 const link=execution.getByRole('link',{name:'Execution for TC1'});
 await link.waitFor();
 const status=execution.getByText('Failed',{exact:true});
 const dateRow=history.locator('dl > div').filter({has:page.getByText('Last Execution Date:',{exact:true})});
 const timestamp=dateRow.locator('time');
 assert.equal(await status.count(),1);
 assert.equal(await execution.locator('.design-badge').count(),0);
 assert.equal(await timestamp.getAttribute('datetime'),'2026-11-13T12:00:00.000Z');
 assert.match(await link.getAttribute('href'),/execution=e{32}$/);
 const [linkBox,statusBox,timeBox]=await Promise.all([link.boundingBox(),status.boundingBox(),timestamp.boundingBox()]);
 assert.ok(linkBox.x<statusBox.x&&Math.abs(linkBox.y-statusBox.y)<2);
 assert.ok(timeBox.y>statusBox.y);
 assert.equal(await execution.locator('time').count(),0);
 const gaps=await history.locator('dl > div').evaluateAll(rows=>rows.map(row=>{
  const label=row.querySelector('dt').getBoundingClientRect(),value=row.querySelector('dd').getBoundingClientRect();
  return value.left-label.right;
 }));
 assert.ok(gaps.every(gap=>gap>=0&&gap<8),`Unexpected History gaps: ${gaps}`);
});
