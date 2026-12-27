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
    text = text.strip().rstrip(".")
    match = re.fullmatch(r'(?:the )?(?:page title is|title is) "([^"\n]{1,150})"', text, re.IGNORECASE)
    if match:
        return {"kind": "title", "value": match[1]}
    match = re.fullmatch(r'(?:the )?"([^"\n]{1,150})" heading (?:is visible|is displayed|appears)', text, re.IGNORECASE)
    if match:
        return {"kind": "heading", "value": match[1]}
    if re.fullmatch(r"(?:the )?(?:orangehrm )?dashboard (?:loads|is visible|is displayed|appears)", text, re.IGNORECASE):
        return {"kind": "heading", "value": "Dashboard"}
    if re.fullmatch(r"(?:the )?(?:orangehrm )?login (?:form|page) (?:is visible|is displayed|loads|appears)", text, re.IGNORECASE):
        return {"kind": "login_form"}
    return None


def action(text, url, host):
    text = text.strip().rstrip(".")
    lower = text.lower()
    if lower in {"open the environment url", "open the configured environment url", "open the login page",
                 "navigate to the login page", "go to the login page", "navigate to the environment url"} or text in {f"Open {url}", f"Navigate to {url}"}:
        return {"kind": "open"}
    if "orangehrm" in host and lower == "open the orangehrm login page":
        return {"kind": "open"}
    if re.fullmatch(r"(?:sign in|log in) (?:with|using) (?:the )?(?:selected )?environment (?:role|credentials)", lower):
        return {"kind": "sign_in"}
    match = re.fullmatch(r'(?:click|select) (?:the )?"([^"\n]{1,100})"(?: button| link)?', text, re.IGNORECASE)
    if match:
        return {"kind": "click", "value": match[1]}
    return None


def compile_case(case, url, host, role, *, action_library=None):
    portable = action_library == project_actions.VERSION
    data = project_actions.approved_data(case) if portable else {}
    steps, issues = [], []
    uses_portable = False
    for index, step in enumerate(case.get("procedure", []), 1):
        operation = action(step["instruction"], url, host)
        assertion = check(step["expected"])
        if portable:
            if not operation:
                operation = project_actions.compile_action(step["instruction"], data)
                uses_portable |= operation is not None
            if not assertion:
                assertion = project_actions.compile_check(step["expected"], data)
                uses_portable |= assertion is not None
        if not operation:
            issues.append(f"Step {index}: action is unsupported.")
        if not assertion:
            issues.append(f"Step {index}: expected result is unsupported.")
        if operation and operation["kind"] == "sign_in" and not role:
            issues.append(f"Step {index}: select a saved credential role.")
        steps.append({"action": operation, "check": assertion})
    if not steps:
        issues.append("No approved test steps are available.")
    extra = []
    for index, assertion in enumerate(case.get("assertions", []), 1):
        compiled = check(assertion)
        if not compiled and portable:
            compiled = project_actions.compile_check(assertion, data)
            uses_portable |= compiled is not None
        if not compiled:
            issues.append(f"Additional expectation {index}: check is unsupported.")
        extra.append(compiled)
    if case.get("cleanup"):
        issues.append("This case includes cleanup steps that require manual execution.")
    plan = {"steps": steps, "assertions": extra}
    if uses_portable:
        plan["action_library"] = action_library
    return plan, issues
