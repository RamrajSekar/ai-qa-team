"""Resolve labeled single-select controls through fixed WebDriver queries."""
import re
from time import monotonic
from urllib.parse import quote

from orangehrm_pilot import ELEMENT_KEY, until


COMBOBOX = "[role='combobox']:not(input):not(textarea),button[aria-haspopup='listbox']"
NATIVE = "select:not([multiple])"
OXD_TRIGGER = ".oxd-select-text"
OPTIONS = "[role='option']"


class DropdownStepError(RuntimeError):
    pass


def matches(case, path, using, selector, label=None, *, accessible=False):
    elements = case.browser.command("POST", path, {"using": using, "value": selector})
    if len(elements) > 80:
        return None
    found = []
    deadline = monotonic() + 4
    for item in elements:
        if monotonic() >= deadline:
            return None
        candidate = "element/" + quote(item[ELEMENT_KEY], safe="")
        if not case.browser.command("GET", f"{candidate}/displayed"):
            continue
        if label is None or case.browser.command("GET", f"{candidate}/{'computedlabel' if accessible else 'text'}").strip() == label:
            found.append(candidate)
    return found


def resolve(case, label):
    """Return a unique named native/ARIA control or a label-scoped OXD control."""
    named = matches(case, "elements", "css selector", f"{NATIVE},{COMBOBOX}", label, accessible=True)
    if named is None or len(named) > 1:
        return None
    labels = matches(case, "elements", "css selector", "label", label)
    if labels is None or len(labels) > 1:
        return None
    scope = None
    if labels:
        group = matches(case, f"{labels[0]}/elements", "xpath", "./../following-sibling::*[1]")
        if group and len(group) == 1:
            scope = group[0]
            triggers = matches(case, f"{scope}/elements", "css selector", OXD_TRIGGER)
            if triggers is None or len(triggers) > 1:
                return None
            named = list(dict.fromkeys([*named, *triggers]))
    if len(named) != 1:
        return None
    control = named[0]
    tag = case.browser.command("GET", f"{control}/name")
    return control, tag == "select", scope


def selected(case, dropdown, label, expected):
    control, native, _ = dropdown
    if native:
        option = case.option(label, expected)
        return case.browser.command("GET", f"{option}/selected") is True if option else None
    return case.browser.command("GET", f"{control}/text").strip() == expected


def popup_lists(case, dropdown):
    control, _, scope = dropdown
    owner = case.browser.command("GET", f"{control}/attribute/aria-controls")
    if owner and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", owner):
        return matches(case, "elements", "css selector", f'[role="listbox"][id="{owner}"]')
    if not owner and scope:
        return matches(case, f"{scope}/elements", "css selector", "[role='listbox']")
    return None


def popup_option(case, dropdown, value):
    lists = popup_lists(case, dropdown)
    if not lists or len(lists) != 1:
        return None
    options = matches(case, f"{lists[0]}/elements", "css selector", OPTIONS, value)
    if options is None or len(options) != 1 or not case.enabled(options[0]):
        return None
    return options[0]


def choose(case, label, value):
    def actionable_dropdown():
        candidate = resolve(case, label)
        return candidate if candidate and case.enabled(candidate[0]) else None

    dropdown = until(actionable_dropdown)
    if not dropdown:
        candidate = resolve(case, label)
        if candidate and not case.enabled(candidate[0]):
            raise DropdownStepError("control_disabled")
        raise DropdownStepError("dropdown_target_unavailable")
    control, native, _ = dropdown
    if selected(case, dropdown, label, value) is True:
        return True
    if not native:
        lists = popup_lists(case, dropdown)
        expanded = case.browser.command("GET", f"{control}/attribute/aria-expanded")
        if (lists is None and expanded != "false") or (lists and len(lists) != 1):
            raise DropdownStepError("dropdown_option_unavailable")
        case.origin_check()
        if not lists and expanded != "true":
            case.browser.command("POST", f"{control}/click", {})
    option = until(lambda: case.option(label, value) if native else popup_option(case, dropdown, value))
    if not option or not case.enabled(option):
        raise DropdownStepError("dropdown_option_unavailable")
    case.origin_check()
    case.browser.command("POST", f"{option}/click", {})

    def observed():
        case.origin_check()
        current = resolve(case, label)
        return current and selected(case, current, label, value)

    if until(observed):
        return True
    if observed() is False:
        raise DropdownStepError("dropdown_selection_not_observed")
    raise DropdownStepError("dropdown_observation_unavailable")
