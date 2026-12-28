"""Compile only explicit, currently supported approved browser actions and checks."""
import re
from urllib.parse import urlsplit

from fastapi import HTTPException

from app.config import settings
from app.services import project_actions


POLICY = "project-browser-v1"


def available():
    return (settings.features.project_automation and settings.features.manual_test_results
            and settings.features.test_generation
            and settings.app_env.lower() in {"development", "local", "test", "production", "prod"}
            and not settings.features.platform_customer_deletion)


def require_available():
    if not available():
        raise HTTPException(403, "Project automation is unavailable in this deployment.")


def enabled_action_library():
    return project_actions.DROPDOWN_VERSION if settings.features.project_action_library else None


def target_host(url):
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if (parsed.scheme != "https" or parsed.port is not None or parsed.netloc != host or parsed.query
                or parsed.fragment or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,250}\.[a-z]{2,63}", host)
                or any(char.isspace() or ord(char) < 32 for char in url)
                or "\\" in url or host.endswith((".local", ".internal", ".localhost", ".onion"))):
            raise ValueError()
        return host
    except (ValueError, TypeError):
        raise HTTPException(422, "Use a saved public HTTPS environment URL without credentials, a custom port, or a query string.") from None


def check(text):
    return project_actions.match_phrase(text, project_actions.BASE_CHECKS)


def action(text, url, host):
    normalized = text.strip().rstrip(".")
    if url and (normalized in {f"Open {url}", f"Navigate to {url}"}
                or ("orangehrm" in (host or "") and normalized.lower() == "open the orangehrm login page")):
        return {"kind": "open"}
    return project_actions.match_phrase(text, project_actions.BASE_ACTIONS)


def compile_case(case, url=None, host=None, role=None, *, action_library=None):
    """Without an environment URL, check the portable wording only."""
    portable = action_library in project_actions.PORTABLE_VERSIONS
    actions = project_actions.portable_actions(action_library)
    checks = project_actions.portable_checks(action_library)
    data = project_actions.approved_data(case) if portable else {}
    dropdowns = action_library == project_actions.DROPDOWN_VERSION

    def compile_check(text):
        base = check(text)
        if base or not portable:
            return base, False
        normalized = (project_actions.dropdown_check_alias(text) or text) if dropdowns else text
        compiled = project_actions.match_phrase(normalized, checks, data)
        return compiled, compiled is not None

    steps, issues = [], []
    uses_portable = False
    for index, step in enumerate(case.get("procedure", []), 1):
        operation = action(step["instruction"], url, host)
        assertion, portable_check = compile_check(step["expected"])
        uses_portable |= portable_check
        if portable:
            if not operation:
                instruction = step["instruction"]
                if dropdowns:
                    instruction = project_actions.dropdown_action_alias(instruction) or instruction
                operation = project_actions.match_phrase(instruction, actions, data, checks=checks)
                uses_portable |= operation is not None
        if not operation:
            issues.append(f"Step {index}: action is unsupported.")
        if not assertion:
            issues.append(f"Step {index}: expected result is unsupported.")
        if url is not None and operation and operation["kind"] == "sign_in" and not role:
            issues.append(f"Step {index}: select a saved credential role.")
        if (dropdowns and operation and operation["kind"] == "sign_in"
                and assertion and assertion["kind"] == "login_form"):
            issues.append(f"Step {index}: sign-in needs an expected result from after authentication.")
        steps.append({"action": operation, "check": assertion})
    if not steps:
        issues.append("No approved test steps are available.")
    extra = []
    for index, assertion in enumerate(case.get("assertions", []), 1):
        compiled, portable_check = compile_check(assertion)
        uses_portable |= portable_check
        if not compiled:
            issues.append(f"Additional expectation {index}: check is unsupported.")
        extra.append(compiled)
    if case.get("cleanup"):
        issues.append("This case includes cleanup steps that require manual execution.")
    plan = {"steps": steps, "assertions": extra}
    if uses_portable:
        instructions = extra + [rule for step in steps for rule in (step["action"], step["check"])]
        if any(project_actions.requires_dropdown_library(rule) for rule in instructions):
            plan["action_library"] = project_actions.DROPDOWN_VERSION
        elif any(project_actions.requires_extended_library(rule) for rule in instructions):
            plan["action_library"] = project_actions.EXTENDED_VERSION
        else:
            plan["action_library"] = project_actions.VERSION
    return plan, issues
