import sys
import socket
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from orangehrm_pilot import DASHBOARD, ELEMENT_KEY, FORM_ACTION, LOGIN, OrangeHRMProxy, PilotProxy, execute


class ControlledBrowser:
    def __init__(self, outcome="success"):
        self.outcome = outcome
        self.url = LOGIN
        self.commands = []
        self.submitted = False

    def command(self, method, path, body=None):
        self.commands.append((method, path))
        if path == "url":
            return self.url if method == "GET" else None
        if path == "elements":
            selector = body["value"]
            ids = {"form": "form", "form input[name='username']": "username",
                "form input[name='password'][type='password']": "password", "form button[type='submit']": "submit",
                ".oxd-topbar-header-breadcrumb h6": "heading"}
            if self.submitted and self.outcome == "invalid":
                ids[".oxd-alert-content-text"] = "alert"
            identity = ids.get(selector)
            return [{ELEMENT_KEY: identity}] if identity else []
        if path.endswith("/displayed") or path.endswith("/enabled"):
            return True
        if path.endswith("/attribute/action"):
            return "https://outside.invalid/" if self.outcome == "redirect" else FORM_ACTION
        if path.endswith("/attribute/method"):
            return "post"
        if path.endswith("/click"):
            self.submitted = True
            if self.outcome == "timeout":
                raise TimeoutError()
            if self.outcome != "invalid":
                self.url = DASHBOARD
        if path.endswith("/text"):
            return {"submit": "Login", "alert": "Invalid credentials",
                    "heading": "Wrong heading" if self.outcome == "wrong_heading" else "Dashboard"}[path.split("/")[1]]
        return None


class OrangeHRMPilotTests(unittest.TestCase):
    def test_proxy_denies_unapproved_origins_before_resolution(self):
        with PilotProxy(("127.0.0.1", 0), OrangeHRMProxy) as proxy:
            thread = threading.Thread(target=proxy.serve_forever, daemon=True)
            thread.start()
            try:
                for host in ("example.invalid", "127.0.0.1", "169.254.169.254"):
                    with socket.create_connection(proxy.server_address, timeout=3) as client:
                        client.sendall(f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode())
                        self.assertIn(b"403 Forbidden", client.recv(256))
            finally:
                proxy.shutdown()
                thread.join()

    def test_success_failed_sign_in_and_dashboard_mismatch_are_distinct(self):
        for outcome, expected in (
            ("success", ("passed", "passed")),
            ("invalid", ("failed", "not_run")),
            ("wrong_heading", ("passed", "failed")),
        ):
            with self.subTest(outcome=outcome):
                browser = ControlledBrowser(outcome)
                checks = dict(sign_in="not_run", dashboard="not_run")
                execute(browser, {"username": "fixture", "password": "fixture"}, checks)
                self.assertEqual(tuple(checks.values()), expected)
                self.assertEqual(browser.commands.count(("POST", "element/submit/click")), 1)

    def test_wrong_form_destination_stops_before_typing_and_timeout_never_resubmits(self):
        redirected = ControlledBrowser("redirect")
        checks = dict(sign_in="not_run", dashboard="not_run")
        with patch("orangehrm_pilot.until", side_effect=lambda check: check()):
            execute(redirected, {"username": "fixture", "password": "fixture"}, checks)
        self.assertEqual(checks["sign_in"], "blocked")
        self.assertFalse(any(command.endswith("/value") for _, command in redirected.commands))

        timed_out = ControlledBrowser("timeout")
        checks = dict(sign_in="not_run", dashboard="not_run")
        execute(timed_out, {"username": "fixture", "password": "fixture"}, checks)
        self.assertEqual(checks, dict(sign_in="not_run", dashboard="not_run"))
        self.assertEqual(timed_out.commands.count(("POST", "element/submit/click")), 1)
