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
- **AIQA Worker** uses a paired Windows computer or VM. From the saved
  environment's **Execution** tab, select **Connect worker → Copy worker setup**.
  Extract the Windows package and open **Install AIQA Worker**. Keep the
  **Setup files** folder beside it. Paste the setup in the setup window and
  click **Install and connect**. After **Refresh worker status** shows Online,
  select **AIQA Worker** in Test Execution and start the run from the portal.

The package installs per Windows user with its own Python dependencies. Setup
prefers installed Chrome and caches a ChromeDriver for its build. It downloads the
checksum-pinned Chrome for Testing pair when installed Chrome cannot be matched.
The worker selects the browser and driver again at startup. Restart it after a
Chrome build update. Each run uses a fresh browser profile.
Pairing uses the signed-in project
administrator's scoped device credential. Windows DPAPI protects the credential
at rest under that user. An interactive scheduled task starts the worker after
Windows sign-in. The desktop worker polls the portal over HTTPS and does not
need database, Redis, BrowserStack or environment encryption master keys.

For an engineer-managed installation, the existing CLI remains available:

```powershell
Set-Location visual-runner
python -m project_device_worker --api <api-base-url> --project <project-id> --environment <environment-id> --chrome <chrome.exe> --driver <chromedriver.exe>
```

The same project administrator who paired the device dispatches executions.
The same installer works with production, preview and dev. **Copy worker setup**
includes the API address used by that portal. Open **AIQA Worker** from the
Windows Start menu to select a paired environment, start its worker, or choose
**Connect environment** to add another connection. Each connection has its own
protected credential and logon task. Connect through HTTPS, or HTTP on
loopback for local API development.

The matching API deployment must enable its existing BYO execution setting.
Preview APIs protected by a browser-only sign-in gate need a worker-accessible
API endpoint. The worker uses its AIQA pairing credential and does not reuse
Vercel browser sessions.

Active devices
renew their 30-day credential while the pairing owner remains a project
administrator. A device offline past expiry must be paired again. Use
**Disconnect worker** in the portal to revoke the credential. To pair again
after revocation, use **Connect environment** once the old worker for that
environment stops.

The **Package AIQA Worker for Windows** GitHub workflow builds a ZIP and
SHA-256 checksum. The portal serves the pilot ZIP and checksum under
`/downloads/`, and **Download Windows worker** links to the ZIP by default.
`NEXT_PUBLIC_AIQA_WORKER_DOWNLOAD_URL` can point to a different HTTPS package.
The pilot ZIP is unsigned. Signing, automated updates and live account-to-portal
qualification remain production rollout work.

Qualify both paths with one approved case each before rollout. Use a separate
BrowserStack test account, confirm it owns the remote session, and verify that
replacing its connection blocks a queued run. Verify device launch and cleanup
on interactive Windows, then check that revocation cuts off access and that an
offline device cannot start runs. Customer-owned BrowserStack and the paired
device are each limited to one approved case per execution during the pilot.
