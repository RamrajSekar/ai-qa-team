"""Exercise the portable library against a credential-free browser fixture."""
import base64

from lab.sample import HTML
from project_browser import ACTION_LIBRARY, execute, failure_snapshot


HOST = "fixture.example"
ORIGIN = f"https://{HOST}"
PAGE = ORIGIN + "/sample"
FORM = HTML.replace(b"</main>", b"""
<h2 style="position:absolute;top:530px;left:450px;width:max-content">Orders</h2>
<input id="notice" type="checkbox" aria-label="Send notice" style="top:480px">
<button type="button" style="top:570px">Duplicate</button>
<button type="button" style="top:660px">Duplicate</button>
</main>""")


class FixtureRoute:
    """Map only the approved test destination to an embedded local document."""

    def __init__(self, browser):
        self.browser = browser
        self.data_url = "data:text/html;base64," + base64.b64encode(FORM).decode("ascii")

    def command(self, method, path, body=None):
        if path == "url" and method == "POST":
            if body["url"] != PAGE:
                raise RuntimeError("Fixture navigation denied")
            body = {"url": self.data_url}
        result = self.browser.command(method, path, body)
        if path == "url" and method == "GET" and result == self.data_url:
            return PAGE
        return result


def verify(browser):
    route = FixtureRoute(browser)
    ready = {"kind": "control_state", "target": "Confirm synthetic order", "value": True}
    steps = [
        ({"kind": "open_view", "value": "/sample"}, {"kind": "view", "value": "/sample"}),
        ({"kind": "enter_data", "target": "Synthetic name", "value": "Sample"},
         {"kind": "field_data", "target": "Synthetic name", "value": "Sample"}),
        ({"kind": "select_option", "target": "Plan", "value": "Plus ($20)"},
         {"kind": "selected_option", "target": "Plan", "value": "Plus ($20)"}),
        ({"kind": "set_toggle", "target": "Send notice", "value": True},
         {"kind": "toggle_state", "target": "Send notice", "value": True}),
        ({"kind": "press_key", "target": "Synthetic name", "value": "tab"}, ready),
        ({"kind": "wait_until", "condition": ready}, {"kind": "hidden_text", "value": "Confirmed: Sample / $20"}),
        ({"kind": "scroll", "value": "down"}, ready),
        ({"kind": "activate", "target": "Confirm synthetic order"},
         {"kind": "visible_text", "value": "Confirmed: Sample / $20"}),
    ]
    for procedure, final_state in ((steps, "passed"), ([
            ({"kind": "activate", "target": "Duplicate"}, {"kind": "view", "value": "/sample"}),
    ], "blocked")):
        plan = {"action_library": ACTION_LIBRARY, "steps": [{"action": action, "check": check}
            for action, check in procedure], "assertions": []}
        results = {f"step:{index}": "not_run" for index in range(len(procedure))}
        execute(route, {"url": PAGE, "host": HOST, "plan": plan}, results)
        if any(state != final_state for state in results.values()):
            print("Controlled action results:", ", ".join(f"{step} {state}" for step, state in results.items()))
            raise RuntimeError("Portable action capability check did not meet expectations")
    plan = {"action_library": ACTION_LIBRARY, "assertions": [], "steps": [
        {"action": {"kind": "open_view", "value": "/sample"}, "check": {"kind": "heading", "value": "Orders"}},
        {"action": {"kind": "activate", "target": "Confirm synthetic order"}, "check": {"kind": "title", "value": "Wrong title"}},
    ]}
    payload = {"url": PAGE, "host": HOST, "browser": "browserstack", "plan": plan, "capture_failure_snapshot": True}
    outcomes = {"step:0": "not_run", "step:1": "not_run"}
    execute(route, payload, outcomes)
    snapshot = failure_snapshot(route, payload, outcomes)
    if not snapshot or snapshot["step"] != "step:1" or not base64.b64decode(snapshot["png"]).startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError("Controlled BrowserStack failure crop was not captured")
    print("BrowserStack captured a bounded approved heading for the failed step.")
