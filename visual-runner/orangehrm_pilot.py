"""Fixed Robot/WebDriver sign-in pilot. The private pipe carries credentials once."""
import ipaddress
import io
import json
from pathlib import Path
import re
import select
import socket
import socketserver
import ssl
import sys
from tempfile import TemporaryDirectory
import threading
import time
from urllib.parse import quote, urljoin

import httpx
from robot.api import TestSuite
from robot.api.deco import keyword, library

from lab.webdriver import DirectWebDriver
from workflow_preflight import BrowserStackAdapter, emit


HOST = "opensource-demo.orangehrmlive.com"
ORIGIN = f"https://{HOST}"
LOGIN = ORIGIN + "/web/index.php/auth/login"
DASHBOARD = ORIGIN + "/web/index.php/dashboard/index"
FORM_ACTION = ORIGIN + "/web/index.php/auth/validate"
ELEMENT_KEY = "element-6066-11e4-a52e-4f735466cecf"
CONTEXT = None


class OrangeHRMProxy(socketserver.StreamRequestHandler):
    """Allow TLS CONNECT only to the exact pilot host and public addresses."""
    def handle(self):
        self.request.settimeout(8)
        request = self.rfile.readline(2048).split()
        host = self.server.allowed_host
        if len(request) != 3 or request[:2] != [b"CONNECT", f"{host}:443".encode()]:
            self.request.sendall(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
            return
        for _ in range(40):
            header = self.rfile.readline(4096)
            if header == b"\r\n":
                break
            if not header or not header.endswith(b"\r\n"):
                return
        else:
            return
        for family, kind, protocol, _, address in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
            if not ipaddress.ip_address(address[0]).is_global:
                continue
            with socket.socket(family, kind, protocol) as upstream:
                upstream.settimeout(5)
                try:
                    upstream.connect(address)
                except OSError:
                    continue
                self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                self.server.target_connected = True
                deadline = time.monotonic() + 75
                while time.monotonic() < deadline:
                    readable, _, _ = select.select([self.request, upstream], [], [], 2)
                    for source in readable:
                        data = source.recv(16384)
                        if not data:
                            return
                        (upstream if source is self.request else self.request).sendall(data)
                return


class PilotProxy(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allowed_host = HOST
    target_connected = False

    def handle_error(self, request, client_address):
        pass  # No URL, bytes, or remote error text goes into logs.


class HostedChrome(BrowserStackAdapter):
    def __init__(self, config):
        self.proxy_url = config["proxy"]
        if not re.fullmatch(r"http://[a-zA-Z0-9.-]+:[0-9]{2,5}", self.proxy_url):
            raise ValueError("Invalid operator proxy configuration")
        client = httpx.Client(base_url="https://hub-cloud.browserstack.com/wd/hub/",
            auth=(config["username"], config["access_key"]), verify=ssl.create_default_context(),
            timeout=httpx.Timeout(5, read=10), trust_env=False)
        super().__init__(None, lambda identity: emit({"event": "session", "id": identity}), client)

    def capabilities(self):
        base = super().capabilities()
        base["bstack:options"].update(
            sessionName="OrangeHRM development pilot", video=False, debug=False, seleniumLogs=False,
            consoleLogs="disable", networkLogs=False, telemetryLogs=False,
            maskCommands="screenshot, setValues, getValues, setCookies, getCookies",
        )
        base["goog:chromeOptions"] = {"args": [
            f"--proxy-server={self.proxy_url}", "--proxy-bypass-list=<-loopback>",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE " + self.proxy_url.split("://", 1)[1].split(":")[0],
            "--disable-quic", "--disable-background-networking",
        ]}
        return base

    def command(self, method, suffix, body=None):
        return self.call(method, f"session/{self.session}/{suffix}", body)


def element(browser, selector):
    records = browser.command("POST", "elements", {"using": "css selector", "value": selector})
    if len(records) != 1:
        return None
    identity = records[0][ELEMENT_KEY]
    path = f"element/{quote(identity, safe='')}"
    return path if browser.command("GET", path + "/displayed") else None


def until(check, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.2)
    return None


@library(auto_keywords=False)
class SignInLibrary:
    @keyword("Sign in to the approved OrangeHRM environment")
    def sign_in(self):
        browser, inputs, checks = CONTEXT
        browser.command("POST", "url", {"url": LOGIN})

        def form_target():
            if browser.command("GET", "url") != LOGIN:
                return None
            form = element(browser, "form")
            if not form or urljoin(LOGIN, browser.command("GET", form + "/attribute/action") or "") != FORM_ACTION:
                return None
            if (browser.command("GET", form + "/attribute/method") or "").lower() != "post":
                return None
            return form

        if not until(form_target):
            checks["sign_in"] = "blocked"
            raise RuntimeError("LOGIN_FORM_UNAVAILABLE")
        fields = [element(browser, selector) for selector in (
            "form input[name='username']", "form input[name='password'][type='password']", "form button[type='submit']",
        )]
        if not all(fields) or browser.command("GET", fields[2] + "/text").strip() != "Login":
            checks["sign_in"] = "blocked"
            raise RuntimeError("LOGIN_CONTROLS_UNAVAILABLE")
        for control, field in zip(fields[:2], ("username", "password")):
            if not form_target() or not browser.command("GET", control + "/enabled"):
                raise RuntimeError("LOGIN_FORM_CHANGED")
            browser.command("POST", control + "/value", {"text": inputs[field]})
        if (not form_target() or not browser.command("GET", fields[2] + "/enabled")
                or browser.command("GET", fields[2] + "/attribute/formaction")
                or browser.command("GET", fields[2] + "/attribute/formmethod")):
            raise RuntimeError("LOGIN_FORM_CHANGED")
        # A submit is never retried, including after a timeout.
        browser.command("POST", fields[2] + "/click", {})

        def outcome():
            url = browser.command("GET", "url")
            if url == DASHBOARD:
                return "passed"
            if url != LOGIN:
                return "needs_review"
            alert = element(browser, ".oxd-alert-content-text")
            if alert and browser.command("GET", alert + "/text").strip() == "Invalid credentials":
                return "failed"
            return None

        checks["sign_in"] = until(outcome) or "needs_review"
        if checks["sign_in"] != "passed":
            raise RuntimeError("SIGN_IN_UNCONFIRMED")

    @keyword("Verify the approved dashboard heading")
    def dashboard(self):
        browser, _, checks = CONTEXT

        def heading():
            if browser.command("GET", "url") != DASHBOARD:
                return None
            target = element(browser, ".oxd-topbar-header-breadcrumb h6")
            return browser.command("GET", target + "/text").strip() if target else None

        observed = until(heading)
        checks["dashboard"] = "passed" if observed == "Dashboard" else "failed" if observed else "needs_review"
        if checks["dashboard"] != "passed":
            raise RuntimeError("DASHBOARD_UNCONFIRMED")


def execute(browser, inputs, checks):
    global CONTEXT
    CONTEXT = browser, inputs, checks
    sys.modules["orangehrm_pilot"] = sys.modules[__name__]
    suite = TestSuite("OrangeHRM development pilot")
    suite.resource.imports.library("orangehrm_pilot.SignInLibrary")
    case = suite.tests.create("Approved OrangeHRM sign-in")
    case.body.create_keyword("Sign in to the approved OrangeHRM environment")
    case.body.create_keyword("Verify the approved dashboard heading")
    try:
        suite.run(output=None, log=None, report=None, console="none", stdout=io.StringIO(), stderr=io.StringIO())
    finally:
        CONTEXT = None


def main():
    checks = {"sign_in": "not_run", "dashboard": "not_run"}
    cleanup = False
    try:
        raw = sys.stdin.buffer.readline(8193)
        if len(raw) > 8192:
            raise ValueError("Pilot input limit")
        payload = json.loads(raw)
        if payload["operation"] != "orangehrm-sign-in-v1" or not all(
                isinstance(payload["credentials"][key], str) and 0 < len(payload["credentials"][key]) <= 512
                for key in ("username", "password")):
            raise ValueError("Invalid pilot input")
        if payload["browser"] == "local":
            with PilotProxy(("127.0.0.1", 0), OrangeHRMProxy) as proxy, TemporaryDirectory() as workspace:
                thread = threading.Thread(target=proxy.serve_forever, daemon=True)
                thread.start()
                try:
                    cleanup_status = {}
                    browser = DirectWebDriver(payload["chrome"], payload["driver"],
                        f"http://127.0.0.1:{proxy.server_address[1]}", False, Path(workspace),
                        lambda: None, telemetry=cleanup_status.update, verbose=False)
                    try:
                        execute(browser, payload["credentials"], checks)
                    finally:
                        browser.close()
                finally:
                    proxy.shutdown()
                cleanup = cleanup_status.get("cleanup") == "driver_exited_job_closed"
        elif payload["browser"] == "browserstack":
            browser = HostedChrome(payload["provider"])
            try:
                browser.open()
                execute(browser, payload["credentials"], checks)
            finally:
                browser.close()
                cleanup = browser.cleanup_confirmed
    except BaseException:
        pass  # Secrets, provider responses, and raw errors never leave the worker.
    if checks["sign_in"] == "not_run":
        checks["sign_in"] = "needs_review"
    elif checks["sign_in"] == "passed" and checks["dashboard"] == "not_run":
        checks["dashboard"] = "needs_review"
    emit({"event": "result", "checks": checks, "cleanup": cleanup})


if __name__ == "__main__":
    main()
