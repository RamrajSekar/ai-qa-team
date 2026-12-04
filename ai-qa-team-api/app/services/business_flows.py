"""Source-bound flow identities and checks of model-proposed step mappings."""
from collections import Counter

from app.models.business_flow import BusinessFlow, normalized
from app.services.approved_visual_run import digest

FLOW_PREFIX = "FLOW_"


def flow_claim_id(flow):
    return FLOW_PREFIX + digest([normalized(flow.title), *flow.scope()])


def flow_from_source(source):
    origin = source.get("origin") or {}
    if origin.get("kind") == "business_flow":
        return BusinessFlow.model_validate(origin["business_flow"])
    return None


def flows_conflict(first, second):
    if first.scope() != second.scope():
        return False
    first_steps = first.behavior()
    second_steps = second.behavior()
    first_actions = Counter(action for action, _ in first_steps)
    second_actions = Counter(action for action, _ in second_steps)
    common = {action for action, count in first_actions.items() if count == second_actions[action] == 1}
    first_shared = [step for step in first_steps if step[0] in common]
    second_shared = [step for step in second_steps if step[0] in common]
    return any(first_action != second_action or (first_result and second_result and first_result != second_result)
               for (first_action, first_result), (second_action, second_result) in zip(first_shared, second_shared))


async def sourced_flows(knowledge_service, project, knowledge):
    flows = {}
    for claim in (knowledge or {}).get("claims", []):
        if not claim["claim_id"].startswith(FLOW_PREFIX) or claim["epistemic_status"] != "expected":
            continue
        source = await knowledge_service.record("product_knowledge_sources", project, claim["source_id"])
        flow = flow_from_source(source)
        if flow and claim["claim_id"] == flow_claim_id(flow) and claim["statement"] == flow.evidence():
            flows[claim["claim_id"]] = flow
    return flows


def check_steps(flow, procedure, mappings):
    issues = []
    case_indices = [mapping.test_step for mapping in mappings]
    flow_indices = [mapping.flow_step for mapping in mappings]
    if (len(case_indices) != len(set(case_indices)) or len(flow_indices) != len(set(flow_indices))
            or any(index > len(procedure) for index in case_indices)
            or any(index > len(flow.steps) for index in flow_indices)):
        return [{"message": "The proposed step mapping contains duplicate or unavailable steps. Review the flow manually."}]
    if [item.flow_step for item in sorted(mappings, key=lambda item: item.test_step)] != sorted(flow_indices):
        issues.append({"message": "The mapped test steps are out of the approved flow order."})
    for index, approved in enumerate(flow.steps, 1):
        mapping = next((item for item in mappings if item.flow_step == index), None)
        if not mapping:
            issues.append({"flow_step": index, "message": f"Approved action is missing from the mapping: {approved.action}"})
            continue
        step = procedure[mapping.test_step - 1]
        if normalized(step.instruction) != normalized(approved.action):
            issues.append({"test_step": mapping.test_step, "flow_step": index,
                           "message": f"Compare the action with the approved step: {approved.action}"})
        if approved.expected and normalized(step.expected) != normalized(approved.expected):
            issues.append({"test_step": mapping.test_step, "flow_step": index,
                           "message": f"Compare the expected result with the approved step: {approved.expected}"})
    issues.extend({"test_step": index, "message": "This test step has no matching step in the selected flow."}
                  for index in range(1, len(procedure) + 1) if index not in case_indices)
    return issues
