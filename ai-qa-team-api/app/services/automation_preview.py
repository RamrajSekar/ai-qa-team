"""Read-only preview for the first OrangeHRM pilot, separate from run admission."""
import re

from fastapi import HTTPException

from app.services.test_results import TestResults


LOGIN_URL = "https://opensource-demo.orangehrmlive.com/web/index.php/auth/login"

# Match only the supported intents. Unmatched approved text stays visible for review.
ACTION_PROPOSALS = (
    (r"(?:open|navigate to|go to) (?:the )?(?:orangehrm )?login page", ("Open the configured login page",)),
    (r"enter (?:the )?(?:orangehrm )?username", ("Enter the environment username in Username",)),
    (r"enter (?:the )?(?:orangehrm )?password", ("Enter the environment password in Password",)),
    (r"enter (?:the )?(?:orangehrm )?username and password", (
        "Enter the environment username in Username", "Enter the environment password in Password",
    )),
    (r"(?:click|select) (?:the )?login(?: button)?", ("Click Login",)),
    (r"(?:sign in|log in)(?: to orangehrm)?(?: (?:with|using) (?:the )?(?:selected )?environment (?:role|credentials))?", (
        "Enter the environment username in Username", "Enter the environment password in Password", "Click Login",
    )),
)

CHECK_PROPOSALS = (
    (r"(?:the )?(?:orangehrm )?login (?:page|form) (?:is (?:visible|displayed)|loads|appears)", "Login form is visible"),
    (r"(?:the )?(?:orangehrm )?dashboard (?:is (?:visible|displayed)|loads|appears)", "Dashboard heading is visible"),
    (r"(?:the )?user is redirected to (?:the )?(?:orangehrm )?dashboard", "Dashboard heading is visible"),
)


def proposal(text, options):
    normalized = " ".join(text.lower().split()).rstrip(".")
    return next((value for pattern, value in options if re.fullmatch(pattern, normalized)), None)


async def orangehrm_preview(db, project_id, testcase_id, environment_id):
    version, _ = await TestResults(db).eligible(project_id, testcase_id)
    if not version:
        raise HTTPException(409, "Approve the current test case before previewing automation.")

    environment = await db["environments"].find_one(
        {"project_id": project_id, "env_id": environment_id}, {"_id": 0, "base_url": 1, "revision": 1},
    )
    if not environment:
        raise HTTPException(404, "Test environment not found in this project.")
    target_url = environment.get("base_url")
    if target_url != LOGIN_URL:
        raise HTTPException(422, "Select a test environment configured with the OrangeHRM demo login URL.")

    case = version["case"]
    return {
        "schema_version": "orangehrm-preview-v1",
        "execution_ready": False,
        "version_id": version["version_id"],
        "title": case["title"],
        "target_url": target_url,
        "environment_revision": environment.get("revision", 1),
        "has_cleanup": any(case.get("cleanup", [])),
        "steps": [{"action": step["instruction"], "expected": step["expected"],
                   "proposed_actions": proposal(step["instruction"], ACTION_PROPOSALS) or (),
                   "proposed_check": proposal(step["expected"], CHECK_PROPOSALS)} for step in case["procedure"]],
        "additional_expectations": [{"expected": item, "proposed_check": proposal(item, CHECK_PROPOSALS)}
                                    for item in case.get("assertions", [])],
    }
