import io
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from browserstack_tunnel import BrowserStackTunnel
from lab.webdriver import StaleElementReference
from project_browser import ACTION_LIBRARY, ELEMENT_KEY, EXTENDED_ACTION_LIBRARY, BrowserCase, DASHBOARD, LOGIN, ProjectHostedChrome, SIGN_IN_CHECK_SECONDS, SignInSubmitUnconfirmed, execute, failure_snapshot, hold_local_browser, main
from project_table import observe_table
from project_dropdown import DropdownStepError, choose, resolve, selected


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
    def test_labeled_custom_dropdown_scopes_and_verifies_selection(self):
        state = {"open": False, "value": "-- Select --", "enable_checks": 0}
        actions = []
        label = "label"
        control = "trigger"
        browser = ControlledBrowser("Orders")
        case = BrowserCase(browser, {"url": "https://qa.example.com", "host": "qa.example.com"}, {}, {})

        def command(method, path, body=None):
            if path == "url":
                return "https://qa.example.com"
            if method == "GET":
                item, endpoint = path.split("/", 2)[1:]
                if endpoint == "enabled" and item == control:
                    state["enable_checks"] += 1
                    return state["enable_checks"] > 1
                if endpoint in {"displayed", "enabled"}:
                    return True
                if endpoint == "text":
                    return {label: "User Role", control: state["value"], "ess": "ESS", "admin": "Admin"}[item]
                if endpoint == "name":
                    return "div"
                return None
            if path.endswith("/click"):
                actions.append(path)
                if path == "element/trigger/click":
                    state["open"] = True
                elif path == "element/ess/click":
                    state.update(open=False, value="ESS")
                else:
                    self.fail(f"Unexpected option clicked: {path}")
                return None
            selector = body["value"]
            if path == "elements":
                ids = [label] if selector == "label" else []
            elif path == "element/label/elements":
                ids = ["group"]
            elif path == "element/group/elements":
                ids = [control] if selector == ".oxd-select-text" else ["listbox"] if state["open"] else []
            elif path == "element/listbox/elements":
                ids = ["admin", "ess"]
            else:
                self.fail(f"Unexpected WebDriver command: {path}")
            return [{ELEMENT_KEY: item} for item in ids]

        with patch.object(browser, "command", side_effect=command):
            dropdown = resolve(case, "User Role")
            self.assertFalse(selected(case, dropdown, "User Role", "ESS"))
            self.assertTrue(choose(case, "User Role", "ESS"))
            self.assertTrue(choose(case, "User Role", "ESS"))
        self.assertEqual(actions, ["element/trigger/click", "element/ess/click"])
        self.assertGreaterEqual(state["enable_checks"], 2)

    def test_click_waits_for_search_to_be_enabled_and_submits_once(self):
        browser = ControlledBrowser("System Users")
        step = {"action": {"kind": "click", "value": "Search"},
                "check": {"kind": "heading", "value": "System Users"}}
        payload = {"url": "https://qa.example.com", "host": "qa.example.com",
                   "plan": {"steps": [None, step], "action_library": ACTION_LIBRARY}}
        case = BrowserCase(browser, payload, {}, {})
        browser.location = payload["url"]
        original_command = browser.command

        def search_command(method, path, body=None):
            if (method, path) == ("POST", "element/search/click"):
                return None
            return original_command(method, path, body)

        with (patch.object(case, "named", return_value="element/search"),
              patch.object(case, "enabled", side_effect=[False, True]) as enabled,
              patch.object(case, "check", return_value="passed"),
              patch.object(browser, "command", side_effect=search_command) as command):
            case.step(1)
        self.assertEqual(enabled.call_count, 2)
        self.assertEqual(command.call_args_list.count(call("POST", "element/search/click", {})), 1)
        self.assertEqual(case.outcomes, {"step:1": "passed"})

    def test_control_timeout_fails_only_when_the_target_is_confirmed_disabled(self):
        browser = ControlledBrowser("System Users")
        browser.location = "https://qa.example.com"
        step = {"action": {"kind": "click", "value": "Search"}}
        payload = {"url": browser.location, "host": "qa.example.com", "plan": {"steps": [None, step]},
                   "project_step_diagnostics": True}
        for target, outcome, reason in (("element/search", "failed", "control_disabled"),
                                        (None, "blocked", "click_target_unavailable")):
            case = BrowserCase(browser, payload, {}, {})
            with (patch("project_browser.until", return_value=None),
                  patch.object(case, "named", return_value=target),
                  patch.object(case, "enabled", return_value=False),
                  self.assertRaises(RuntimeError)):
                case.step(1)
            self.assertEqual(case.outcomes, {"step:1": outcome})
            self.assertEqual(case.step_reasons, {"step:1": reason})
        self.assertNotIn(("POST", "element/search/click"), browser.commands)

    def test_dropdown_diagnostics_distinguish_disabled_controls_and_missing_targets(self):
        case = BrowserCase(ControlledBrowser("System Users"), {"url": "https://qa.example.com",
                           "host": "qa.example.com"}, {}, {})
        for target, reason in ((("element/role", False, None), "control_disabled"),
                               (None, "dropdown_target_unavailable")):
            with (patch("project_dropdown.until", return_value=None),
                  patch("project_dropdown.resolve", return_value=target),
                  patch.object(case, "enabled", return_value=False),
                  self.assertRaisesRegex(DropdownStepError, reason)):
                choose(case, "User Role", "ESS")

    def test_table_column_check_distinguishes_ambiguity_mismatch_and_empty_table(self):
        rows = ["header", "row1", "row2"]
        cells = {"header": ["name", "role"], "row1": ["sample", "ess1"], "row2": ["sample2", "ess2"]}
        labels = {"name": "Name", "role": "User Role", "ess1": "ESS", "ess2": "ESS"}

        def command(method, path, body=None):
            if method == "GET":
                _, item, prop = path.split("/", 2)
                return {"displayed": True, "text": labels.get(item)}.get(prop)
            selector = body["value"]
            if path == "elements":
                found = ["table"]
            elif "@aria-busy" in selector or selector.startswith(".//*[@"):
                found = []
            elif path == "element/table/elements":
                found = ["header"] if "columnheader" in selector else rows
            else:
                found = cells[path.split("/")[1]]
            return [{ELEMENT_KEY: item} for item in found]

        rule = {"kind": "table_column_equals", "target": None, "column": "User Role", "value": "ESS"}
        self.assertIs(observe_table(command, rule), True)
        self.assertIs(observe_table(command, {"kind": "table_row_count", "target": None, "value": 2}), True)
        labels["ess2"] = "Admin"
        self.assertIs(observe_table(command, rule), False)
        labels["name"] = "User Role"
        self.assertIsNone(observe_table(command, rule))
        labels["name"] = "Name"
        rows[:] = ["header"]
        self.assertIs(observe_table(command, rule), False)

    def test_iframe_rejects_cross_origin_source_without_switching_context(self):
        browser = ControlledBrowser("QA")
        browser.location = "https://qa.example.com/"
        case = BrowserCase(browser, {"url": browser.location, "host": "qa.example.com",
                                     "plan": {"action_library": EXTENDED_ACTION_LIBRARY}}, {}, {})
        with (patch("project_browser.until", side_effect=lambda probe: probe()),
              patch.object(case, "named", return_value="element/frame"),
              patch.object(browser, "command", side_effect=[browser.location, "https://other.example/tool"]) as call):
            self.assertFalse(case.perform_portable({"kind": "enter_frame", "target": "Tool"}))
        self.assertTrue(all(args.args[0] == "GET" for args in call.call_args_list))

    def test_popup_ambiguity_does_not_select_or_close_a_window(self):
        browser = ControlledBrowser("QA")
        browser.location = "https://qa.example.com/"
        case = BrowserCase(browser, {"url": browser.location, "host": "qa.example.com",
                                     "plan": {"action_library": EXTENDED_ACTION_LIBRARY}}, {}, {})
        with (patch("project_browser.until", side_effect=lambda probe: probe()),
              patch.object(browser, "command", side_effect=[browser.location, "main", ["main", "first", "second"]]) as call):
            self.assertFalse(case.perform_portable({"kind": "switch_popup", "value": "/details"}))
        self.assertTrue(all(args.args[0] == "GET" for args in call.call_args_list))

    def test_headed_inspection_stops_on_close_request_timeout_or_desktop_close(self):
        for name, times, windows, stop_requested in (
            ("close request", [0, 0.1], [["window"]], True),
            ("timeout", [0, 0.1, 1.1], [["window"]], False),
            ("desktop close", [0, 0.1, 0.2], [["window"], []], False),
        ):
            with (self.subTest(name=name), patch("project_browser.monotonic", side_effect=times),
                  patch("project_browser.threading.Thread"),
                  patch("project_browser.threading.Event") as event, patch("project_browser.emit") as emit,
                  patch.object(ControlledBrowser, "command", side_effect=windows) as command):
                event.return_value.wait.return_value = stop_requested
                hold_local_browser(ControlledBrowser("QA"), 1)
                emit.assert_called_once_with({"event": "browser_open"})
                self.assertEqual(command.call_count, len(windows))
                self.assertTrue(all(call.args == ("GET", "window/handles") for call in command.call_args_list))

    def test_portable_action_stops_at_ambiguous_targets_and_sensitive_fields(self):
        browser = ControlledBrowser("QA")
        browser.location = "https://qa.example.com"
        case = BrowserCase(browser, {"url": browser.location, "host": "qa.example.com"}, {}, {})
        with (patch("project_browser.until", side_effect=lambda probe: probe()),
              patch.object(case, "named", return_value=None)):
            self.assertFalse(case.perform_portable({"kind": "activate", "target": "Save"}))
        self.assertFalse(any(method == "POST" for method, _ in browser.commands))
        self.assertIsNone(case.editable("Password"))
        with self.assertRaises(RuntimeError):
            case.perform_portable({"kind": "open_view", "value": "//other.example"})

    def test_indeterminate_absence_does_not_pass_a_wait_or_check(self):
        browser = ControlledBrowser("QA")
        browser.location = "https://qa.example.com"
        case = BrowserCase(browser, {"url": browser.location, "host": "qa.example.com",
                                     "plan": {"action_library": ACTION_LIBRARY}}, {}, {})
        rule = {"kind": "hidden_text", "value": "Loading"}
        with (patch("project_browser.until", side_effect=lambda probe: probe()),
              patch.object(case, "visible_text", return_value=None)):
            self.assertFalse(case.perform_portable({"kind": "wait_until", "condition": rule}))
            self.assertEqual(case.check(rule), "needs_review")
    def test_managed_tunnel_uses_a_private_config_and_binds_to_the_run_guard(self):
        with (TemporaryDirectory() as folder, patch("browserstack_tunnel.WindowsProcessTree") as process_tree,
              patch("browserstack_tunnel.ssl.enum_certificates",
                    return_value=[(b"fixture-root", "x509_asn", True)], create=True)):
            workspace = Path(folder)
            binary = workspace / "BrowserStackLocal.exe"
            binary.touch()
            process = process_tree.return_value.launch.return_value
            process.returncode = 0

            def daemon_ready(*, timeout):
                args = process_tree.return_value.launch.call_args.args[0]
                self.assertIn("--force-local", args)
                self.assertIn("--force-proxy", args)
                self.assertNotIn("fixture-key", args)
                config = Path(args[args.index("--config-file") + 1])
                self.assertEqual(json.loads(config.read_text()), {"key": "fixture-key"})
                self.assertEqual(args[args.index("--local-proxy-port") + 1], "3128")
                return b'{"state":"connected"}', b""

            process.communicate.side_effect = daemon_ready
            with BrowserStackTunnel(str(binary), "fixture-key", 3128, workspace) as identity:
                self.assertEqual(process_tree.return_value.launch.call_args.args[0][6], identity)
                self.assertFalse((workspace / "tunnel.yml").exists())
            process_tree.return_value.close.assert_called_once()

    def test_hosted_browser_refuses_to_use_a_page_without_the_guard(self):
        route = SimpleNamespace(target_connected=False)
        browser = ProjectHostedChrome({"username": "fixture", "access_key": "fixture"}, "tunnel-id", route)
        self.addCleanup(browser.client.close)
        browser.session = "fake"
        caps = browser.capabilities()
        self.assertTrue(caps["bstack:options"]["local"])
        self.assertEqual(caps["bstack:options"]["localIdentifier"], "tunnel-id")
        with patch.object(browser, "call", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "restricted route"):
                browser.command("POST", "url", {"url": "https://example.test/"})
            route.target_connected = True
            self.assertIsNone(browser.command("POST", "url", {"url": "https://example.test/"}))

    def test_failure_snapshot_captures_only_an_approved_heading_on_both_browsers(self):
        location = "https://qa.example.com/orders"
        for mode in ("local", "browserstack"):
            with self.subTest(mode=mode):
                browser = ControlledBrowser("Orders")
                payload = {"browser": mode, "url": location, "host": "qa.example.com", "capture_failure_snapshot": True,
                           "plan": {"steps": [
                               {"action": {"kind": "open"}, "check": {"kind": "heading", "value": "Orders"}},
                               {"action": {"kind": "click"}},
                           ]}}
                replies = [location, "Orders", [], {"width": 90, "height": 30}, "image", location, "Orders", []]
                with (patch.object(browser, "command", side_effect=replies) as command,
                      patch.object(BrowserCase, "named", return_value="element/heading")):
                    self.assertEqual(failure_snapshot(browser, payload, {"step:0": "passed", "step:1": "failed"},
                                                      {"step:1": "control_disabled"}),
                                     {"step": "step:1", "png": "image"})
                    command.assert_any_call("GET", "element/heading/screenshot")
                    self.assertNotIn(("GET", "screenshot"), [call.args for call in command.call_args_list])

    def test_failure_snapshot_skips_disabled_capture_sign_in_timeouts_and_login_screens(self):
        browser = ControlledBrowser("Login")
        browser.location = LOGIN
        payload = {"browser": "browserstack", "url": LOGIN, "host": "opensource-demo.orangehrmlive.com", "capture_failure_snapshot": True,
                   "plan": {"steps": [{"action": {"kind": "sign_in"}}]}}
        self.assertIsNone(failure_snapshot(browser, payload, {"step:0": "needs_review"}))
        self.assertIsNone(failure_snapshot(browser, payload, {"step:0": "failed"}))
        payload["plan"]["steps"][0]["action"]["kind"] = "open"
        self.assertIsNone(failure_snapshot(browser, {**payload, "capture_failure_snapshot": False}, {"step:0": "failed"}))
        self.assertEqual(browser.commands, [])
        self.assertIsNone(failure_snapshot(browser, payload, {"step:0": "failed"}))
        self.assertEqual(browser.commands, [("GET", "url")])
        with patch.object(browser, "command", side_effect=[DASHBOARD, "Dashboard", [{"credential-field": True}]]) as command:
            self.assertIsNone(failure_snapshot(browser, payload, {"step:0": "failed"}))
            self.assertEqual(command.call_count, 3)
        with patch.object(browser, "command") as command:
            self.assertIsNone(failure_snapshot(browser, payload, {"step:0": "failed"}, {"step:0": "dashboard_timeout"}))
            command.assert_not_called()

    def test_local_browser_uses_pinned_visibility_and_defaults_to_headless(self):
        for visibility, expected in (({"headed": True}, True), ({}, False)):
            with self.subTest(visibility=visibility):
                payload = {"operation": "project-browser-v1", "url": "https://qa.example.com/login",
                           "host": "qa.example.com", "browser": "local", "chrome": "chrome", "driver": "driver",
                           "plan": {"steps": [], "assertions": []}, **visibility}
                with (patch("project_browser.sys.stdin") as stdin, patch("project_browser.PilotProxy") as proxy,
                      patch("project_browser.threading.Thread"), patch("project_browser.DirectWebDriver") as driver,
                      patch("project_browser.execute"), patch("project_browser.emit")):
                    stdin.buffer = io.BytesIO(json.dumps(payload).encode())
                    proxy.return_value.__enter__.return_value.server_address = ("127.0.0.1", 12345)
                    main()
                driver.assert_called_once()
                self.assertIs(driver.call_args.args[3], expected)
                driver.return_value.close.assert_called_once()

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
                      patch.object(case, "observe", return_value=None),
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

    def test_sign_in_retries_stale_reads_without_resubmitting(self):
        browser = ControlledBrowser("QA")
        case = BrowserCase(browser, {"url": "https://qa.example.com/login", "host": "qa.example.com"}, {}, {})
        with (patch.object(case, "sign_in") as submit,
              patch.object(case, "observe", side_effect=[StaleElementReference(), True]) as observe):
            case.sign_in_and_check(0, {"kind": "heading", "value": "Dashboard"})
        submit.assert_called_once()
        self.assertEqual(observe.call_count, 2)
        self.assertEqual(case.outcomes, {"step:0": "passed"})

    def test_sign_in_fails_when_the_expected_result_is_confirmed_missing_at_timeout(self):
        browser = ControlledBrowser("QA")
        case = BrowserCase(browser, {"url": "https://qa.example.com/login", "host": "qa.example.com",
                                     "sign_in_timeout_verdict": True}, {}, {})
        with (patch.object(case, "sign_in") as submit, patch.object(case, "observe", return_value=False),
              patch("project_browser.until", return_value=None),
              self.assertRaisesRegex(RuntimeError, "could not be verified")):
            case.sign_in_and_check(0, {"kind": "heading", "value": "Dashboard"})
        submit.assert_called_once()
        self.assertEqual(case.outcomes, {"step:0": "failed"})
        self.assertEqual(case.step_reasons, {"step:0": "sign_in_expected_result_missing"})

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
