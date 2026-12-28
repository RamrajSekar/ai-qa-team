# Common project automation actions

`project-actions-v2` is an opt-in vocabulary for approved project test
cases. The same instructions and expected results remain readable for manual
execution. The browser adapter uses direct W3C WebDriver and fixed semantic
target queries. The vocabulary does not depend on a specific application.

Enable `FEATURES__PROJECT_ACTION_LIBRARY=true` in the API and worker for the
configured rollout. Existing executions keep their original compiled plans.
New executions pin the library version when a step or check uses it. Cases
using only the original action rules keep the original plan format. The worker
rebuilds the plan from the exact approval before using it. The option does not
reinterpret existing visual approvals.

| Approved instruction | Example expected result |
| --- | --- |
| `Open "/orders"` | `View "/orders" is open` |
| `Activate "Save"` | `Text "Saved" is visible` |
| `Enter data "Sample name" in "Name"` | `Field "Name" has data "Sample name"` |
| `Select "Standard" in "Plan"` | `Option "Standard" is selected in "Plan"` |
| `Set toggle "Send notice" on` | `Toggle "Send notice" is on` |
| `Press Tab in "Name"` | `Control "Save" is enabled` |
| `Scroll down` | `Text "Details" is visible` |
| `Wait until Text "Loading" is no longer visible` | `Control "Save" is enabled` |

Put synthetic input values in the approved test case's public test data and
refer to them by name. Use the existing environment-role sign-in for
credentials. Generic field actions cover ordinary labeled native inputs.
Select covers native single-select controls, and toggle covers native
checkboxes. Scroll is one bounded viewport wheel action. Keys are limited
to Enter, Escape, Tab, and arrow keys on a named editable field. View paths
must be relative to the saved HTTPS origin. A wait does not replace the step's
independent expected result.

An ambiguous or unavailable action target stops execution. Unknown
observations cannot pass. Unsupported instructions remain available
for manual execution. Custom select widgets, arbitrary JavaScript,
user-supplied selectors, frame switching and shadow-root traversal are
outside this adapter. The runner does not retry an uncertain action.

For local debugging, enable **Headed** and **Keep browser open after run** in
the project environment, then create an automated execution using Local Chrome.
Only the final case's browser stays open. Close it from Test Execution, close
its last window on the worker's desktop, or wait for the 60-second inspection
window to expire. The run finishes after cleanup. BrowserStack, paired devices
and headless Local Chrome use their regular cleanup.

Use the BrowserStack synthetic probe's `portable_actions` input for a
single-session capability check against an embedded fixture. It covers
all eight common action types and the ambiguous-target stop. The fixture
does not connect to an application or use saved project credentials.
Before enabling the flag on a shared deployment, qualify the exact deployed
worker with an approved case and confirm the existing origin guard and
cleanup behavior.
