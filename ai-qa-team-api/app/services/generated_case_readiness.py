"""Check AI-generated draft wording without inferring targets or requirements."""
import re
from copy import deepcopy

from app.services.project_actions import DROPDOWN_VERSION, dropdown_action_alias, dropdown_check_alias
from app.services.project_browser_plan import compile_case


LITERAL = r'"([^"\r\n]+)"'
ACTION_ALIASES = (
    (rf"(?:Navigate|Go) to {LITERAL}", r'Open "\1"'),
    (rf"Select {LITERAL} in (?:the )?{LITERAL} native dropdown", r'Select "\1" in "\2"'),
)
CHECK_ALIASES = (
    (rf"(?:The )?page title equals {LITERAL}", r'Page title is "\1"'),
    (rf'(?:The )?heading {LITERAL} (?:is (?:visible|displayed)|appears)', r'"\1" heading is visible'),
    (rf'(?:The )?text {LITERAL} (?:is displayed|appears)', r'Text "\1" is visible'),
    (rf"Option {LITERAL} is selected in (?:the )?{LITERAL} native dropdown", r'Option "\1" is selected in "\2"'),
)


def wording_candidate(text, aliases):
    wording = text.strip().rstrip(".")
    if '"' not in wording:
        wording = re.sub(r'“([^"“”\r\n]+)”', r'"\1"', wording)
    for source, replacement in aliases:
        if re.fullmatch(source, wording, flags=re.IGNORECASE):
            return re.sub(source, replacement, wording, count=1, flags=re.IGNORECASE)
    return wording


def check_generated_case(case, *, action_library, protected_steps=()):
    original, _ = compile_case(case, action_library=action_library)
    proposed = deepcopy(case)
    dropdowns = action_library == DROPDOWN_VERSION
    for index, (step, compiled) in enumerate(zip(proposed["procedure"], original["steps"]), 1):
        if index in protected_steps:
            continue
        if not compiled["check"]:
            step["expected"] = wording_candidate(step["expected"], CHECK_ALIASES)
        if dropdowns:
            step["expected"] = dropdown_check_alias(step["expected"]) or step["expected"]
            step["instruction"] = dropdown_action_alias(step["instruction"]) or step["instruction"]
        if not compiled["action"]:
            instruction = wording_candidate(step["instruction"], ACTION_ALIASES)
            if dropdowns:
                instruction = dropdown_action_alias(instruction) or instruction
            verification = re.fullmatch(r"Verify (?:that )?(.+)", instruction, flags=re.IGNORECASE)
            if verification and verification[1] == case["procedure"][index - 1]["expected"].strip().rstrip("."):
                instruction = "Wait until " + step["expected"]
            step["instruction"] = instruction
    for index, compiled in enumerate(original["assertions"]):
        if not compiled:
            proposed["assertions"][index] = wording_candidate(proposed["assertions"][index], CHECK_ALIASES)
        if dropdowns:
            proposed["assertions"][index] = dropdown_check_alias(proposed["assertions"][index]) or proposed["assertions"][index]

    checked, _ = compile_case(proposed, action_library=action_library)
    repaired = 0
    for step, candidate, compiled in zip(case["procedure"], proposed["procedure"], checked["steps"]):
        for field, operation in (("instruction", "action"), ("expected", "check")):
            if compiled[operation] and step[field] != candidate[field]:
                step[field] = candidate[field]
                repaired += 1
    for index, compiled in enumerate(checked["assertions"]):
        if compiled and case["assertions"][index] != proposed["assertions"][index]:
            case["assertions"][index] = proposed["assertions"][index]
            repaired += 1

    _, issues = compile_case(case, action_library=action_library)
    return {"status": "needs_manual" if issues else "supported_wording",
            "wording_fixes": repaired, "issues": issues}


def step_replacements(case, plan, issues, *, action_library):
    """Offer wording fixes without changing the checked draft or inferring a result."""
    proposed = deepcopy(case)
    check_generated_case(proposed, action_library=action_library)
    replacements = []
    for index, (step, compiled, proposed_step) in enumerate(
        zip(case["procedure"], plan["steps"], proposed["procedure"])
    ):
        for field, operation, label in (("instruction", "action", "action"), ("expected", "check", "expected result")):
            issue = f"Step {index + 1}: {label} is unsupported."
            sign_in_issue = f"Step {index + 1}: sign-in needs an expected result from after authentication."
            if field == "expected" and sign_in_issue in issues:
                issue = sign_in_issue
            elif compiled[operation] is not None or issue not in issues:
                continue
            suggestion = proposed_step[field] if proposed_step[field] != step[field] else None
            replacements.append({"step_index": index, "field": field, "issue": issue, "suggestion": suggestion})
    return replacements
