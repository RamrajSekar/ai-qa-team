"""Direct WebDriver execution for the project-browser-v1 approved action contract."""
import io
import json
import re
import ssl
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from time import monotonic
from urllib.parse import quote, urljoin, urlsplit

import httpx

from robot.api import TestSuite
from robot.api.deco import keyword, library

from lab.webdriver import DirectWebDriver
from browserstack_tunnel import BrowserStackTunnel
from orangehrm_pilot import DASHBOARD, ELEMENT_KEY, LOGIN, OrangeHRMProxy, PilotProxy, element, until
from workflow_preflight import BrowserStackAdapter, emit


CONTEXT = None
SIGN_IN_CHECK_SECONDS = 15
SNAPSHOT_START_LIMIT_SECONDS = 40
MAX_SNAPSHOT_BASE64 = 32_768


class SignInSubmitUnconfirmed(RuntimeError):
    pass


class ProjectHostedChrome(BrowserStackAdapter):
    def __init__(self, credentials, tunnel_id, proxy):
        client = httpx.Client(base_url="https://hub-cloud.browserstack.com/wd/hub/",
            auth=(credentials["username"], credentials["access_key"]), verify=ssl.create_default_context(),
            timeout=httpx.Timeout(5, read=10), trust_env=False)
        super().__init__(None, lambda identity: emit({"event": "session", "id": identity}), client)
        self.tunnel_id = tunnel_id
        self.proxy = proxy

    def capabilities(self):
        result = super().capabilities()
        result["bstack:options"].update(
            local=True, localIdentifier=self.tunnel_id, sessionName="Project browser execution",
            video=False, debug=False, seleniumLogs=False, consoleLogs="disable", networkLogs=False,
            telemetryLogs=False, maskCommands="screenshot, setValues, getValues, setCookies, getCookies",
        )
        result["goog:chromeOptions"] = {"args": ["--disable-quic", "--disable-background-networking"]}
        return result

    def command(self, method, suffix, body=None):
        if self.session is None:
            raise RuntimeError("BrowserStack session is unavailable")
        result = self.call(method, f"session/{self.session}/{suffix}", body)
        if method == "POST" and suffix == "url" and not self.proxy.target_connected:
            raise RuntimeError("BrowserStack navigation did not use the restricted route")
        return result


class BrowserCase:
    def __init__(self, browser, payload, outcomes, step_reasons):
        self.browser = browser
        self.url = payload["url"]
        self.host = payload["host"]
        self.payload = payload
        self.outcomes = outcomes
        self.step_reasons = step_reasons

    def same_origin(self, url):
        actual = urlsplit(url)
        return actual.scheme == "https" and actual.netloc == self.host

    def origin_check(self):
        if not self.same_origin(self.browser.command("GET", "url")):
            raise RuntimeError("Unexpected application origin")

    def open(self):
        self.browser.command("POST", "url", {"url": self.url})
        self.origin_check()

    def named(self, query, label, *, clickable=False):
        matches = []
        elements = self.browser.command("POST", "elements", {"using": "css selector", "value": query})
        if len(elements) > 120:
            return None
        for candidate in elements:
            path = "element/" + quote(candidate[ELEMENT_KEY], safe="")
            prop = "computedlabel" if clickable else "text"
            if (self.browser.command("GET", f"{path}/{prop}").strip() == label
                    and self.browser.command("GET", f"{path}/displayed")):
                matches.append(path)
                if len(matches) > 1:
                    return None
        return matches[0] if matches else None

    def sign_in(self):
        browser = self.browser
        credentials = self.payload.get("credentials")
        if not credentials:
            raise RuntimeError("Missing approved role")

        def safe_form():
            self.origin_check()
            form = element(browser, "form")
            current = browser.command("GET", "url")
            if (not form or not self.same_origin(urljoin(current, browser.command("GET", form + "/attribute/action") or current))
                    or (browser.command("GET", form + "/attribute/method") or "").lower() != "post"):
                return None
            return form

        if not until(safe_form):
            raise RuntimeError("Approved form unavailable")
        controls = [element(browser, target) for target in (
            "form input[autocomplete='username'], form input[name='username'], form input[type='email']",
            "form input[type='password']", "form button[type='submit'], form input[type='submit']",
        )]
        if not all(controls):
            raise RuntimeError("Login controls are ambiguous or unavailable")
        for control, field in zip(controls[:2], ("username", "password")):
            if not safe_form() or not browser.command("GET", control + "/enabled"):
                raise RuntimeError("Approved form changed")
            browser.command("POST", control + "/value", {"text": credentials[field]})
        if (not safe_form() or not browser.command("GET", controls[2] + "/enabled")
                or browser.command("GET", controls[2] + "/attribute/formaction")
                or browser.command("GET", controls[2] + "/attribute/formmethod")):
            raise RuntimeError("Approved submit control changed")
        try:
            browser.command("POST", controls[2] + "/click", {})
        except Exception:
            raise SignInSubmitUnconfirmed() from None

    def observe(self, rule):
        self.origin_check()
        if rule["kind"] == "title":
            return self.browser.command("GET", "title") == rule["value"]
        if rule["kind"] == "heading":
            return bool(self.named("h1,h2,h3,h4,h5,h6,[role='heading']", rule["value"]))
        if rule["kind"] == "login_form":
            return bool(element(self.browser, "form input[type='password']"))
        raise ValueError("Unknown browser assertion")

    def check(self, rule):
        if until(lambda: self.observe(rule)):
            return "passed"
        # A missing/ambiguous element is inconclusive. A readable contradictory title is a failure.
        return "failed" if rule["kind"] == "title" and self.browser.command("GET", "title") else "needs_review"

    def sign_in_and_check(self, index, rule):
        identity = f"step:{index}"
        try:
            self.sign_in()
        except SignInSubmitUnconfirmed:
            outcome, reason = "needs_review", "sign_in_submit_unconfirmed"
        except Exception:
            outcome, reason = "needs_review", "sign_in_before_submit"
        else:
            def observe_outcome():
                if self.observe(rule):
                    return "passed"
                if self.url == LOGIN and self.browser.command("GET", "url") == LOGIN:
                    alert = element(self.browser, ".oxd-alert-content-text")
                    if alert and self.browser.command("GET", alert + "/text").strip() == "Invalid credentials":
                        return "failed"
                return None

            try:
                outcome = until(observe_outcome, seconds=SIGN_IN_CHECK_SECONDS)
            except Exception:
                outcome, reason = "needs_review", "sign_in_check_unavailable"
            else:
                if outcome == "passed":
                    self.outcomes[identity] = outcome
                    return
                if outcome == "failed":
                    reason = "sign_in_rejected"
                else:
                    outcome = "needs_review"
                    reason = "dashboard_timeout" if rule == {"kind": "heading", "value": "Dashboard"} else "sign_in_check_timeout"

        self.outcomes[identity] = outcome
        self.step_reasons[identity] = reason
        raise RuntimeError("Approved sign-in could not be verified")

    def step(self, index):
        operation = self.payload["plan"]["steps"][index]["action"]
        kind = operation["kind"]
        if index == 0 or kind == "open":
            self.open()
        if kind == "sign_in":
            self.sign_in_and_check(index, self.payload["plan"]["steps"][index]["check"])
            return
        elif kind == "click":
            self.origin_check()
            control = until(lambda: self.named("button,a,input[type='submit'],[role='button']", operation["value"], clickable=True))
            if not control or not self.browser.command("GET", control + "/enabled"):
                self.outcomes[f"step:{index}"] = "blocked"
                raise RuntimeError("Approved target unavailable")
            self.origin_check()
            self.browser.command("POST", control + "/click", {})
        elif kind != "open":
            raise ValueError("Unknown browser action")
        self.assert_result("step", index, self.payload["plan"]["steps"][index]["check"])

    def assert_result(self, prefix, index, rule):
        identity = f"{prefix}:{index}"
        self.outcomes[identity] = self.check(rule)
        if self.outcomes[identity] != "passed":
            raise RuntimeError("Approved browser assertion did not pass")


@library(auto_keywords=False)
class ProjectBrowserLibrary:
    @keyword("Perform approved browser step")
    def approved_step(self, index: int):
        CONTEXT.step(index)

    @keyword("Check additional approved expectation")
    def extra(self, index: int):
        CONTEXT.assert_result("assertion", index, CONTEXT.payload["plan"]["assertions"][index])


def execute(browser, payload, outcomes, step_reasons=None):
    global CONTEXT
    CONTEXT = BrowserCase(browser, payload, outcomes, {} if step_reasons is None else step_reasons)
    sys.modules["project_browser"] = sys.modules[__name__]
    suite = TestSuite("Approved project test case")
    suite.resource.imports.library("project_browser.ProjectBrowserLibrary")
    case = suite.tests.create("Approved browser procedure")
    for index in range(len(payload["plan"]["steps"])):
        case.body.create_keyword("Perform approved browser step", args=[str(index)])
    for index in range(len(payload["plan"]["assertions"])):
        case.body.create_keyword("Check additional approved expectation", args=[str(index)])
    try:
        suite.run(output=None, log=None, report=None, console="none", stdout=io.StringIO(), stderr=io.StringIO())
    finally:
        CONTEXT = None


def failure_snapshot(browser, payload, outcomes):
    if payload.get("capture_failure_snapshot") is not True or payload["browser"] != "local" or payload["url"] != LOGIN:
        return None
    failure = next((key for key, result in outcomes.items() if key.startswith("step:") and result == "failed"), None)
    if not failure or payload["plan"]["steps"][int(failure.split(":")[1])]["action"]["kind"] == "sign_in":
        return None
    try:
        if browser.command("GET", "url") != DASHBOARD:
            return None
        credential_fields = browser.command("POST", "elements", {
            "using": "css selector",
            "value": "input[type='password'],input[autocomplete='username'],input[name='username']",
        })
        if credential_fields != []:
            return None
        heading = element(browser, ".oxd-topbar-header-breadcrumb h6")
        if not heading or browser.command("GET", heading + "/text").strip() != "Dashboard":
            return None
        # Keep only the approved static heading. No full-viewport pixels leave the browser.
        image = browser.command("GET", heading + "/screenshot")
        if (isinstance(image, str) and 0 < len(image) <= MAX_SNAPSHOT_BASE64
                and browser.command("GET", "url") == DASHBOARD):
            return {"step": failure, "png": image}
    except Exception:
        pass
    return None


def main():
    started = monotonic()
    outcomes = {}
    step_reasons = {}
    snapshot = None
    cleanup = False
    try:
        raw = sys.stdin.buffer.readline(60001)
        if len(raw) > 60000:
            raise ValueError("Invalid browser payload size")
        payload = json.loads(raw)
        if payload["operation"] != "project-browser-v1" or not re.fullmatch(r"[a-z0-9][a-z0-9.-]+\.[a-z]{2,63}", payload["host"]):
            raise ValueError("Invalid browser operation")
        expected = urlsplit(payload["url"])
        if expected.scheme != "https" or expected.netloc != payload["host"] or expected.query or expected.fragment:
            raise ValueError("Invalid browser destination")
        for prefix, field in (("step", "steps"), ("assertion", "assertions")):
            outcomes.update({f"{prefix}:{index}": "not_run" for index in range(len(payload["plan"][field]))})
        if payload["browser"] == "browserstack":
            cleanup = True
            provider = payload["provider"]
            with PilotProxy(("127.0.0.1", 0), OrangeHRMProxy) as proxy, TemporaryDirectory() as workspace:
                proxy.allowed_host = payload["host"]
                threading.Thread(target=proxy.serve_forever, daemon=True).start()
                try:
                    with BrowserStackTunnel(provider["tunnel_binary"], provider["access_key"],
                                            proxy.server_address[1], Path(workspace)) as tunnel_id:
                        browser = ProjectHostedChrome(provider, tunnel_id, proxy)
                        try:
                            browser.open()
                            execute(browser, payload, outcomes, step_reasons)
                        finally:
                            browser.close()
                            cleanup = browser.cleanup_confirmed
                finally:
                    proxy.shutdown()
        elif payload["browser"] == "local":
            metrics = {}
            with PilotProxy(("127.0.0.1", 0), OrangeHRMProxy) as proxy, TemporaryDirectory() as workspace:
                proxy.allowed_host = payload["host"]
                threading.Thread(target=proxy.serve_forever, daemon=True).start()
                try:
                    browser = DirectWebDriver(payload["chrome"], payload["driver"],
                        f"http://127.0.0.1:{proxy.server_address[1]}", payload.get("headed") is True, Path(workspace),
                        lambda: None, telemetry=metrics.update, verbose=False)
                    try:
                        if payload.get("report_local_session"):
                            emit({"event": "session", "id": browser.session})
                        execute(browser, payload, outcomes, step_reasons)
                        if monotonic() - started < SNAPSHOT_START_LIMIT_SECONDS:
                            snapshot = failure_snapshot(browser, payload, outcomes)
                    finally:
                        browser.close()
                finally:
                    proxy.shutdown()
            cleanup = metrics.get("cleanup") == "driver_exited_job_closed"
    except BaseException:
        pass  # Never publish command payloads, credential values, or provider error strings.
    if not any(outcome in {"failed", "blocked", "needs_review"} for outcome in outcomes.values()):
        for identity, outcome in outcomes.items():
            if outcome == "not_run":
                outcomes[identity] = "needs_review"
                break
    emit({"event": "result", "checks": outcomes, "cleanup": cleanup, "step_reasons": step_reasons, "snapshot": snapshot})


if __name__ == "__main__":
    main()
