# GitHub-hosted BrowserStack internal pilot

The internal pilot supports one approved case per execution in one configured
project. BrowserStack Local and the browser run on a fresh Windows Actions VM.
The launch is initiated by an authorized Test Execution admin. The worker uses
GitHub OIDC plus the exact dispatched run ID to claim the approved case and
submit checks. GitHub needs the two existing managed BrowserStack secrets.
The database, signing key and encryption key stay with the API.

## Configure the pilot

1. Install a private GitHub App on the AI QA Team repository only, with
   repository Actions read/write access. Configure the API with
   `GITHUB_BROWSERSTACK_APP_ID`, `GITHUB_BROWSERSTACK_INSTALLATION_ID`,
   `GITHUB_BROWSERSTACK_REPOSITORY_ID`, and the PEM
   `GITHUB_BROWSERSTACK_PRIVATE_KEY` as a deployment secret.
2. Set `GITHUB_BROWSERSTACK_PROJECT` to the one internal project ID. Set
   `GITHUB_BROWSERSTACK_REF` to `dev` for the test deployment. Set the repository
   Actions variable `AIQA_HOSTED_WORKER_API_URL` to that deployment's HTTPS API
   base URL, accessible to Actions. Keep test and production routing separate.
3. Set `GITHUB_BROWSERSTACK=true` and
   `PROJECT_AUTOMATION_BROWSERSTACK_ENABLED=true` on that API deployment along
   with the existing project automation, manual results and test generation
   flags. Verify the hosted workflow exists at the configured ref and that
   the run dispatch response returns the workflow run ID.
4. From Test Execution, run one approved case using BrowserStack. Verify the
   browser opens the saved environment, assertions appear in Test Execution,
   and both the browser and tunnel close. Check a cancelled run separately
   before widening access.

The GitHub job obtains only the credentials for its claimed case. A dispatch
without a confirmed GitHub run ID cannot be claimed. A missed claim or expired
lease appears on the execution detail when it refreshes. A worker interruption
does not replay the case. If browser cleanup is unknown, reconcile the session
before releasing capacity, using the existing project worker reconciliation
command with access to the same deployment and managed BrowserStack account.

Customer-owned BrowserStack accounts can later use account-admin-managed
connections, selected by reference in Project Environment Setup. Provider
credentials should be stored separately from the environment's application
login. Existing internal runs use the managed provider.
