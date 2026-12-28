from fastapi import HTTPException

from app.models.test_design import ScenarioIntents, DesignedTestCases
from app.models.business_flow import normalized
from app.services.ai.ai_usage_policy import AIOperation
from app.services.product_knowledge import ProductKnowledge
from app.services.business_flows import check_steps, sourced_flows
from app.services.generated_case_readiness import check_generated_case
from app.services.project_actions import supported_wording
from app.services.project_browser_plan import available as project_automation_available, enabled_action_library
from app.utils.feature_flags import require_features


CRITERIA_REFERENCE_INSTRUCTIONS = (
    "For acceptance_criteria_refs, choose IDs from acceptance_criteria_options. "
    "The server expands those IDs to exact approved excerpts. "
    "Cite only criteria that support the draft. Never paraphrase or invent a citation. "
)

TEST_CASE_INSTRUCTIONS = (
    CRITERIA_REFERENCE_INSTRUCTIONS + "Match the requested complexity within the approved scenario and requirements. "
    "Basic covers a focused check; Medium combines relevant conditions; Advanced covers multi-step or edge conditions only when supported. "
    "Never invent behavior, data constraints or expectations to increase complexity. Return fewer distinct cases when the approved scope is limited. "
    "When an approved business flow matches the scenario's role, conditions, and outcome, select its ID in business_flow_claim_id. "
    "Copy the applicable ordered actions and any stated expected results as written. "
    "Use the approved story and scenario as the authority for expected results. "
    "If the flow disagrees with them, omit the conflicting flow and flag the gap for review without inventing behavior. "
    "Map each copied flow step to its test procedure step in business_flow_steps using one-based indices, and cite the flow in rule_references. "
    "If no flow clearly applies, return null and an empty mapping. Do not force the happy path onto a negative or exception case."
)


def test_case_instructions():
    if not project_automation_available():
        return TEST_CASE_INSTRUCTIONS
    portable = enabled_action_library() is not None
    return TEST_CASE_INSTRUCTIONS + (
        "\nWrite one readable action and one independently observable expected result per test step. "
        "Use the following enabled automation phrases wherever the approved inputs support them. "
        "Replace angle-bracket placeholders with grounded values, keep the double quotes, and choose one option where alternatives are shown. "
        "Use exact labels and observations from the approved inputs. Use public_data names for ordinary field values, and the selected "
        "environment role for sign-in. Never invent page paths, selectors, labels, credential values, or checks. "
        "Preserve verbatim steps mapped to an approved business flow. Leave cleanup empty unless the approved inputs require cleanup. "
        "Put a table or page check in the expected result of the action that should produce it. Keep unsupported steps or essential cleanup in natural language for "
        "manual review rather than dropping coverage or claiming readiness. Use the same check wording for additional assertions where supported. "
        "When there is no distinct approved assertion, repeat the exact expected check from the relevant step in assertions. "
        "Do not add a free-form restatement of that check. "
        "Automation readiness and human approval are confirmed separately.\n"
        + supported_wording(portable=portable)
        + ((
            "\nTable checks apply to visible data rows on the current page. Use the exact accessible table name. "
            "Use \"the only visible table\" in place of \"table <name>\" only when the approved inputs support a single visible table. "
            "Use an exact column heading and expected cell text for filtered results. A matching count alone cannot verify filtering or reset. "
            "Only use a numeric row count when fixed by the approved inputs. Keep dynamic totals, unseen pages and other unsupported expectations for manual review. "
            "Write setup in order: open the saved environment, verify the initial page, sign in when required, verify the post-sign-in view, "
            "and navigate to the feature before interacting. Never expect a login form after successful sign-in. "
            "For a dropdown use Choose \"<exact option>\" from dropdown \"<exact field label>\" and its matching selection check. "
            "Keep the option and field label separate. Use the native wording only when a native select is established. "
            "For a Reset test, first set a filter and verify that it took effect. Keep one independently verifiable result per step. "
            "For an iframe, use its approved accessible name or title, check content inside it and return to the main document before "
            "navigating or switching windows. For a separate popup window, open it through the approved action first, then switch using "
            "its approved same-site path. Check content there before returning or closing it. Use ordinary controls and checks for an "
            "in-page dialog. Keep nested frames, browser alerts, and credential entry inside frames or popups for manual review."
        ) if portable else "")
    )


class KnowledgeTestDesign:
    def __init__(self, database, usage=None):
        self.knowledge = ProductKnowledge(database, usage)

    @staticmethod
    def references(item, story, knowledge):
        criteria = story.get("acceptance_criteria") or ""
        rules = {claim["claim_id"] for claim in knowledge["claims"] if claim["epistemic_status"] == "expected"}
        if any(not quote.strip() or quote not in criteria for quote in item.acceptance_criteria_refs):
            raise HTTPException(502, "Generated coverage must cite exact acceptance criteria.")
        if set(item.rule_references) - rules:
            raise HTTPException(502, "Generated expectations cited an unavailable approved rule.")

    @staticmethod
    def criteria_options(story):
        excerpts = [line.strip() for line in (story.get("acceptance_criteria") or "").splitlines() if line.strip()]
        return {f"criterion:{index}": excerpt for index, excerpt in enumerate(excerpts, 1)}

    def resolve_generated_references(self, item, story, knowledge, options):
        criteria = story.get("acceptance_criteria") or ""
        references = []
        for reference in item.acceptance_criteria_refs:
            reference = reference.strip()
            excerpt = options.get(reference)
            if excerpt is None and reference and not reference.startswith("criterion:"):
                excerpt = reference if reference in criteria else self.knowledge.source_excerpt(reference, criteria)
            if not excerpt:
                raise HTTPException(502, "AI returned an unsupported acceptance-criteria citation. No drafts were saved.")
            references.append(excerpt)
        item.acceptance_criteria_refs = list(dict.fromkeys(references))
        self.references(item, story, knowledge)

    async def scenarios(self, project, user, story, count, complexity, requirements_context_id=None, approved_story=False):
        require_features("product_knowledge", "story_analysis", "scenario_generation")
        story = await self.knowledge.story(project, story["story_id"])
        if approved_story:
            if requirements_context_id:raise HTTPException(422,"Choose one approved story context.")
            from app.services.approved_story_context import ApprovedStoryContext
            context=await ApprovedStoryContext(self.knowledge.db).prepare(project,story["story_id"])
        else:
            context = await self.knowledge.generation_context(project, story["story_id"], requirements_context_id)
        story = context.get("requirements_story", story)
        from app.services.scenario_coverage import ScenarioCoverage
        coverage = ScenarioCoverage(self.knowledge.db)
        prior = await coverage.for_context(project, story, context)
        options = self.criteria_options(story)
        covered = {row["criterion"] for row in prior["criteria"] if row["covered"]}
        options = {key: excerpt for key, excerpt in options.items() if excerpt not in covered}
        if covered and not options:
            return [], context
        instructions = CRITERIA_REFERENCE_INSTRUCTIONS
        prompt_story, prompt_context = story, context
        if covered:
            prompt_story = {**story, "acceptance_criteria": "\n".join(dict.fromkeys(options.values()))}
            prompt_context = {**context, "requirements_story": prompt_story}
            instructions += (
                "Generate coverage only for the uncovered criteria in acceptance_criteria_options. "
                "Use other story and knowledge details as background. Do not create scenarios for already covered criteria."
            )
        result = await self.knowledge.ai(AIOperation.SCENARIO_DESIGN, project, user,
            {"story": prompt_story, "approved_context": prompt_context, "acceptance_criteria_options": options,
             "requested_count": count, "complexity": complexity}, ScenarioIntents,
            "scenario_design_v1", story_id=story["story_id"], task_instructions=instructions)
        items = result.scenarios[:count]
        if len({item.title.strip().lower() for item in items}) != len(items):
            raise HTTPException(502, "AI returned duplicate scenario intents. No scenarios were saved.")
        for item in items:
            self.resolve_generated_references(item, story, context["knowledge"], options)
            if covered and set(item.acceptance_criteria_refs) - set(options.values()):
                raise HTTPException(502, "AI cited acceptance criteria outside the uncovered scope. No drafts were saved.")
        if approved_story:
            await ApprovedStoryContext(self.knowledge.db).resolve(project,story["story_id"],context["requirements_context_id"])
        current = await coverage.for_context(project, story, context)
        if {row["criterion"] for row in current["criteria"] if row["covered"]} != covered:
            raise HTTPException(409, "Scenario coverage changed during generation. No drafts were saved. Refresh coverage before trying again.")
        return [item.model_dump() for item in items], context

    async def testcases(self, project, user, scenario, count, *, complexity="basic"):
        if complexity not in ("basic", "medium", "advanced"):
            raise HTTPException(422, "Unsupported test case complexity.")
        require_features("product_knowledge", "story_analysis", "test_generation")
        context = await self.knowledge.generation_context(project, scenario["story_id"], scenario.get("requirements_context_id"))
        if (scenario.get("requirements_context_id") != context.get("requirements_context_id")
                or scenario.get("requirements_context_digest") != context.get("requirements_context_digest")
                or scenario.get("knowledge_version_id") != context["knowledge"]["version_id"]
                or scenario.get("story_analysis_id") != context["analysis"]["analysis_id"]):
            raise HTTPException(409, "Scenario knowledge or analysis changed. Review a successor scenario before test design.")
        story = await self.knowledge.story(project, scenario["story_id"])
        story = context.get("requirements_story", story)
        options = self.criteria_options(story)
        flows = await sourced_flows(self.knowledge, project, context["knowledge"])
        scenario_flows = set(scenario.get("rule_references") or []) & flows.keys()
        result = await self.knowledge.ai(AIOperation.TEST_DESIGN, project, user,
            {"story": story, "scenario": {key: scenario.get(key) for key in (
                "scenario_id", "title", "description", "purpose", "role", "coverage_type", "preconditions",
                "expected_outcome", "acceptance_criteria_refs", "rule_references")},
             "approved_context": context, "acceptance_criteria_options": options, "requested_count": count, "complexity": complexity,
             "approved_business_flows": {key: flow.model_dump() for key, flow in flows.items()}}, DesignedTestCases,
            "test_design_v1", story_id=scenario["story_id"], scenario_id=scenario["scenario_id"],
            task_instructions=test_case_instructions())
        items = result.testcases[:count]
        if len({item.title.strip().lower() for item in items}) != len(items):
            raise HTTPException(502, "AI returned duplicate test cases. No drafts were saved.")
        plans = []
        validate_automation = project_automation_available()
        action_library = enabled_action_library() if validate_automation else None
        for item in items:
            self.resolve_generated_references(item, story, context["knowledge"], options)
            selected_flow = item.business_flow_claim_id
            if (selected_flow and selected_flow not in flows) or (item.business_flow_steps and not selected_flow):
                raise HTTPException(502, "Generated steps cited an unavailable approved business flow. No drafts were saved.")
            flow_id = selected_flow or (next(iter(scenario_flows)) if len(scenario_flows) == 1 else None)
            plan = item.model_dump(exclude={"business_flow_claim_id", "business_flow_steps"})
            plan["public_data"] = {entry.name: entry.value for entry in item.public_data}
            if flow_id:
                flow = flows[flow_id]
                issues = check_steps(flow, item.procedure, item.business_flow_steps)
                if scenario_flows and flow_id not in scenario_flows:
                    issues.insert(0, {"message": "The selected flow differs from the scenario’s approved flow. Confirm the intended path."})
                role = item.role or scenario.get("role")
                if role and flow.role and normalized(role) != normalized(flow.role):
                    issues.insert(0, {"message": f"Confirm whether this test should use the approved flow role: {flow.role}"})
                plan["business_flow_check"] = {"status": "needs_review" if issues else "checked", "title": flow.title,
                                               "role": flow.role, "conditions": flow.conditions,
                                               "expected_results_complete": all(step.expected for step in flow.steps),
                                               "claim_id": flow_id, "knowledge_version_id": context["knowledge"]["version_id"],
                                               "issues": issues}
                plan["rule_references"] = list(dict.fromkeys([flow_id, *plan["rule_references"]]))
                if len(plan["rule_references"]) > 30:
                    raise HTTPException(502, "Generated coverage cited too many rules. No drafts were saved.")
            else:
                plan["business_flow_check"] = {"status": "not_checked", "issues": []}
            if validate_automation:
                protected_steps = set()
                if flow_id:
                    mappings = item.business_flow_steps
                    protected_steps = {mapping.test_step for mapping in mappings} if mappings else set(range(1, len(item.procedure) + 1))
                plan["automation_generation_check"] = check_generated_case(
                    plan, action_library=action_library, protected_steps=protected_steps,
                )
            plans.append(plan)
        if context.get("design_basis") in ("approved_story_only","approved_story_with_knowledge"):
            await self.knowledge.generation_context(project,scenario["story_id"],scenario["requirements_context_id"])
        return plans, context
