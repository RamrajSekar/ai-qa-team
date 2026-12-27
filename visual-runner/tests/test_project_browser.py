import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from project_browser import BrowserCase, LOGIN, SIGN_IN_CHECK_SECONDS, SignInSubmitUnconfirmed, execute


class ControlledBrowser:
    def __init__(self, title):
        self.title = title
        self.location = "about:blank"
        self.commands = []

    def command(self, method, path, body=None):
        self.commands.append((method, path))
        if path == "url" and method == "POST":
            self.location = body["url"]
            return None
        if path == "url" and method == "GET":
            return self.location
        if path == "title":
            return self.title
        raise AssertionError(f"Unexpected test command: {path}")


class ProjectBrowserTests(unittest.TestCase):
    def test_sign_in_reports_stage_and_does_not_replay_submit(self):
        rule = {"kind": "heading", "value": "Dashboard"}
        for submit_error, expected_message in (
            (RuntimeError("form unavailable"), "sign_in_before_submit"),
            (SignInSubmitUnconfirmed(), "sign_in_submit_unconfirmed"),
            (None, "dashboard_timeout"),
        ):
            with self.subTest(expected_message=expected_message):
                browser = ControlledBrowser("QA")
                outcomes, reasons = {}, {}
                case = BrowserCase(browser, {"url": LOGIN, "host": "opensource-demo.orangehrmlive.com"}, outcomes, reasons)
                with (patch.object(case, "sign_in", side_effect=submit_error) as submit,
                      patch("project_browser.until", return_value=None) as wait):
                    with self.assertRaisesRegex(RuntimeError, "could not be verified"):
                        case.sign_in_and_check(1, rule)
                submit.assert_called_once()
                if submit_error is None:
                    self.assertEqual(wait.call_args.kwargs["seconds"], SIGN_IN_CHECK_SECONDS)
                else:
                    wait.assert_not_called()
                self.assertEqual(outcomes, {"step:1": "needs_review"})
                self.assertEqual(reasons, {"step:1": expected_message})

    def test_explicit_orangehrm_rejection_is_a_failure(self):
        browser = ControlledBrowser("QA")
        browser.location = LOGIN
        outcomes, reasons = {}, {}
        case = BrowserCase(browser, {"url": LOGIN, "host": "opensource-demo.orangehrmlive.com"}, outcomes, reasons)
        with (patch.object(case, "sign_in") as submit, patch.object(case, "observe", return_value=False),
              patch("project_browser.until", side_effect=lambda fn, **kwargs: fn()),
              patch("project_browser.element", return_value="title")):
            browser.title = "Invalid credentials"
            # The command double uses the title field for the alert text response.
            with patch.object(browser, "command", side_effect=lambda method, path: LOGIN if path == "url" else browser.title):
                with self.assertRaisesRegex(RuntimeError, "could not be verified"):
                    case.sign_in_and_check(1, {"kind": "heading", "value": "Dashboard"})
        submit.assert_called_once()
        self.assertEqual(outcomes, {"step:1": "failed"})
        self.assertEqual(reasons, {"step:1": "sign_in_rejected"})

    def test_saved_url_is_used_and_every_required_check_is_evaluated(self):
        target = "https://qa.example.com/sign-in"
        for title, expected in [("QA", "passed"), ("Unexpected", "failed")]:
            with self.subTest(title=title):
                browser = ControlledBrowser(title)
                rule = {"kind": "title", "value": "QA"}
                plan = {"steps": [{"action": {"kind": "open"}, "check": rule}], "assertions": [rule]}
                results = {"step:0": "not_run", "assertion:0": "not_run"}
                with patch("project_browser.until", side_effect=lambda fn: fn()):
                    execute(browser, {"url": target, "host": "qa.example.com", "plan": plan}, results)
                self.assertEqual(browser.location, target)
                self.assertEqual(results, {"step:0": expected, "assertion:0": "passed" if expected == "passed" else "not_run"})
