// Actual Edge UI; intercepted auth/API, no live account, MongoDB or model traffic.
const {test,before,after}=require('node:test');const assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH||'playwright');
const {mkdirSync}=require('node:fs');
const {join}=require('node:path');
const {fixture,teach,confirmAll,saveApprove,base}=require('./qa-agent-fixture.cjs');let browser;
before(async()=>{browser=await chromium.launch({headless:true,channel:'msedge'});});after(async()=>browser?.close());

test('AI progress stays visible in light and dark themes and honors reduced motion',async t=>{
 const {page,context}=await fixture(browser,t,{ask:true});
 let release;
 const pending=new Promise(resolve=>{release=resolve;});
 t.after(release);
 await context.route('**/knowledge/ask',async route=>{
  if(route.request().method()==='POST')await pending;
  return route.fallback();
 });
 await page.emulateMedia({colorScheme:'light',reducedMotion:'no-preference'});
 await page.goto(base+'/projects/P1/knowledge');
 await page.getByRole('tab',{name:'Ask',exact:true}).click();
 await page.getByLabel('Your question',{exact:true}).fill('Who can create a tour?');
 await page.getByRole('button',{name:'Ask',exact:true}).click();
 const progress=page.getByRole('progressbar',{name:'AI request progress'});
 await progress.waitFor();
 const readStyles=()=>progress.evaluate(track=>{
  const contrast=(a,b)=>{
   const luminance=color=>color.match(/\d+(?:\.\d+)?/g).slice(0,3).map(Number).map(value=>{
    const scaled=value/255;
    return scaled<=0.04045?scaled/12.92:((scaled+0.055)/1.055)**2.4;
   }).reduce((sum,value,index)=>sum+value*[0.2126,0.7152,0.0722][index],0);
   const values=[luminance(a),luminance(b)].sort((first,second)=>second-first);
   return (values[0]+0.05)/(values[1]+0.05);
  };
  const panel=track.parentElement;
  const panelStyle=getComputedStyle(panel);
  const trackStyle=getComputedStyle(track);
  const fill=getComputedStyle(track,'::after');
  const bounds=panel.getBoundingClientRect();
  return {surface:panelStyle.backgroundColor,labelContrast:contrast(panelStyle.color,panelStyle.backgroundColor),
   trackContrast:contrast(fill.backgroundColor,trackStyle.backgroundColor),trackHeight:parseFloat(trackStyle.height),
   animation:fill.animationName,visible:bounds.left>=0&&bounds.right<=innerWidth,backdrop:getComputedStyle(panel.previousElementSibling).backgroundColor};
 });
 async function capture(name){
  const directory=process.env.AI_PROGRESS_EVIDENCE;
  if(directory){mkdirSync(directory,{recursive:true});await page.screenshot({path:join(directory,name)});}
 }
 const light=await readStyles();
 assert.equal(light.surface,'rgb(255, 255, 255)');
 assert.ok(light.labelContrast>4.5&&light.trackContrast>3&&light.trackHeight>=9);
 assert.notEqual(light.animation,'none');
 assert.notEqual(light.backdrop,'rgba(0, 0, 0, 0)');
 assert.equal(await progress.getAttribute('aria-valuenow'),null);
 await capture('ai-progress-light.png');
 await page.setViewportSize({width:390,height:844});
 await page.emulateMedia({colorScheme:'dark',reducedMotion:'reduce'});
 await page.waitForFunction(()=>document.documentElement.dataset.workspaceTheme==='dark');
 const dark=await readStyles();
 assert.equal(dark.surface,'rgb(28, 32, 42)');
 assert.ok(dark.labelContrast>4.5&&dark.trackContrast>3&&dark.visible);
 assert.equal(dark.animation,'none');
 await capture('ai-progress-dark-mobile.png');
 release();
 await progress.waitFor({state:'hidden'});
});

test('leaving Ask clears its result and question without repeating the request',async t=>{
 const {page,calls}=await fixture(browser,t,{ask:true});await page.goto(base+'/projects/P1/knowledge');
 await page.getByRole('tab',{name:'Ask',exact:true}).click();
 await page.getByLabel('Your question',{exact:true}).fill('Which rule applies?');
 await page.getByRole('button',{name:'Ask',exact:true}).click();
 await page.getByRole('region',{name:'Knowledge answer'}).waitFor();
 for(const tab of ['Approved','Review (0)']){
  await page.getByRole('tab',{name:tab,exact:true}).click();
  await page.getByRole('tab',{name:'Ask',exact:true}).click();
  assert.equal(await page.getByLabel('Your question',{exact:true}).inputValue(),'');
  assert.equal(await page.getByRole('region',{name:'Knowledge answer'}).count(),0);
 }
 assert.equal(calls.filter(c=>c.path.endsWith('/ask')).length,1);
});

test('a late Ask response cannot repopulate the fresh tab or trigger a retry',async t=>{
 const {page,context}=await fixture(browser,t,{ask:true});let release,started;
 const held=new Promise(resolve=>{release=resolve;});const entered=new Promise(resolve=>{started=resolve;});let attempts=0;
 t.after(()=>release());
 await context.route('**/knowledge/ask',async route=>{
  attempts++;started();await held;await route.fulfill({headers:{'access-control-allow-origin':base,'access-control-allow-credentials':'true'},json:{status:'not_covered',answer:'Late response',citations:[],knowledge_version_id:null}});
 });
 await page.goto(base+'/projects/P1/knowledge');await page.getByRole('tab',{name:'Ask',exact:true}).click();
 await page.getByLabel('Your question',{exact:true}).fill('Which rule applies?');await page.getByRole('button',{name:'Ask',exact:true}).click();await entered;
 const progress=page.getByRole('progressbar',{name:'AI request progress'});
 await progress.waitFor();
 await page.getByText('Looking up approved knowledge…',{exact:true}).waitFor();
 await page.getByRole('tab',{name:'Approved',exact:true}).click();await page.getByRole('tab',{name:'Ask',exact:true}).click();
 const received=page.waitForResponse(response=>response.url().endsWith('/ask'));release();await received;
 await progress.waitFor({state:'hidden'});
 assert.equal(await page.getByLabel('Your question',{exact:true}).inputValue(),'');
 assert.equal(await page.getByRole('region',{name:'Knowledge answer'}).count(),0);assert.equal(attempts,1);
});

test('the shared progress indicator remains visible while a second AI request is pending',async t=>{
 const {page,context}=await fixture(browser,t,{ask:true});
 let releaseAsk,releaseExtract,notifyExtract;
 const heldAsk=new Promise(resolve=>{releaseAsk=resolve;});
 const heldExtract=new Promise(resolve=>{releaseExtract=resolve;});
 const extractionStarted=new Promise(resolve=>{notifyExtract=resolve;});
 t.after(()=>{releaseAsk();releaseExtract();});
 await context.route(url=>url.pathname.endsWith('/ask'),async route=>{
  if(route.request().method()==='POST')await heldAsk;
  return route.fallback();
 });
 await context.route(url=>url.pathname.endsWith('/extract'),async route=>{
  if(route.request().method()==='POST'){notifyExtract();await heldExtract;}
  return route.fallback();
 });
 await page.goto(base+'/projects/P1/knowledge');
 await page.getByRole('tab',{name:'Ask',exact:true}).click();
 await page.getByLabel('Your question',{exact:true}).fill('Which rule applies?');
 await page.getByRole('button',{name:'Ask',exact:true}).click();
 const progress=page.getByRole('progressbar',{name:'AI request progress'});
 await page.getByText('Looking up approved knowledge…',{exact:true}).waitFor();
 await page.getByRole('tab',{name:'Teach',exact:true}).click();
 await page.getByLabel('Training title',{exact:true}).fill('Pending extraction');
 await page.getByLabel('What should your QA Agent know?',{exact:true}).fill('Rule one.');
 await page.getByRole('button',{name:'Teach agent',exact:true}).click();
 await extractionStarted;
 assert.equal(await progress.count(),1);
 releaseAsk();
 await page.getByText('Extracting knowledge…',{exact:true}).waitFor();
 assert.equal(await progress.isVisible(),true);
 releaseExtract();
 await progress.waitFor({state:'hidden'});
});

test('Ask is gated and never sends a question on navigation',async t=>{
 const f=await fixture(browser,t);await f.page.goto(base+'/projects/P1/knowledge');
 await f.page.getByRole('tab',{name:'Teach',exact:true}).waitFor();
 assert.equal(await f.page.getByRole('tab',{name:'Teach',exact:true}).getAttribute('aria-selected'),'true');
 assert.equal(await f.page.getByRole('tab',{name:'Ask',exact:true}).count(),0);
 assert.equal(f.calls.filter(c=>c.path.endsWith('/ask')).length,0);
});

test('Teach is first and initially selected even when Ask is enabled',async t=>{
 const {page,calls}=await fixture(browser,t,{ask:true});await page.goto(base+'/projects/P1/knowledge');
 const tab=page.getByRole('tab',{name:'Teach',exact:true});await tab.waitFor();
 assert.equal(await tab.getAttribute('aria-selected'),'true');
 assert.deepEqual(await page.getByRole('tablist',{name:'QA Agent workflow'}).getByRole('tab').allTextContents(),['Teach','Ask','Review (0)','Approved']);
 assert.equal(await page.getByLabel('Your question',{exact:true}).count(),0);
 assert.equal(calls.filter(call=>call.path.endsWith('/ask')).length,0);
});

test('Ask returns cited current knowledge and proposes a reviewed correction',async t=>{
 const f=await fixture(browser,t,{ask:true});const {page,calls,versions}=f;await page.goto(base+'/projects/P1/knowledge');
 await teach(page,'Source rules','Rule one.');await confirmAll(page);await saveApprove(page);
 await page.getByRole('tab',{name:'Ask',exact:true}).click();assert.equal(calls.filter(c=>c.path.endsWith('/ask')).length,0);
 await page.getByLabel('Your question',{exact:true}).fill('Which rule applies?');
 await page.getByRole('button',{name:'Ask',exact:true}).click();await page.getByRole('region',{name:'Knowledge answer'}).waitFor();
 await page.getByText('Rule one applies.',{exact:true}).waitFor();
 assert.equal(await page.getByRole('table',{name:'Answer citations'}).isVisible(),false);
 await page.getByText('Sources (1)',{exact:true}).click();
 await page.getByRole('table',{name:'Answer citations'}).waitFor();
 assert.equal(await page.getByRole('button',{name:'Review source',exact:true}).innerText(),'');
 await page.getByRole('button',{name:'Review source',exact:true}).click();await page.getByRole('dialog',{name:'Source evidence'}).waitFor();
 await page.getByRole('button',{name:'Close evidence',exact:true}).click();
 await page.getByRole('button',{name:'Propose correction',exact:true}).click();await page.getByRole('heading',{name:'Review correction'}).waitFor();
 assert.equal(versions.length,1);assert.equal(calls.filter(c=>c.path.endsWith('/ask')).length,1);
});

test('uncertain Ask requires an explicit retry and refresh does not repeat it',async t=>{
 const f=await fixture(browser,t,{ask:true});const {page,context}=f;let attempts=0;
 await context.route('**/knowledge/ask',async route=>{attempts++;if(attempts===1)return route.fulfill({status:503,headers:{'access-control-allow-origin':base,'access-control-allow-credentials':'true'},json:{detail:'Synthetic provider unavailable.'}});return route.fallback();});
 await page.goto(base+'/projects/P1/knowledge');await page.getByRole('tab',{name:'Ask',exact:true}).click();
 await page.getByLabel('Your question',{exact:true}).fill('What is known?');await page.getByRole('button',{name:'Ask',exact:true}).click();
 await page.getByRole('alert').filter({hasText:'Synthetic provider unavailable.'}).waitFor();
 page.once('dialog',dialog=>dialog.dismiss());await page.getByRole('button',{name:'Submit new request explicitly'}).click();assert.equal(attempts,1);
 page.once('dialog',dialog=>dialog.accept());await page.getByRole('button',{name:'Submit new request explicitly'}).click();await page.getByText('Not covered',{exact:true}).waitFor();assert.equal(attempts,2);
 await page.reload();await page.getByRole('tab',{name:'Ask',exact:true}).click();assert.equal(attempts,2);
});
