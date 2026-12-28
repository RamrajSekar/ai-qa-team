"""Portable action vocabulary for explicitly approved, human-readable steps."""
from dataclasses import dataclass
import re


VERSION = "project-actions-v2"
KEY_NAMES = ("Enter", "Escape", "Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight")
KEYS = {name.lower() for name in KEY_NAMES}


@dataclass(frozen=True)
class Phrase:
    kind: str
    pattern: str
    wording: str | None
    fixed_value: str | None = None


def quoted(name):
    return rf'"(?P<{name}>[^"\r\n]{{1,150}})"'


TARGET = quoted("target")
VALUE = quoted("value")
DATA = quoted("data_name")

BASE_ACTIONS = (
    Phrase("open", r"(?:open the (?:configured )?environment url|open the login page|navigate to the login page|"
           r"go to the login page|navigate to the environment url)", "Open the environment URL"),
    Phrase("sign_in", r"(?:sign in|log in) (?:with|using) (?:the )?(?:selected )?environment (?:role|credentials)",
           "Sign in using the selected environment role"),
    Phrase("click", r'(?:click|select) (?:the )?"(?P<value>[^"\n]{1,100})"(?: button| link)?',
           'Click "<exact button or link label>"'),
)
BASE_CHECKS = (
    Phrase("title", r'(?:the )?(?:page title is|title is) "(?P<value>[^"\n]{1,150})"',
           'Page title is "<exact title>"'),
    Phrase("heading", r'(?:the )?"(?P<value>[^"\n]{1,150})" heading (?:is visible|is displayed|appears)',
           '"<exact heading>" heading is visible'),
    Phrase("heading", r"(?:the )?(?:orangehrm )?dashboard (?:loads|is visible|is displayed|appears)", None, "Dashboard"),
    Phrase("login_form", r"(?:the )?(?:orangehrm )?login (?:form|page) (?:is visible|is displayed|loads|appears)",
           "The login form is visible"),
)
PORTABLE_ACTIONS = (
    Phrase("open_view", rf"Open {VALUE}", 'Open "<same-site /path>"'),
    Phrase("activate", rf"Activate {TARGET}", 'Activate "<exact button, link or tab label>"'),
    Phrase("enter_data", rf"Enter data {DATA} in {TARGET}", 'Enter data "<public data name>" in "<exact field label>"'),
    Phrase("select_option", rf"Select {VALUE} in {TARGET}", 'Select "<exact option>" in "<exact native dropdown label>"'),
    Phrase("set_toggle", rf"Set toggle {TARGET} (?P<state>on|off)", 'Set toggle "<exact checkbox label>" on (or off)'),
    Phrase("press_key", rf"Press (?P<value>[A-Za-z]+) in {TARGET}",
           f'Press <{" / ".join(KEY_NAMES)}> in "<exact editable field label>"'),
    Phrase("scroll", r"Scroll (?P<value>up|down)", "Scroll up (or Scroll down)"),
    Phrase("wait_until", r"Wait until (?P<condition>.+)", "Wait until <one supported portable check>"),
)
PORTABLE_CHECKS = (
    Phrase("visible_text", rf"Text {VALUE} is visible", 'Text "<exact text>" is visible'),
    Phrase("hidden_text", rf"Text {VALUE} is no longer visible", 'Text "<exact text>" is no longer visible'),
    Phrase("field_data", rf"Field {TARGET} has data {DATA}", 'Field "<exact field label>" has data "<public data name>"'),
    Phrase("selected_option", rf"Option {VALUE} is selected in {TARGET}",
           'Option "<exact option>" is selected in "<exact native dropdown label>"'),
    Phrase("toggle_state", rf"Toggle {TARGET} is (?P<state>on|off)", 'Toggle "<exact checkbox label>" is on (or off)'),
    Phrase("control_state", rf"Control {TARGET} is (?P<state>enabled|disabled)",
           'Control "<exact control label>" is enabled (or disabled)'),
    Phrase("view", rf"View {VALUE} is open", 'View "<same-site /path>" is open'),
)


def relative_view(value):
    return (re.fullmatch(r"/[A-Za-z0-9._~/-]{0,299}", value) is not None
            and not value.startswith("//") and not {".", ".."}.intersection(value.split("/")))


def approved_data(case):
    data = case.get("public_data") or {}
    entries = data.items() if isinstance(data, dict) else ((item.get("name"), item.get("value")) for item in data)
    return {name: value for name, value in entries if isinstance(name, str) and isinstance(value, str)
            and 0 < len(value) <= 200 and all(character.isprintable() for character in value)}


def match_phrase(text, phrases, data=None):
    text = text.strip().rstrip(".")
    for phrase in phrases:
        match = re.fullmatch(phrase.pattern, text, re.IGNORECASE)
        if not match:
            continue
        values = match.groupdict()
        if phrase.fixed_value is not None:
            values["value"] = phrase.fixed_value
        if "state" in values:
            values["value"] = values.pop("state").lower() in ("on", "enabled")
        if "data_name" in values:
            name = values.pop("data_name")
            if data is None or name not in data:
                return None
            values["value"] = data[name]
        if phrase.kind in ("open_view", "view") and not relative_view(values["value"]):
            return None
        if phrase.kind in ("scroll", "press_key"):
            values["value"] = values["value"].lower()
            if phrase.kind == "press_key" and values["value"] not in KEYS:
                return None
        if "condition" in values:
            values["condition"] = match_phrase(values["condition"], PORTABLE_CHECKS, data)
            if values["condition"] is None:
                return None
        return {"kind": phrase.kind, **values}
    return None


def supported_wording(*, portable):
    sections = [("Actions", BASE_ACTIONS), ("Expected results and checks", BASE_CHECKS)]
    if portable:
        sections.extend((("Additional actions", PORTABLE_ACTIONS), ("Portable checks", PORTABLE_CHECKS)))
    return "\n".join(f"{title}:\n" + "\n".join(f"- {phrase.wording}" for phrase in phrases if phrase.wording)
                     for title, phrases in sections)
