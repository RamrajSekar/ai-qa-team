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

## Environment Setup execution options

Enable `PROJECT_AUTOMATION_BYO=true` on the API test deployment to qualify
these options. Keep the existing automation flags enabled.

- **Managed BrowserStack** uses the workflow's configured provider account.
- **Bring Your Own BrowserStack** uses an encrypted account connection created
  by an account owner or admin with access to the project. In Environment Setup,
  open **Execution**, choose **Bring Your Own BrowserStack**, enter the provider
  username and access key, click **Connect BrowserStack**, and save the
  environment. The option uses the same hosted workflow. The connection
  is shared within the account, separate from application logins. Replacing or
  disconnecting it blocks existing manifests that pin the old connection.
- **Bring Your Own Device** uses a paired Windows computer or VM. From the
  saved environment's **Execution** tab, generate and copy a pairing token.
  Run the device worker in an interactive Windows session using Python 3.12,
  the isolated runner requirements and a matched Chrome for Testing and
  ChromeDriver installation. Enter the token at its hidden prompt.

```powershell
Set-Location visual-runner
python -m project_device_worker --api <api-base-url> --project <project-id> --environment <environment-id> --chrome <chrome.exe> --driver <chromedriver.exe>
```

Once Device status is online, the same project admin who paired it can
select **Bring Your Own Device** in Test Execution. The device credential is
valid for up to 30 days or until revoked. The single paired device is scoped to
its project and environment and uses no database credentials. Keep the worker
open for runs. This pilot has no installer or automatic startup.

Qualify both paths with one approved case each before rollout. Use a separate
BrowserStack test account, confirm it owns the remote session, and verify that
replacing its connection blocks a queued run. Verify device launch and cleanup
on interactive Windows, then check that revocation cuts off access and that an
offline device cannot start runs. Customer-owned BrowserStack and the paired
device are each limited to one approved case per execution during the pilot.
