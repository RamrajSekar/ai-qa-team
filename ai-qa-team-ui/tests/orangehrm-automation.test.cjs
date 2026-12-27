const assert = require("node:assert/strict");
const { test } = require("node:test");
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || "playwright");

const base = process.env.FEATURE_UI_URL || "http://127.0.0.1:3123";
const version = "a".repeat(32);

test("can choose BrowserStack and see the independent dashboard verdict", async () => {
  const browser = await chromium.launch({ channel: "msedge", headless: true });
  try {
    const context = await browser.newContext();
    await context.addCookies([{ name: "access_token", value: "fixture", url: base }]);
    let latest = null;
    let submitted;
    await context.route("http://feature-api.test/**", async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      const headers = {
        "access-control-allow-origin": base,
        "access-control-allow-credentials": "true",
        "access-control-allow-headers": "content-type",
        "access-control-allow-methods": "GET,POST,OPTIONS",
      };
      if (req.method() === "OPTIONS") return route.fulfill({ headers, status: 204 });
      let json = [];
      if (path === "/features") json = { automation_preview: true, orangehrm_automation: true, test_generation: true };
      if (path === "/auth/me") json = { user: {
        email: "fixture@example.test", name: "Tester", onboarding: { onboarding_status: "completed" },
        subscription: { usage: {}, limits: {} },
      } };
      if (path === "/testcases/project-list") json = [{ testcase_id: "TC1", title: "OrangeHRM sign in", approved_version_id: version }];
      if (path.endsWith("/automation-preview/environments")) json = [{ env_id: "ENV1", env_type: "qa" }];
      if (path.endsWith("/automation-preview/environments/ENV1/roles")) json = ["QA"];
      if (path.endsWith("/cases/TC1/automation-preview")) json = {
        title: "OrangeHRM sign in", version_id: version, environment_revision: 3,
        target_url: "https://opensource-demo.orangehrmlive.com/web/index.php/auth/login",
        steps: [{ action: "Sign in", expected: "The dashboard loads",
          proposed_actions: ["Click Login"], proposed_check: "Dashboard heading is visible" }],
        additional_expectations: [],
      };
      if (path.endsWith("/cases/TC1/automation-runs")) {
        if (req.method() === "POST") {
          submitted = req.postDataJSON();
          json = { run_id: "a".repeat(64), browser: submitted.browser, state: "queued", verdict: null };
          latest = { ...json, state: "completed", verdict: "failed", checks: { sign_in: "passed", dashboard: "failed" } };
        } else {
          json = latest;
        }
      }
      return route.fulfill({ headers, json });
    });
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    await page.goto(base + "/projects/P1/test-execution");
    await page.getByText("Preview automation", { exact: true }).click();
    await page.getByLabel("Approved test case").selectOption("TC1");
    await page.getByLabel("Test environment").selectOption("ENV1");
    await page.getByRole("button", { name: "Show preview" }).click();
    const browserChoice = page.getByLabel("Browser", { exact: true });
    assert.equal(await browserChoice.inputValue(), "local");
    await browserChoice.selectOption("browserstack");
    await page.getByLabel("Environment role").selectOption("QA");
    await page.getByRole("button", { name: "Run automation" }).click();
    const result = page.getByLabel("Latest automation result");
    await result.getByText("BrowserStack · Failed", { exact: true }).waitFor();
    assert.deepEqual(await result.locator("dd").allTextContents(), ["Passed", "Failed"]);
    assert.equal(submitted.browser, "browserstack");
    assert.equal(submitted.role, "QA");
    assert.equal(submitted.environment_revision, 3);
    assert.deepEqual(Object.keys(submitted).sort(),
      ["browser", "environment_id", "environment_revision", "idempotency_key", "role", "version_id"]);
  } finally {
    await browser.close();
  }
});
