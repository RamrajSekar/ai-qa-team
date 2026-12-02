// Browser UX with synthetic API/auth; never real billing or AI calls.
const {test,before,after}=require('node:test');
const assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH||'playwright');
const base=process.env.FEATURE_UI_URL||'http://127.0.0.1:3128';let browser;
before(async()=>{browser=await chromium.launch({headless:true,channel:'msedge'});});
after(async()=>browser?.close());
async function fixture(t,{role='OWNER',pending=false,unauthorizedCheckout=false,unsafeRedirect=false,portalAvailable=false,canUpgrade=false,invoiceUrl=null,rejectQuote=false,canCancel=false,cancelAt=null,ended=false,renewsAt=null}={}){
 const context=await browser.newContext();t.after(()=>context.close());
 await context.addCookies([{name:'access_token',value:'synthetic-billing-fixture',url:base}]);
 const user={_id:'fixture',email:'fixture@example.com',name:'Fixture',account_id:'ACC_fixture',account_role:role,onboarding:{onboarding_status:'completed'}};
 const calls=[],dismissed=new Set();let threshold=80;
 const subscription={plan:'free',status:'active',entitlement_version:2,ai_allowance_version:1,usage:{managed_ai_credits_used:40,byok_ai_requests_used:0,projects_used:1,stories_used:2,scenarios_used:3,testcases_used:1,team_members_used:0},limits:{managed_ai_credits_limit:50,byok_ai_requests_limit:50,projects_limit:1,stories_limit:5,scenarios_limit:10,testcases_limit:10,team_members_limit:2,testcases_basic_limit:null,testcases_medium_limit:null,testcases_advanced_limit:null}};
 const status={checkout_available:!portalAvailable&&!canUpgrade,portal_available:portalAvailable,test_mode:true,state:ended?'ended':cancelAt||renewsAt?'active':'unconfigured',
  cancel_at:cancelAt,cancel_at_period_end:false,paid_until:renewsAt,
  upgrade_available:canUpgrade,upgrade_pending:null,cancel_available:canCancel,hosted_domains:{checkout:'checkout.stripe.com',portal:'billing.stripe.com',invoice:'invoice.stripe.com'},
  pending:pending?{request_id:'a'.repeat(32),plan:'team',state:'UNKNOWN'}:null};
 await context.route('http://feature-api.test/**',async route=>{
  const req=route.request(),path=new URL(req.url()).pathname,method=req.method();
  const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'content-type','access-control-allow-methods':'GET,POST,OPTIONS'};
  if(method==='OPTIONS')return route.fulfill({status:204,headers});
  const body=req.postData()?req.postDataJSON():null;calls.push({path,method,body});let json=[];
  if(path==='/auth/me')json={user};
  if(path==='/features')json={customer_accounts:true,account_subscriptions:true,separate_ai_allowances:true};
  if(path==='/auth/pricing')json=require('./pricing-catalog-fixture.cjs')();
  if(path==='/account')json={account_id:'ACC_fixture',name:'Fixture',current_user_role:role,setup_status:'COMPLETE'};
  if(path==='/account/subscription')json={billing_scope:'ACCOUNT',subscription:{...subscription,usage:{...subscription.usage,managed_ai_credits_used:threshold===80?40:50,scenarios_basic_used:1,scenarios_medium_used:2,scenarios_advanced_used:0,testcases_basic_used:1,testcases_medium_used:0,testcases_advanced_used:0}},experience:{period:{start:'2026-11-01T00:00:00Z',end:'2026-12-01T00:00:00Z',timezone:'UTC',projected:false},seats:{included:3,extra:0,purchasable:false},subscription_timing:{cancel_at:cancelAt,renews_at:cancelAt?null:renewsAt,ended},notices:dismissed.has('notice'+threshold)?[]:[{id:'notice'+threshold,metric:'managed_ai_credits',threshold,message:threshold===80?'Managed AI: at least 80% used.':'Managed AI limit reached. Manual work stays available.',used:threshold===80?40:50,limit:50}]}};
  if(path.startsWith('/account/usage/notices/')){dismissed.add(path.split('/')[4]);json={dismissed:true};}
  if(path==='/account/billing')json=status;
  if(path==='/account/billing/refunds')json={test_mode:true,refunds:[{amount_cents:9830,status:'succeeded',created_at:1796148485}]};
  if(path==='/account/billing/portal')json={url:'https://billing.stripe.com/p/session/test-fixture'};
  if(path==='/account/billing/portal/cancel')json={url:'https://billing.stripe.com/p/session/cancel-fixture'};
  if(path==='/account/billing/upgrade/quote')json={quote_id:'b'.repeat(32),amount_due:5000,monthly_cents:14900,renews_at:1798675200};
  if(path==='/account/billing/upgrade/quote'&&rejectQuote)return route.fulfill({headers,status:409,json:{detail:'The upgrade invoice requires billing review.'}});
  if(path==='/account/billing/upgrade/confirm'){
   status.upgrade_available=false;status.upgrade_pending='AWAITING_PAYMENT';json={payment_url:invoiceUrl};
  }
  if(path==='/account/billing/checkout')return route.fulfill({headers,status:unsafeRedirect?200:unauthorizedCheckout?401:502,json:unsafeRedirect?{url:'https://untrusted.example/checkout'}:{detail:'Synthetic uncertain checkout. Resume the saved request.'}});
  await route.fulfill({headers,json});
 });
 const page=await context.newPage();page.setDefaultTimeout(30000);page.setDefaultNavigationTimeout(90000);
 const errors=[];page.on('pageerror',error=>errors.push(error.message));t.after(()=>assert.deepEqual(errors,[]));
 return {page,calls,setThreshold:value=>{threshold=value;},setPlan:plan=>{subscription.plan=plan;}};
}
test('usage notices persist on refresh and higher threshold remains visible',async t=>{
 const {page,calls,setThreshold}=await fixture(t);await page.goto(base+'/settings/account');
 await page.getByRole('button',{name:'Dismiss managed_ai_credits 80% notice'}).waitFor();
 await page.getByText(/Resets Dec 1, 2026 \(UTC\)/).waitFor();
 assert.equal(calls.filter(c=>c.method==='POST').length,0);
 await page.getByRole('button',{name:'Dismiss managed_ai_credits 80% notice'}).click();
 await page.reload();await page.getByRole('heading',{name:'Subscription & usage'}).waitFor();
 assert.equal(await page.getByRole('button',{name:/Dismiss managed_ai_credits/}).count(),0);
 setThreshold(100);await page.reload();await page.getByRole('button',{name:'Dismiss managed_ai_credits 100% notice'}).waitFor();
 await page.setViewportSize({width:390,height:844});
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
 if(process.env.PRICING_USAGE_SCREENSHOT)await page.screenshot({path:process.env.PRICING_USAGE_SCREENSHOT,fullPage:true});
});
test('checkout is explicit and an uncertain retry keeps the same request identity',async t=>{
 const {page,calls}=await fixture(t);await page.goto(base+'/settings/account/plans?checkout=returned');
 const choose=page.getByRole('article',{name:'Team plan',exact:true}).getByRole('button',{name:'Test Team checkout',exact:true});await choose.waitFor();
 assert.equal(calls.filter(c=>c.method==='POST').length,0);
 await choose.click();await page.getByRole('alert').filter({hasText:/Synthetic uncertain/}).waitFor();
 await choose.click();await page.getByRole('alert').filter({hasText:/Synthetic uncertain/}).waitFor();
 const attempts=calls.filter(c=>c.path==='/account/billing/checkout');assert.equal(attempts.length,2);
 assert.match(attempts[0].body.request_id,/^[a-f0-9]{32}$/);assert.deepEqual(attempts[0].body,attempts[1].body);
 assert.equal(calls.filter(c=>c.method==='POST'&&c.path!=='/account/billing/checkout').length,0);
});
test('current plan follows the saved subscription after checkout returns',async t=>{
 const {page,calls,setPlan}=await fixture(t);
 const currentPlan=plan=>page.getByRole('article',{name:`${plan} plan`,exact:true}).getByText('CURRENT',{exact:true});
 await page.goto(base+'/settings/account/plans?checkout=returned');
 await currentPlan('Free').waitFor();
 assert.equal(await page.locator('.lp-pricing-featured').getAttribute('aria-label'),'Free plan');
 assert.equal(await currentPlan('Team').count(),0);
 setPlan('team');
 await page.reload();
 await currentPlan('Team').waitFor();
 assert.equal(await page.locator('.lp-pricing-featured').getAttribute('aria-label'),'Team plan');
 assert.equal(await currentPlan('Free').count(),0);
 assert.equal(await page.getByRole('button',{name:/coming soon/i}).count(),0);
 assert.equal(calls.filter(c=>c.method==='POST').length,0);
});
test('account pages share button colors and Manage billing shows refunds and opens the portal',async t=>{
 const {page,calls,setPlan}=await fixture(t,{portalAvailable:true,canUpgrade:true,canCancel:true});
 setPlan('team');
 await page.route('https://billing.stripe.com/**',route=>route.fulfill({contentType:'text/html',body:'<h1>Fixture billing portal</h1>'}));
 await page.goto(base+'/settings/account/plans');
 const panel=page.locator('.workspace-plans');
 const team=page.getByRole('article',{name:'Team plan',exact:true});
 const background=locator=>locator.evaluate(el=>getComputedStyle(el).backgroundColor);
 const buttonColors=locator=>locator.evaluate(el=>{
  const style=getComputedStyle(el);
  return [style.backgroundColor,style.color,style.borderTopColor];
 });
 const back=page.getByRole('link',{name:'Back to account'});
 const subscription=page.getByRole('region',{name:'Subscription & usage'});
 const viewPlans=subscription.getByRole('link',{name:'View plans'});
 const manage=subscription.getByRole('link',{name:'Manage billing',exact:true});
 for(const [label,mode,color] of [['Dark','dark','rgb(28, 32, 42)'],['Light','light','rgb(255, 255, 255)']]){
  await page.getByRole('button',{name:'Account and appearance'}).click();
  await page.getByRole('menuitemradio',{name:label,exact:true}).click();
  await page.waitForFunction(theme=>document.documentElement.dataset.workspaceTheme===theme,mode);
  assert.equal(await background(panel),color);
  assert.equal(await background(team),color);
  const primary=await buttonColors(page.getByRole('button',{name:'Review Business upgrade'}));
  const secondary=await buttonColors(back);
  assert.deepEqual(primary,['rgb(105, 69, 182)','rgb(255, 255, 255)','rgb(105, 69, 182)']);
  assert.notDeepEqual(primary,secondary);
  const cancel=await buttonColors(team.getByRole('button',{name:'Cancel subscription'}));
  assert.notEqual(cancel[0],color);
  assert.equal(cancel[1],mode==='dark'?'rgb(255, 153, 167)':'rgb(189, 53, 72)');
  assert.equal(cancel[1],cancel[2]);
  assert.equal(await page.getByRole('link',{name:'Manage billing',exact:true}).count(),0);
  await back.click();
  await page.mouse.move(0,0);
  assert.deepEqual(await buttonColors(manage),primary);
  assert.deepEqual(await buttonColors(viewPlans),primary);
  await viewPlans.click();
 }
 await back.click();
 const settings=page.getByRole('navigation',{name:'Account settings'});
 const detailsLink=settings.getByRole('link',{name:'Account details'});
 const teamLink=settings.getByRole('link',{name:'Team & project access'});
 assert.equal(await detailsLink.getAttribute('aria-current'),'page');
 await teamLink.click();
 await page.getByRole('heading',{name:'Account team'}).waitFor();
 assert.equal(await teamLink.getAttribute('aria-current'),'page');
 await detailsLink.click();
 assert.equal(await page.getByRole('region',{name:'Recent billing refunds'}).count(),0);
 assert.equal(calls.filter(c=>c.path==='/account/billing/refunds').length,0);
 await manage.click();
 const refunds=page.getByRole('region',{name:'Recent billing refunds'});
 await refunds.getByText('$98.30',{exact:true}).waitFor();
 await refunds.getByText('Refunded',{exact:true}).waitFor();
 await refunds.getByText('Stripe test mode. No real money was refunded.').waitFor();
 assert.equal(calls.filter(c=>c.path==='/account/billing/portal').length,0);
 await page.getByRole('button',{name:'Open Stripe billing portal'}).click();
 await page.getByRole('heading',{name:'Fixture billing portal'}).waitFor();
 assert.equal(calls.filter(c=>c.path==='/account/billing/portal'&&c.method==='POST').length,1);
 assert.equal(calls.filter(c=>c.path==='/account/billing/checkout').length,0);
});
test('Team upgrade needs explicit confirmation and stays pending until Business is applied',async t=>{
 const {page,calls,setPlan}=await fixture(t,{canUpgrade:true});
 setPlan('team');
 await page.goto(base+'/settings/account/plans');
 const business=page.getByRole('article',{name:'Business plan',exact:true});
 await business.getByRole('button',{name:'Review Business upgrade'}).click();
 const quote=business.getByRole('region',{name:'Business upgrade quote'});
 await quote.getByText('$50.00 today',{exact:true}).waitFor();
 assert.equal(calls.filter(c=>c.path.endsWith('/confirm')).length,0);
 await quote.getByRole('button',{name:'Confirm Business upgrade'}).click();
 await page.getByRole('status').filter({hasText:'The Business upgrade is pending'}).waitFor();
 assert.equal(calls.find(c=>c.path.endsWith('/confirm')).body.quote_id,'b'.repeat(32));
 await page.getByRole('article',{name:'Team plan',exact:true}).getByText('CURRENT',{exact:true}).waitFor();
 setPlan('business');
 await page.getByRole('button',{name:'Refresh billing status'}).click();
 await page.getByRole('article',{name:'Business plan',exact:true}).getByText('CURRENT',{exact:true}).waitFor();
 assert.equal(await page.locator('.lp-pricing-featured').getAttribute('aria-label'),'Business plan');
});
test('the current paid tile opens cancellation from Plans',async t=>{
 const {page,calls,setPlan}=await fixture(t,{portalAvailable:true,canCancel:true});
 setPlan('business');
 await page.route('https://billing.stripe.com/**',route=>route.fulfill({contentType:'text/html',body:'<h1>Confirm cancellation fixture</h1>'}));
 await page.goto(base+'/settings/account/plans');
 await page.getByText('Test environment. No live payment is collected.').waitFor();
 assert.equal(await page.getByRole('region',{name:'Account billing'}).count(),0);
 assert.equal(await page.getByRole('article',{name:'Enterprise plan',exact:true}).getByRole('button').count(),0);
 await page.getByRole('article',{name:'Business plan',exact:true}).getByRole('button',{name:'Cancel subscription'}).click();
 await page.getByRole('heading',{name:'Confirm cancellation fixture'}).waitFor();
 const attempt=calls.find(c=>c.path==='/account/billing/portal/cancel');
 assert.equal(attempt.method,'POST');
 assert.equal(attempt.body,null);
});
test('the Stripe invoice opens separately and Plans can refresh after payment',async t=>{
 const invoiceUrl='https://invoice.stripe.com/i/test-fixture';
 const {page,calls,setPlan}=await fixture(t,{canUpgrade:true,invoiceUrl});
 setPlan('team');
 await page.context().route('https://invoice.stripe.com/**',route=>route.fulfill({contentType:'text/html',body:'<h1>Fixture paid invoice</h1>'}));
 await page.goto(base+'/settings/account/plans');
 const business=page.getByRole('article',{name:'Business plan',exact:true});
 await business.getByRole('button',{name:'Review Business upgrade'}).click();
 await business.getByRole('button',{name:'Confirm Business upgrade'}).click();
 const link=business.getByRole('link',{name:'Open Stripe invoice (new tab)'});
 await link.waitFor();
 assert.equal(await link.getAttribute('href'),invoiceUrl);
 const [invoice]=await Promise.all([page.waitForEvent('popup'),link.click()]);
 await invoice.getByRole('heading',{name:'Fixture paid invoice'}).waitFor();
 assert.equal(page.url(),base+'/settings/account/plans');
 await invoice.close();
 setPlan('business');
 await page.getByRole('button',{name:'Refresh billing status'}).click();
 await business.getByText('CURRENT',{exact:true}).waitFor();
 assert.equal(calls.filter(c=>c.path.endsWith('/upgrade/confirm')).length,1);
});
test('scheduled cancellation appears in Account Details and disables cancellation on Plans',async t=>{
 const {page,setPlan}=await fixture(t,{portalAvailable:true,canCancel:true,cancelAt:1798666835,renewsAt:1798666835});
 setPlan('business');
 await page.goto(base+'/settings/account');
 const updates=page.getByRole('region',{name:'Plan and usage updates'});
 await updates.getByRole('status').filter({hasText:'Cancellation scheduled for'}).waitFor();
 await page.getByRole('link',{name:'Manage billing'}).waitFor();
 await page.getByText('Business',{exact:true}).waitFor();
 assert.equal(await page.getByRole('status').filter({hasText:'Your monthly subscription renews on'}).count(),0);
 await page.getByRole('link',{name:'View plans'}).click();
 const business=page.getByRole('article',{name:'Business plan',exact:true});
 await business.getByText('CURRENT',{exact:true}).waitFor();
 assert.equal(await business.getByRole('button',{name:'Cancel subscription'}).count(),0);
 assert.equal(await page.getByRole('status').filter({hasText:'Cancellation scheduled for'}).count(),0);
 assert.equal(await page.getByRole('link',{name:'Manage billing'}).count(),0);
});
test('an active monthly plan shows its renewal date under Account Details',async t=>{
 const {page,setPlan}=await fixture(t,{portalAvailable:true,renewsAt:1798666835});
 await page.emulateMedia({colorScheme:'dark'});
 setPlan('team');
 await page.goto(base+'/settings/account');
 await page.getByRole('region',{name:'Plan and usage updates'}).getByRole('status').filter({hasText:'Your monthly subscription renews on'}).waitFor();
 await page.getByText('Team',{exact:true}).waitFor();
});
test('an ended subscription shows the Free plan and a cancellation notice',async t=>{
 const {page}=await fixture(t,{ended:true});
 await page.goto(base+'/settings/account');
 await page.getByRole('status').filter({hasText:'Your paid subscription ended.'}).waitFor();
 await page.getByText('Free',{exact:true}).waitFor();
 assert.equal(await page.getByRole('button',{name:'Cancel subscription'}).count(),0);
});
test('refresh after a rejected quote reports status without submitting another upgrade',async t=>{
 const {page,calls,setPlan}=await fixture(t,{canUpgrade:true,rejectQuote:true});
 setPlan('team');
 await page.goto(base+'/settings/account/plans');
 await page.getByRole('button',{name:'Review Business upgrade'}).click();
 await page.getByRole('alert').filter({hasText:'The upgrade invoice requires billing review.'}).waitFor();
 await page.getByRole('button',{name:'Refresh billing status'}).click();
 await page.getByRole('status').filter({hasText:'No billing request is pending.'}).waitFor();
 assert.deepEqual(calls.filter(call=>call.method==='POST').map(call=>call.path),['/account/billing/upgrade/quote']);
});
test('saved pending checkout resumes its original identity',async t=>{
 const {page,calls}=await fixture(t,{pending:true});await page.goto(base+'/settings/account/plans');
 await page.getByRole('button',{name:'Resume saved checkout'}).click();
 await page.getByRole('alert').filter({hasText:/Synthetic uncertain/}).waitFor();
 assert.equal(calls.find(c=>c.path==='/account/billing/checkout').body.request_id,'a'.repeat(32));
 assert.equal(await page.getByRole('button',{name:'Test Team checkout'}).count(),0);
});
test('ordinary account members have no purchasing controls',async t=>{
 const {page,calls}=await fixture(t,{role:'MEMBER'});await page.goto(base+'/settings/account/plans');
 await page.getByRole('heading',{name:'Team',exact:true}).waitFor();
  await page.waitForFunction(()=>document.querySelector('h2')!==null);
 assert.equal(await page.getByRole('button',{name:/checkout|Manage billing/}).count(),0);
 assert.equal(calls.filter(c=>c.method==='POST').length,0);
});
test('checkout authentication failure is not automatically replayed',async t=>{
 const {page,calls}=await fixture(t,{unauthorizedCheckout:true});await page.goto(base+'/settings/account/plans');
 await page.getByRole('button',{name:'Test Team checkout',exact:true}).click();
 await page.getByRole('alert').filter({hasText:/Synthetic uncertain/}).waitFor();
 assert.equal(calls.filter(c=>c.path==='/account/billing/checkout').length,1);
 assert.equal(calls.filter(c=>c.path==='/auth/refresh').length,0);
});
test('an unexpected hosted-page domain never receives the user',async t=>{
 const {page}=await fixture(t,{unsafeRedirect:true});await page.goto(base+'/settings/account/plans');
 await page.getByRole('button',{name:'Test Team checkout',exact:true}).click();
 await page.getByRole('alert').filter({hasText:'Billing returned an invalid page.'}).waitFor();
 assert.equal(new URL(page.url()).origin,base);
});
