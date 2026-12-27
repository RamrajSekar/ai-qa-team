# Approved execution delivery gates

Updated 2026-11-11, `dev`. User-authorized sequence: finish knowledge/story design,
complete the seven execution tasks, verify, then create a `dev` → `main` PR and
merge after review. **Execution scope is not complete; merge readiness is not claimed.**

BrowserStack is accepted as the first development provider behind a reusable
adapter. This supersedes its earlier deferred status for this assigned work.
Future VM/Sauce adapters must satisfy the same contracts. Direct WebDriver does
not require Selenium. Hosting changes do not bypass security/assertion controls.

| Task | Current state | Completion evidence still needed |
| --- | --- | --- |
| 1. Durable admission | Saved manifests and separately gated durable readiness dispatch implemented | Real Mongo idempotency/slot contention/fresh-process reads passed; normal-login/API-restart verification remains |
| 2. Isolated worker | Separate readiness worker and isolated Robot/HTTPX runner implemented | Real BrowserStack readiness/cancellation exercised; general approved actions/assertions remain tasks 3/4; no legacy consumers |
| 3. General actions | Not implemented/qualified; hybrid change planned | H0/H1 semantic-first contract/capability proof, then trusted actions with bounded visual fallback; see HYBRID_EXECUTION_PLAN.md |
| 4. Independent assertions | Not implemented for general workflows | Every expectation evaluated; reliable contradiction Failed, prerequisite Blocked, ambiguity Needs review; missing assertions cannot pass |
| 5. Credentials/evidence | Encrypted environment storage exists | Runtime-only resolution, no secret propagation, redaction before provider/storage, echo/redirect cases, private evidence/cleanup |
| 6. UI controls | Existing synthetic controls retained; general admission save/cancel added | General Start/status/Cancel/evidence, durable refresh/history and clear lifecycle/verdict |
| 7. Real verification | Not run for the new general flow | Normal dedicated dev login/UI/API/Mongo/isolated runner/browser; success, contradiction, ambiguity, cancellation, interruption, stale approvals, cross-project artifacts |

## Durable admission

### OrangeHRM pilot preview

In development, `FEATURES__AUTOMATION_PREVIEW=true` and `FEATURES__TEST_GENERATION=true`
expose **Test Execution → Preview automation**. The preview reads the current approved
test-case version and the saved project environment. This first slice supports the
exact OrangeHRM demo login URL. It proposes mappings for sign-in actions and checks,
and flags other steps for review. Previewing reads no environment credentials,
makes no model calls, and creates no run admission.

Use the separate readiness command from `visual-runner` with the pinned runner
dependencies. It opens and closes a blank browser session without using the
environment URL or application login.

```powershell
python browser_readiness.py local --chrome <path-to-chrome> --driver <path-to-chromedriver>
python browser_readiness.py browserstack
```

Local readiness uses Windows and a matching Chrome for Testing/ChromeDriver pair.
BrowserStack readiness uses the development provider's `BROWSERSTACK_USERNAME` and
`BROWSERSTACK_ACCESS_KEY` from the process environment. The command exits successfully
only when readiness and cleanup are both confirmed.

Pilot verification: one Windows check with Chrome for Testing and ChromeDriver
`159.0.8154.59` confirmed blank-page readiness and cleanup. Earlier attempts lost
the browser session or hit a temporary profile lock, so this is a smoke check.
Live BrowserStack readiness still requires development provider credentials.

### OrangeHRM sign-in run

The default-off `FEATURES__ORANGEHRM_AUTOMATION=true` switch adds **Run automation**
to the preview in development. Start the API and the separately launched
`python -m app.workers.orangehrm_automation_worker` with the same development
configuration and Mongo database. The API can queue runs and show persisted
results while the worker owns the browser. A project admin chooses the approved
case, environment credential role, and Local Chrome or BrowserStack.

For this version, an approved case can use “Open the OrangeHRM login page” with
expected “The login form is visible,” then “Sign in with the selected environment
role” with expected “The dashboard loads.” The second step also works by itself.
The compiler rejects extra actions, unsupported assertions, and cleanup steps.
The start request and worker bind the exact approved version and environment
revision. A runtime case uses a fixed login form, verifies the form target before
input or submit, and checks the dashboard URL and heading separately. This is
an explicit, versioned targeting policy for this pilot only. It uses trusted,
fixed WebDriver queries and implements no model-generated selectors or scripts.
Existing visual, readiness, and manual contracts retain their separate routes.

Local Chrome runs on the machine hosting the development worker. Set
`VISUAL_RUNNER_PYTHON`, `VISUAL_RUNNER_CHROME`, and `VISUAL_RUNNER_DRIVER` to the
isolated interpreter and compatible Windows Chrome pair. The worker-owned proxy
allows only TLS connections to public IP addresses for the exact demo host.
BrowserStack also requires `BROWSERSTACK_USERNAME`, `BROWSERSTACK_ACCESS_KEY`, and
`ORANGEHRM_BROWSERSTACK_PROXY` for an operator-controlled HTTP CONNECT proxy that
enforces the same allowlist. Prove the hosted browser obeys that proxy and check
its retained logs with synthetic values before configuring the proxy for shared
development. The runtime disables browser recordings and requests credential
command masking. AIQA stores only status codes for the two checks.

Runs are explicit and never automatically resubmit. Review interrupted
sessions and confirm browser cleanup before freeing a held slot. BrowserStack
uses the existing shared development capacity slot. The pilot uses one local
slot and one hosted slot. These are development limits.

Verification covered the live public login form and cleanup in Local Chrome
without entering a username or password. The sign-in outcome, dashboard
assertion, proxy denies, and UI provider selection were exercised with test
doubles. A live credentialed run on either provider remains unverified.

### Project Test Execution

In the pilot deployment, set `FEATURES__PROJECT_AUTOMATION=true` alongside
`FEATURES__TEST_GENERATION` and `FEATURES__MANUAL_TEST_RESULTS` on the API and
worker. Keep the actual deployment's `APP_ENV`. In **Create Test Execution**,
select **Manual** or **Automated**.
Automated executions pin the saved environment URL and revision, selected
credential role, browser, and approved versions of up to ten cases. Start the
run from its detail page. **Change mode** is available before an execution is
queued or a result or snapshot is saved.

Start `python -m app.workers.project_execution_worker` from the API directory
on the designated worker machine using the same deployment's MongoDB and
signing and encryption keys. Local Chrome uses the matched browser and driver
on that machine and a restricted HTTPS proxy. A local run can queue before the
worker connects. The hosted UI does not start a native worker on the tester's
computer. Project BrowserStack automation uses a per-run BrowserStack Local
tunnel on the Windows worker. It applies the same HTTPS guard as Local Chrome,
with the hostname taken from the pinned environment. Provision the trusted
BrowserStack Local binary on the worker via `BROWSERSTACK_LOCAL_BINARY` and
configure its BrowserStack credentials. Keep
`PROJECT_AUTOMATION_BROWSERSTACK_ENABLED` false until that worker verifies that
the hosted browser can reach the saved host through the guard, a second public
host is blocked, and both the browser session and tunnel close. Then enable
the setting on both the API and the worker. The fixed OrangeHRM development
pilot has its own configuration.

The browser contract supports public HTTPS environment URLs, opening the
saved URL, signing in through a single same-origin POST form using a saved
role, clicking an explicitly named control, and checking a login form, exact
title, or exact visible heading. For example, “Open the environment URL”
can expect “The login form is visible,” and “Click "Continue"” can expect
“"Review" heading is visible.” Unsupported actions, cleanup, or expectations
are marked **Needs review** before running. Each case gets its own browser
session. The development worker processes eligible cases one at a time
and reports step results in the same execution. Uncertain actions are never
replayed.

The credential-free Local Chrome smoke used the saved public OrangeHRM login
URL, verified the login form, and confirmed browser cleanup. Live gated
BrowserStack execution and real sign-in credentials were not used for this
verification.

### Existing workflow admission

The preview stays `execution_ready=false` and keeps restrictive
`salesforce-sandbox-preparation-v1` URL validation. General authoring is app-neutral;
target expansion and network enforcement remain separate gates. An onboarding URL
alone does not authorize network access.

`POST /projects/{project_id}/visual-specifications/cases/{testcase_id}/{version_id}/runs`
accepts environment/role, exact preview digest and a 32-hex idempotency key.
Requires `reusable_workflows`, `approved_visual_run_admission`, development mode
and membership. UI label: **Save immutable run admission (no execution)**.

`approved_workflow_runs` has a deterministic unique `_id` derived from
project/requester/key. Matching retries return the original; conflicting key reuse
rejects. New admission checks current specification, knowledge/analysis, expanded
workflow versions, sources and environment. Historical manifests remain immutable
after changes; future dispatch must revalidate immediately before launch.

Manifest purpose `approved-workflow-run-v1`, runtime contract
`robot-visual-workflow-v1`, adapter `browserstack-direct-webdriver-v1`. Pins include
approved spec/digest, source digest, knowledge/digest/analysis when enabled, exact
workflow versions/digests, environment revision/digest, URL, role and credential
identity. No raw environment, username/password/token/ciphertext or filesystem path.
Prior preview digest and a distinct keyed manifest digest are retained.

Lifecycle/verdict are outside the manifest. Initial state `prepared`, reason
`GENERAL_WORKER_NOT_ENABLED`, `execution_ready=false`. Membership-scoped
`GET .../visual-specifications/runs/{run_id}` inspects it; `POST .../runs/{run_id}/cancel`
cancels prepared admission without editing the manifest. No capacity is reserved,
browser launched, queue consumed or synthetic/legacy run reinterpreted.

## Worker/security prerequisites

The proposed [hybrid execution plan](HYBRID_EXECUTION_PLAN.md) now defines the
recommended next targeting work. This planning update changes no runtime behavior.
It explicitly addresses the earlier DOM prohibition at H0 instead of silently
adding semantic/selector execution. The security and independent-assertion gates
below continue to apply to every targeting strategy.

Current bounded worker implementation, commands, measured failures/fixes and
verification distinctions are in [WORKFLOW_WORKER.md](WORKFLOW_WORKER.md). Its only
operation is browser readiness on `about:blank`; it does not execute the selected
URL or approved case actions. A ready browser leaves the case verdict Blocked.

Separate API admission, durable worker supervision and isolated runner. Atomically
claim/revalidate access and approvals, resolve scoped runtime references, launch
only configured executables in the isolated dependency graph. Robot exposes fixed
trusted keywords; no generated code, arbitrary keywords, selectors or JavaScript.
Use versioned browser/proposal interfaces, bounded model/action/time budgets,
checkpoints, conservative assertions and no replay after uncertain submit/timeouts.

Before non-synthetic execution approve a dedicated development target and allowed
origins/redirects/subresources. Demonstrate provider-side egress/DNS enforcement;
initial URL validation or checking redirects after navigation is insufficient.
Block metadata/internal/local access. Withhold credentialed screenshots/provider
calls until redaction is verified across typing, errors, redirects and echoed data.
A password field alone is not evidence protection. Keep required sanitized
assertion/failure evidence private and authorized; temporary observations may expire.

## Verification/merge gate

Nine specification/admission tests cover exact pins, idempotency, stale/conflicting
input rejection, access, disabled flags and cancelled-manifest preservation using
doubles. No general worker/browser is exercised. Development Mongo/Redis pings
passed; real writes/restarts and normal-login integration remain unverified.

A dedicated development account/project/environment and permission for synthetic
screenshots at the configured providers were requested. Do not substitute forged
sessions or intercepted fixtures. Record first attempts, verdict/assertion details,
usage/latency, cleanup and failures. The user subsequently authorized a checkpoint commit and PR before tasks 1–7
are complete. That PR must describe unfinished execution work; merging still
requires the applicable verification/review gate. An author cannot approve their
own GitHub PR; required independent review must not be bypassed. PR #1 is now
merged. The user separately authorized committing, creating a PR and merging the
bounded worker/readiness continuation. General execution remains incomplete.
