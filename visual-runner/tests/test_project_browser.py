import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from project_browser import execute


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
