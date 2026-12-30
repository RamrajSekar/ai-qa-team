"""Direct WebDriver execution for the project-browser-v1 approved action contract."""
import io
import json
import os
import re
import ssl
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from time import monotonic
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx

from robot.api import TestSuite
from robot.api.deco import keyword, library

from lab.webdriver import DirectWebDriver, StaleElementReference
from browserstack_tunnel import BrowserStackTunnel
from orangehrm_pilot import DASHBOARD, ELEMENT_KEY, LOGIN, OrangeHRMProxy, PilotProxy, element, until
import project_dropdown
from project_table import observe_table
from workflow_preflight import BrowserStackAdapter, emit


CONTEXT = None
SIGN_IN_CHECK_SECONDS = 15
SNAPSHOT_START_LIMIT_SECONDS = 40
MAX_SNAPSHOT_BASE64 = 32_768
SNAPSHOT_HEADING = "h1,h2,h3,h4,h5,h6,[role='heading']"
AUTH_SCREEN = re.compile(r"\b(?:log[ -]?in|sign[ -]?in|auth(?:entication|orize)?|sso|oauth2?|password|mfa|otp)\b", re.I)
SENSITIVE_CONTROLS = (
    "input[type='password'],input[autocomplete*='username' i],input[autocomplete*='password' i],"
    "input[autocomplete*='one-time-code' i],input[autocomplete*='cc-' i],"
    "input[name*='username' i],input[name*='password' i],input[name*='otp' i],input[name*='secret' i],"
    "form[action*='login' i],form[action*='signin' i]"
)
ACTION_LIBRARY = "project-actions-v2"
EXTENDED_ACTION_LIBRARY = "project-actions-v3"
DROPDOWN_ACTION_LIBRARY = "project-actions-v4"
EXTENDED_LIBRARIES = {EXTENDED_ACTION_LIBRARY, DROPDOWN_ACTION_LIBRARY}
PORTABLE_LIBRARIES = {ACTION_LIBRARY, *EXTENDED_LIBRARIES}
TABLE_CHECKS = {"table_column_equals", "table_row_count"}
CLICKABLE = "button,a,input[type='button'],input[type='submit'],input[type='radio'],[role='button'],[role='link'],[role='tab']"
EDITABLE = "textarea,input:not([type]),input[type='text'],input[type='search'],input[type='email'],input[type='tel'],input[type='url'],input[type='number']"
SELECT = "select:not([multiple])"
TOGGLE = "input[type='checkbox']"
VISIBLE_TEXT = "h1,h2,h3,h4,h5,h6,p,span,label,li,legend,[role='status'],[role='alert']"
CONTROLS = ",".join((CLICKABLE, EDITABLE, SELECT, TOGGLE))
CREDENTIAL_MARKER = re.compile(r"password|passwd|username|secret|token|otp|one-time-code|cc-|credit.?card|api.?key", re.I)
KEYS = {"enter": "\ue007", "escape": "\ue00c", "tab": "\ue004", "arrowup": "\ue013", "arrowdown": "\ue015",
        "arrowleft": "\ue012", "arrowright": "\ue014"}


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
        self.action_library = payload.get("plan", {}).get("action_library")
        self.in_frame = False
        self.main_window = None
        self.popup_window = None

    def same_origin(self, url):
        actual = urlsplit(url)
        return actual.scheme == "https" and actual.netloc == self.host

    def origin_check(self):
        if not self.same_origin(self.browser.command("GET", "url")):
            raise RuntimeError("Unexpected application origin")
        if self.in_frame:
            root = element(self.browser, "html")
            if not root or not self.same_origin(self.browser.command("GET", f"{root}/property/baseURI") or ""):
                raise RuntimeError("Unexpected frame origin")

    def open(self):
        self.browser.command("POST", "url", {"url": self.url})
        self.origin_check()

    def named(self, query, label, *, clickable=False):
        matches = []
        elements = self.browser.command("POST", "elements", {"using": "css selector", "value": query})
        if len(elements) > 120:
            return None
        portable = self.action_library in PORTABLE_LIBRARIES
        deadline = monotonic() + 4 if portable else float("inf")
        for candidate in elements:
            if monotonic() >= deadline:
                return None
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
        if self.action_library in EXTENDED_LIBRARIES and rule["kind"] == "popup_open":
            return not self.in_frame and len(self.browser.command("GET", "window/handles")) == 2
        if rule["kind"] == "title":
            return self.browser.command("GET", "title") == rule["value"]
        if rule["kind"] == "heading":
            return bool(self.named("h1,h2,h3,h4,h5,h6,[role='heading']", rule["value"]))
        if rule["kind"] == "login_form":
            return bool(element(self.browser, "form input[type='password']"))
        if self.action_library in EXTENDED_LIBRARIES and rule["kind"] in TABLE_CHECKS:
            result = observe_table(self.browser.command, rule)
            self.origin_check()
            return result
        if self.action_library == DROPDOWN_ACTION_LIBRARY and rule["kind"] == "dropdown_option_selected":
            dropdown = project_dropdown.resolve(self, rule["target"])
            return project_dropdown.selected(self, dropdown, rule["target"], rule["value"]) if dropdown else None
        if self.action_library in PORTABLE_LIBRARIES:
            return self.observe_portable(rule)
        raise ValueError("Unknown browser assertion")

    def editable(self, target):
        if CREDENTIAL_MARKER.search(target):
            return None
        field = self.named(EDITABLE, target, clickable=True)
        if not field:
            return None
        for attribute in ("autocomplete", "name", "id"):
            value = self.browser.command("GET", f"{field}/attribute/{attribute}") or ""
            if CREDENTIAL_MARKER.search(value):
                return None
        return field

    def option(self, target, value):
        select = self.named(SELECT, target, clickable=True)
        if not select:
            return None
        # Native option visibility is represented by the select while its popup is closed.
        options = self.browser.command("POST", f"{select}/elements", {"using": "css selector",
            "value": "option:not([hidden]):not([disabled])"})
        if len(options) > 120:
            return None
        matches = []
        deadline = monotonic() + 4
        for option in options:
            if monotonic() >= deadline:
                return None
            path = "element/" + quote(option[ELEMENT_KEY], safe="")
            if self.browser.command("GET", f"{path}/text").strip() == value:
                matches.append(path)
                if len(matches) > 1:
                    return None
        return matches[0] if matches else None

    def visible_text(self, value):
        browser = self.browser
        elements = browser.command("POST", "elements", {"using": "css selector", "value": VISIBLE_TEXT})
        if len(elements) > 120:
            return None
        deadline = monotonic() + 4
        for candidate in elements:
            if monotonic() >= deadline:
                return None
            path = "element/" + quote(candidate[ELEMENT_KEY], safe="")
            if browser.command("GET", f"{path}/text").strip() == value and browser.command("GET", f"{path}/displayed"):
                return True
        return False

    def enabled(self, control):
        return (self.browser.command("GET", f"{control}/enabled")
                and self.browser.command("GET", f"{control}/attribute/aria-disabled") != "true")

    def observe_portable(self, rule):
        kind = rule["kind"]
        if kind in {"visible_text", "hidden_text"}:
            observed = self.visible_text(rule["value"])
            return None if observed is None else observed is (kind == "visible_text")
        if kind == "view":
            location = urlsplit(self.browser.command("GET", "url"))
            return (location.path or "/") == rule["value"]
        if kind == "field_data":
            element_path, command = self.editable(rule["target"]), "property/value"
        elif kind == "selected_option":
            element_path, command = self.option(rule["target"], rule["value"]), "selected"
        elif kind == "toggle_state":
            element_path, command = self.named(TOGGLE, rule["target"], clickable=True), "selected"
        elif kind == "control_state":
            control = self.named(CONTROLS, rule["target"], clickable=True)
            return self.enabled(control) == rule["value"] if control else None
        else:
            raise ValueError("Unknown portable check")
        if not element_path:
            return None
        expected = True if kind == "selected_option" else rule["value"]
        return self.browser.command("GET", f"{element_path}/{command}") == expected

    def check(self, rule):
        if until(lambda: self.observe(rule)):
            return "passed"
        if rule["kind"] in {"view", "field_data", "selected_option", "dropdown_option_selected", "toggle_state", "control_state", *TABLE_CHECKS}:
            return "failed" if self.observe(rule) is False else "needs_review"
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
            def observe_after_submit():
                try:
                    return self.observe(rule)
                except StaleElementReference:
                    # A document can change after the heading lookup. Re-read it without submitting again.
                    return None

            def observe_outcome():
                if observe_after_submit() is True:
                    return "passed"
                if self.url == LOGIN and self.browser.command("GET", "url") == LOGIN:
                    try:
                        alert = element(self.browser, ".oxd-alert-content-text")
                        if alert and self.browser.command("GET", alert + "/text").strip() == "Invalid credentials":
                            return "failed"
                    except StaleElementReference:
                        pass
                return None

            final_observation = None
            try:
                outcome = until(observe_outcome, seconds=SIGN_IN_CHECK_SECONDS)
                if outcome is None:
                    final_observation = observe_after_submit()
                    if final_observation is True:
                        outcome = "passed"
            except Exception:
                outcome, reason = "needs_review", "sign_in_check_unavailable"
            else:
                if outcome == "passed":
                    self.outcomes[identity] = outcome
                    return
                if outcome == "failed":
                    reason = "sign_in_rejected"
                elif final_observation is False:
                    outcome = "failed"
                    reason = "sign_in_expected_result_missing" if self.payload.get("sign_in_timeout_verdict") is True else None
                else:
                    outcome = "needs_review"
                    reason = "dashboard_timeout" if rule == {"kind": "heading", "value": "Dashboard"} else "sign_in_check_timeout"

        self.outcomes[identity] = outcome
        if reason:
            self.step_reasons[identity] = reason
        raise RuntimeError("Approved sign-in could not be verified")

    def perform_portable(self, operation):
        kind = operation["kind"]
        if kind == "open_view":
            if self.in_frame:
                return False
            target = urljoin(self.url, operation["value"])
            if not self.same_origin(target):
                raise RuntimeError("Approved destination is outside the environment")
            self.browser.command("POST", "url", {"url": target})
            self.origin_check()
            return True
        self.origin_check()
        if self.action_library == DROPDOWN_ACTION_LIBRARY and kind == "choose_dropdown_option":
            return project_dropdown.choose(self, operation["target"], operation["value"])
        if self.action_library in EXTENDED_LIBRARIES:
            if kind in {"enter_frame", "exit_frame"}:
                return self.switch_document(operation)
            if kind in {"switch_popup", "return_window", "close_popup"}:
                return self.switch_window(operation)
        if kind == "wait_until":
            return bool(until(lambda: self.observe(operation["condition"])))
        if kind == "scroll":
            delta = 480 if operation["value"] == "down" else -480
            self.browser.command("POST", "actions", {"actions": [{"id": "viewport", "type": "wheel",
                "actions": [{"type": "scroll", "x": 0, "y": 0, "deltaX": 0, "deltaY": delta,
                             "duration": 150, "origin": "viewport"}]}]})
            return True
        target = operation["target"]
        if kind == "activate":
            control = until(lambda: self.named(CLICKABLE, target, clickable=True))
        elif kind in {"enter_data", "press_key"}:
            control = until(lambda: self.editable(target))
        elif kind == "select_option":
            control = until(lambda: self.option(target, operation["value"]))
        elif kind == "set_toggle":
            control = until(lambda: self.named(TOGGLE, target, clickable=True))
        else:
            raise ValueError("Unknown portable action")
        if not control or not self.enabled(control):
            return False
        self.origin_check()
        if kind == "enter_data":
            if self.browser.command("GET", f"{control}/attribute/readonly"):
                return False
            self.browser.command("POST", f"{control}/clear", {})
            self.origin_check()
            self.browser.command("POST", f"{control}/value", {"text": operation["value"]})
        elif kind == "press_key":
            self.browser.command("POST", f"{control}/value", {"text": KEYS[operation["value"]]})
        elif kind == "activate":
            self.browser.command("POST", f"{control}/click", {})
        else:
            selected = True if kind == "select_option" else operation["value"]
            if self.browser.command("GET", f"{control}/selected") is not selected:
                self.browser.command("POST", f"{control}/click", {})
        return True

    def switch_document(self, operation):
        if operation["kind"] == "exit_frame":
            if not self.in_frame:
                return False
            self.browser.command("POST", "frame", {"id": None})
            self.in_frame = False
            self.origin_check()
            return True
        if self.in_frame:
            return False
        frame = until(lambda: self.named("iframe", operation["target"], clickable=True))
        if not frame:
            return False
        source = self.browser.command("GET", f"{frame}/property/src") or ""
        if not self.same_origin(source) or self.browser.command("GET", f"{frame}/attribute/srcdoc") is not None:
            return False
        self.origin_check()
        identity = unquote(frame.removeprefix("element/"))
        self.browser.command("POST", "frame", {"id": {ELEMENT_KEY: identity}})
        self.in_frame = True
        self.origin_check()
        return True

    def switch_window(self, operation):
        if self.in_frame:
            return False
        browser = self.browser
        current = browser.command("GET", "window")
        if operation["kind"] == "switch_popup":
            if self.main_window is None:
                self.main_window = current
            if current != self.main_window:
                return False

            def enter():
                handles = set(browser.command("GET", "window/handles"))
                if self.main_window not in handles or len(handles) != 2:
                    return None
                candidate = (handles - {self.main_window}).pop()
                browser.command("POST", "window", {"handle": candidate})
                location = browser.command("GET", "url")
                if self.same_origin(location) and urlsplit(location).path == operation["value"]:
                    return candidate
                browser.command("POST", "window", {"handle": self.main_window})
                return None

            self.popup_window = until(enter)
            return self.popup_window is not None
        if current != self.popup_window or not self.main_window:
            return False
        if self.main_window not in browser.command("GET", "window/handles"):
            return False
        if operation["kind"] == "close_popup":
            browser.command("DELETE", "window")
            self.popup_window = None
        browser.command("POST", "window", {"handle": self.main_window})
        self.origin_check()
        return True

    def step(self, index):
        operation = self.payload["plan"]["steps"][index]["action"]
        kind = operation["kind"]
        identity = f"step:{index}"
        if (index == 0 and kind != "open_view") or kind == "open":
            self.open()
        if kind == "sign_in":
            if self.in_frame or (self.main_window and self.browser.command("GET", "window") != self.main_window):
                self.outcomes[f"step:{index}"] = "blocked"
                raise RuntimeError("Sign-in requires the main document")
            self.sign_in_and_check(index, self.payload["plan"]["steps"][index]["check"])
            return
        elif kind == "click":
            self.origin_check()
            targets = "button,a,input[type='submit'],[role='button']"

            def actionable_control():
                candidate = self.named(targets, operation["value"], clickable=True)
                return candidate if candidate and self.enabled(candidate) else None

            control = until(actionable_control)
            if not control:
                candidate = self.named(targets, operation["value"], clickable=True)
                disabled = candidate and not self.enabled(candidate)
                self.outcomes[identity] = "failed" if disabled else "blocked"
                if self.payload.get("project_step_diagnostics") is True:
                    self.step_reasons[identity] = "control_disabled" if disabled else "click_target_unavailable"
                raise RuntimeError("Approved target unavailable")
            self.origin_check()
            self.browser.command("POST", control + "/click", {})
        elif kind != "open":
            if self.action_library not in PORTABLE_LIBRARIES:
                raise ValueError("Unknown browser action")
            try:
                performed = self.perform_portable(operation)
            except project_dropdown.DropdownStepError as error:
                reason = str(error)
                if self.payload.get("project_step_diagnostics") is True:
                    self.step_reasons[identity] = reason
                self.outcomes[identity] = (
                    "failed" if reason in {"control_disabled", "dropdown_selection_not_observed"} else "blocked"
                )
                raise
            if not performed:
                self.outcomes[f"step:{index}"] = "needs_review" if kind == "wait_until" else "blocked"
                raise RuntimeError("Approved condition or target unavailable")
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


def failure_snapshot(browser, payload, outcomes, step_reasons=None):
    if (payload.get("capture_failure_snapshot") is not True
            or any(reason not in {"control_disabled", "dropdown_selection_not_observed"}
                   for reason in (step_reasons or {}).values())):
        return None
    failure = next((key for key, result in outcomes.items() if key.startswith("step:") and result == "failed"), None)
    if not failure:
        return None
    index = int(failure.split(":")[1])
    steps = payload["plan"]["steps"]
    if steps[index]["action"]["kind"] == "sign_in":
        return None
    last_frame_action = next((step["action"]["kind"] for step in reversed(steps[:index + 1])
                              if step["action"]["kind"] in {"enter_frame", "exit_frame"}), None)
    if last_frame_action == "enter_frame":
        return None
    try:
        current = browser.command("GET", "url")
        location = urlsplit(current)
        case = BrowserCase(browser, payload, outcomes, {})
        if (not case.same_origin(current) or AUTH_SCREEN.search(unquote(location.path))
                or AUTH_SCREEN.search(browser.command("GET", "title"))):
            return None
        sensitive = {"using": "css selector", "value": SENSITIVE_CONTROLS}
        if browser.command("POST", "elements", sensitive) != []:
            return None
        approved_headings = [steps[i]["check"]["value"] for i in range(index - 1, -1, -1)
                             if outcomes.get(f"step:{i}") == "passed" and steps[i]["check"]["kind"] == "heading"]
        # Preserve the previously qualified Dashboard crop for existing cases.
        if current == DASHBOARD and payload["url"] == LOGIN:
            approved_headings.append("Dashboard")
        labels = list(dict.fromkeys(approved_headings))[:3]
        for label in labels:
            secrets = payload.get("credentials", {}).values()
            if not label or len(label) > 80 or AUTH_SCREEN.search(label) or any(secret and secret in label for secret in secrets):
                continue
            heading = case.named(SNAPSHOT_HEADING, label)
            if heading:
                break
        else:
            return None
        bounds = browser.command("GET", heading + "/rect")
        if not (0 < bounds["width"] <= 400 and 0 < bounds["height"] <= 100):
            return None
        # Only a verified, approved heading is eligible. Never request a viewport screenshot.
        image = browser.command("GET", heading + "/screenshot")
        if (isinstance(image, str) and 0 < len(image) <= MAX_SNAPSHOT_BASE64
                and browser.command("GET", "url") == current
                and browser.command("GET", heading + "/text").strip() == label
                and browser.command("POST", "elements", sensitive) == []):
            return {"step": failure, "png": image}
    except Exception:
        pass
    return None


def hold_local_browser(browser, seconds):
    """Give the user a bounded inspection window after automation stops."""
    if type(seconds) is not int or not 0 < seconds <= 60:
        return
    try:
        if not browser.command("GET", "window/handles"):
            return
        done = threading.Event()

        def watch_close():
            try:
                os.read(sys.stdin.fileno(), 1)
            finally:
                done.set()

        deadline = monotonic() + seconds
        threading.Thread(target=watch_close, daemon=True).start()
        emit({"event": "browser_open"})
        while not done.wait(max(0, min(deadline - monotonic(), 0.5))):
            if monotonic() >= deadline or not browser.command("GET", "window/handles"):
                break
    except Exception:
        # The browser may have been closed on the desktop. Always proceed to cleanup.
        pass


def main():
    started = monotonic()
    outcomes = {}
    step_reasons = {}
    snapshot = None
    cleanup = False
    diagnostic = None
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
                    diagnostic = "tunnel_start"
                    with BrowserStackTunnel(provider["tunnel_binary"], provider["access_key"],
                                            proxy.server_address[1], Path(workspace)) as tunnel_id:
                        diagnostic = "browser_session"
                        browser = ProjectHostedChrome(provider, tunnel_id, proxy)
                        try:
                            browser.open()
                            diagnostic = "browser_steps"
                            execute(browser, payload, outcomes, step_reasons)
                            if any(outcome != "not_run" for outcome in outcomes.values()):
                                diagnostic = None
                            if monotonic() - started < SNAPSHOT_START_LIMIT_SECONDS:
                                snapshot = failure_snapshot(browser, payload, outcomes, step_reasons)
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
                        lambda: None, telemetry=metrics.update, verbose=False, maximize_window=True,
                        installed_chrome=payload.get("installed_chrome") is True)
                    try:
                        if payload.get("report_local_session"):
                            emit({"event": "session", "id": browser.session})
                        execute(browser, payload, outcomes, step_reasons)
                        if monotonic() - started < SNAPSHOT_START_LIMIT_SECONDS:
                            snapshot = failure_snapshot(browser, payload, outcomes, step_reasons)
                        if payload.get("headed") is True and not payload.get("report_local_session"):
                            payload.pop("credentials", None)
                            hold_local_browser(browser, payload.get("keep_browser_open_seconds"))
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
    emit({"event": "result", "checks": outcomes, "cleanup": cleanup, "step_reasons": step_reasons,
          "snapshot": snapshot, "diagnostic": diagnostic})


if __name__ == "__main__":
    main()
