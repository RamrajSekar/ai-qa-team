"""Portable action vocabulary for explicitly approved, human-readable steps."""
from dataclasses import dataclass
import re


VERSION = "project-actions-v2"
EXTENDED_VERSION = "project-actions-v3"
DROPDOWN_VERSION = "project-actions-v4"
PORTABLE_VERSIONS = {VERSION, EXTENDED_VERSION, DROPDOWN_VERSION}
MAX_TABLE_ROWS = 50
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

TABLE = rf'(?:table {TARGET}|the only visible table)'
COLUMN = quoted("column")
TABLE_CHECKS = (
    Phrase("table_column_equals", rf"In {TABLE}, every visible row has {VALUE} in column {COLUMN}",
           'In table "<exact accessible table name>", every visible row has "<exact text>" in column "<exact heading>"'),
    Phrase("table_row_count", rf"In {TABLE}, there are (?P<value>0|[1-9][0-9]?) visible data rows?",
           'In table "<exact accessible table name>", there are <known count from 0 to 50> visible data rows'),
)

CONTEXT_ACTIONS = (
    Phrase("enter_frame", rf'Enter iframe {TARGET}', 'Enter iframe "<exact accessible name or title>"'),
    Phrase("exit_frame", r"Return to the main document", "Return to the main document"),
    Phrase("switch_popup", rf"Switch to popup window at {VALUE}", 'Switch to popup window at "<same-site /path>"'),
    Phrase("return_window", r"Return to the main window", "Return to the main window"),
    Phrase("close_popup", r"Close the popup window", "Close the popup window"),
)

CONTEXT_CHECKS = (
    Phrase("popup_open", r"A single popup window is open", "A single popup window is open"),
)

DROPDOWN_ACTIONS = (
    Phrase("choose_dropdown_option", rf'Choose {VALUE} from dropdown {TARGET}',
           'Choose "<exact option>" from dropdown "<exact field label>"'),
)
DROPDOWN_CHECKS = (
    Phrase("dropdown_option_selected", rf'Option {VALUE} is selected in dropdown {TARGET}',
           'Option "<exact option>" is selected in dropdown "<exact field label>"'),
)

DROPDOWN_ASSIGNMENT = re.compile(
    r'Select (?P<quote>")?(?P<field>[^"=\r\n]+?)\s*=\s*(?P<option>[^"=\r\n]+?)(?(quote)") '
    r'in (?:the )?"(?P<label>[^"\r\n]+)" dropdown',
    re.IGNORECASE,
)


def dropdown_action_alias(text):
    text = text.strip().rstrip(".")
    selection = re.fullmatch(rf"Select {VALUE} in (?:the )?{TARGET} dropdown", text, re.IGNORECASE)
    if selection:
        return f'Choose "{selection["value"]}" from dropdown "{selection["target"]}"'
    assignment = DROPDOWN_ASSIGNMENT.fullmatch(text)
    if assignment and assignment["field"].strip() == assignment["label"]:
        return f'Choose "{assignment["option"].strip()}" from dropdown "{assignment["label"]}"'
    return None


def dropdown_check_alias(text):
    result = re.fullmatch(rf"Option {VALUE} is selected in (?:the )?{TARGET} dropdown",
                          text.strip().rstrip("."), re.IGNORECASE)
    return f'Option "{result["value"]}" is selected in dropdown "{result["target"]}"' if result else None


def portable_actions(version):
    if version == DROPDOWN_VERSION:
        return (*PORTABLE_ACTIONS, *CONTEXT_ACTIONS, *DROPDOWN_ACTIONS)
    return (*PORTABLE_ACTIONS, *CONTEXT_ACTIONS) if version == EXTENDED_VERSION else PORTABLE_ACTIONS


def portable_checks(version):
    if version == DROPDOWN_VERSION:
        return (*PORTABLE_CHECKS, *TABLE_CHECKS, *CONTEXT_CHECKS, *DROPDOWN_CHECKS)
    return (*PORTABLE_CHECKS, *TABLE_CHECKS, *CONTEXT_CHECKS) if version == EXTENDED_VERSION else PORTABLE_CHECKS


def requires_extended_library(rule):
    if rule is None:
        return False
    return (any(rule["kind"] == phrase.kind for phrase in (*TABLE_CHECKS, *CONTEXT_ACTIONS, *CONTEXT_CHECKS))
            or (rule["kind"] == "wait_until" and requires_extended_library(rule["condition"])))


def requires_dropdown_library(rule):
    return bool(rule and (rule["kind"] in {"choose_dropdown_option", "dropdown_option_selected"}
                          or (rule["kind"] == "wait_until" and requires_dropdown_library(rule["condition"]))))


def relative_view(value):
    return (re.fullmatch(r"/[A-Za-z0-9._~/-]{0,299}", value) is not None
            and not value.startswith("//") and not {".", ".."}.intersection(value.split("/")))


def approved_data(case):
    data = case.get("public_data") or {}
    entries = data.items() if isinstance(data, dict) else ((item.get("name"), item.get("value")) for item in data)
    return {name: value for name, value in entries if isinstance(name, str) and isinstance(value, str)
            and 0 < len(value) <= 200 and all(character.isprintable() for character in value)}


def match_phrase(text, phrases, data=None, *, checks=()):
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
        if phrase.kind in ("open_view", "view", "switch_popup") and not relative_view(values["value"]):
            return None
        if phrase.kind in ("scroll", "press_key"):
            values["value"] = values["value"].lower()
            if phrase.kind == "press_key" and values["value"] not in KEYS:
                return None
        if phrase.kind == "table_row_count":
            values["value"] = int(values["value"])
            if values["value"] > MAX_TABLE_ROWS:
                return None
        if "condition" in values:
            values["condition"] = match_phrase(values["condition"], checks, data)
            if values["condition"] is None:
                return None
        return {"kind": phrase.kind, **values}
    return None


def supported_wording(*, portable):
    sections = [("Actions", BASE_ACTIONS), ("Expected results and checks", BASE_CHECKS)]
    if portable:
        sections.extend((("Additional actions", PORTABLE_ACTIONS), ("Portable checks", PORTABLE_CHECKS),
                         ("Table checks", TABLE_CHECKS), ("Iframes and popup windows", (*CONTEXT_ACTIONS, *CONTEXT_CHECKS)),
                         ("Labeled dropdowns", (*DROPDOWN_ACTIONS, *DROPDOWN_CHECKS))))
    return "\n".join(f"{title}:\n" + "\n".join(f"- {phrase.wording}" for phrase in phrases if phrase.wording)
                     for title, phrases in sections)
