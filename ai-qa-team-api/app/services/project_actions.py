"""Portable action vocabulary for explicitly approved, human-readable steps."""
import re


VERSION = "project-actions-v2"
QUOTED = r'"([^"\r\n]{1,150})"'
KEYS = {"enter", "escape", "tab", "arrowup", "arrowdown", "arrowleft", "arrowright"}


def relative_view(value):
    return (re.fullmatch(r"/[A-Za-z0-9._~/-]{0,299}", value) is not None
            and not value.startswith("//") and not {".", ".."}.intersection(value.split("/")))


def approved_data(case):
    data = case.get("public_data") or {}
    entries = data.items() if isinstance(data, dict) else ((item.get("name"), item.get("value")) for item in data)
    return {name: value for name, value in entries if isinstance(name, str) and isinstance(value, str)
            and 0 < len(value) <= 200 and all(character.isprintable() for character in value)}


def compile_check(text, data):
    text = text.strip().rstrip(".")
    if match := re.fullmatch(rf'Text {QUOTED} is (visible|no longer visible)', text, re.IGNORECASE):
        return {"kind": "visible_text" if match[2].lower() == "visible" else "hidden_text", "value": match[1]}
    if match := re.fullmatch(rf'Field {QUOTED} has data {QUOTED}', text, re.IGNORECASE):
        if match[2] in data:
            return {"kind": "field_data", "target": match[1], "value": data[match[2]]}
    if match := re.fullmatch(rf'Option {QUOTED} is selected in {QUOTED}', text, re.IGNORECASE):
        return {"kind": "selected_option", "target": match[2], "value": match[1]}
    if match := re.fullmatch(rf'Toggle {QUOTED} is (on|off)', text, re.IGNORECASE):
        return {"kind": "toggle_state", "target": match[1], "value": match[2].lower() == "on"}
    if match := re.fullmatch(rf'Control {QUOTED} is (enabled|disabled)', text, re.IGNORECASE):
        return {"kind": "control_state", "target": match[1], "value": match[2].lower() == "enabled"}
    if match := re.fullmatch(rf'View {QUOTED} is open', text, re.IGNORECASE):
        if relative_view(match[1]):
            return {"kind": "view", "value": match[1]}
    return None


def compile_action(text, data):
    text = text.strip().rstrip(".")
    if match := re.fullmatch(rf'Open {QUOTED}', text, re.IGNORECASE):
        if relative_view(match[1]):
            return {"kind": "open_view", "value": match[1]}
    if match := re.fullmatch(rf'Activate {QUOTED}', text, re.IGNORECASE):
        return {"kind": "activate", "target": match[1]}
    if match := re.fullmatch(rf'Enter data {QUOTED} in {QUOTED}', text, re.IGNORECASE):
        if match[1] in data:
            return {"kind": "enter_data", "target": match[2], "value": data[match[1]]}
    if match := re.fullmatch(rf'Select {QUOTED} in {QUOTED}', text, re.IGNORECASE):
        return {"kind": "select_option", "target": match[2], "value": match[1]}
    if match := re.fullmatch(rf'Set toggle {QUOTED} (on|off)', text, re.IGNORECASE):
        return {"kind": "set_toggle", "target": match[1], "value": match[2].lower() == "on"}
    if match := re.fullmatch(rf'Press ([A-Za-z]+) in {QUOTED}', text, re.IGNORECASE):
        if match[1].lower() in KEYS:
            return {"kind": "press_key", "target": match[2], "value": match[1].lower()}
    if match := re.fullmatch(r'Scroll (up|down)', text, re.IGNORECASE):
        return {"kind": "scroll", "value": match[1].lower()}
    if match := re.fullmatch(r'Wait until (.+)', text, re.IGNORECASE):
        if condition := compile_check(match[1], data):
            return {"kind": "wait_until", "condition": condition}
    return None
