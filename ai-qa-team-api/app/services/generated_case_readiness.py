"""Check AI-generated draft wording without inferring targets or requirements."""
import re
from copy import deepcopy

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
    for index, (step, compiled) in enumerate(zip(proposed["procedure"], original["steps"]), 1):
        if index in protected_steps:
            continue
        if not compiled["check"]:
            step["expected"] = wording_candidate(step["expected"], CHECK_ALIASES)
        if not compiled["action"]:
            instruction = wording_candidate(step["instruction"], ACTION_ALIASES)
            verification = re.fullmatch(r"Verify (?:that )?(.+)", instruction, flags=re.IGNORECASE)
            if verification and verification[1] == case["procedure"][index - 1]["expected"].strip().rstrip("."):
                instruction = "Wait until " + step["expected"]
            step["instruction"] = instruction
    for index, compiled in enumerate(original["assertions"]):
        if not compiled:
            proposed["assertions"][index] = wording_candidate(proposed["assertions"][index], CHECK_ALIASES)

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
