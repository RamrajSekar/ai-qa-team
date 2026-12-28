import unittest
from unittest.mock import patch

from app.services import project_actions
from app.services.generated_case_readiness import check_generated_case, step_replacements
from app.services.project_actions import DROPDOWN_VERSION, EXTENDED_VERSION, VERSION
from app.services.project_browser_plan import compile_case


class PortableActionsTest(unittest.TestCase):
    def test_readiness_replacements_do_not_edit_the_case_or_invent_checks(self):
        case = {"procedure": [{"instruction": 'Navigate to "/orders"', "expected": "Everything looks correct"},
                              {"instruction": 'Click "Save"', "expected": 'The page title equals "Saved"'}]}
        plan, issues = compile_case(case, "https://qa.example.com", "qa.example.com",
                                    action_library=DROPDOWN_VERSION)
        replacements = step_replacements(case, plan, issues, action_library=DROPDOWN_VERSION)
        self.assertEqual([(item["step_index"], item["field"], item["suggestion"]) for item in replacements],
                         [(0, "instruction", 'Open "/orders"'), (0, "expected", None),
                          (1, "expected", 'Page title is "Saved"')])
        self.assertEqual(case["procedure"][0]["instruction"], 'Navigate to "/orders"')

    def compile(self, instruction, expected, library=VERSION):
        case = {"procedure": [{"instruction": instruction, "expected": expected}],
                "public_data": [{"name": "Sample name", "value": "Taylor"}]}
        return compile_case(case, "https://qa.example.com/login", "qa.example.com", None, action_library=library)

    def test_common_actions_use_a_versioned_plan(self):
        pairs = [
            ('Open "/orders"', 'View "/orders" is open', "open_view", "view"),
            ('Activate "Save"', 'Text "Saved" is visible', "activate", "visible_text"),
            ('Enter data "Sample name" in "Name"', 'Field "Name" has data "Sample name"', "enter_data", "field_data"),
            ('Select "Standard" in "Plan"', 'Option "Standard" is selected in "Plan"', "select_option", "selected_option"),
            ('Set toggle "Notify" off', 'Toggle "Notify" is off', "set_toggle", "toggle_state"),
            ('Press Tab in "Name"', 'Control "Save" is enabled', "press_key", "control_state"),
            ('Scroll down', 'Text "Details" is visible', "scroll", "visible_text"),
            ('Wait until Text "Loading" is no longer visible', 'Control "Save" is enabled', "wait_until", "control_state"),
        ]
        for instruction, expected, action, check in pairs:
            with self.subTest(action=action):
                plan, issues = self.compile(instruction, expected)
                self.assertEqual(issues, [])
                self.assertEqual(plan["action_library"], VERSION)
                self.assertEqual(plan["steps"][0]["action"]["kind"], action)
                self.assertEqual(plan["steps"][0]["check"]["kind"], check)

    def test_only_explicit_approved_data_relative_paths_and_allowed_keys_compile(self):
        for instruction in (
            'Open "https://another.example/orders"', 'Open "//another.example/orders"', 'Open "/orders?key=abc"',
            'Open "/orders/%2e%2e"', 'Open "/orders/../other"', 'Open "/orders\\other"', 'Enter data "Missing" in "Name"',
            'Press Alt in "Name"', 'Activate everything', 'Wait until the animation settles',
        ):
            with self.subTest(instruction=instruction):
                plan, issues = self.compile(instruction, 'View "/orders" is open')
                self.assertIsNone(plan["steps"][0]["action"])
                self.assertTrue(issues)

    def test_existing_plans_keep_the_legacy_representation(self):
        plan, issues = self.compile('Click "Continue"', '"Review" heading is visible', library=None)
        self.assertEqual(issues, [])
        self.assertEqual(plan, {"steps": [{"action": {"kind": "click", "value": "Continue"},
            "check": {"kind": "heading", "value": "Review"}}], "assertions": []})
        self.assertEqual(self.compile('Click "Continue"', '"Review" heading is visible'), (plan, issues))
        _, issues = self.compile('Activate "Save"', 'Text "Saved" is visible', library=None)
        self.assertEqual(len(issues), 2)

    def test_extended_checks_and_context_actions_pin_a_new_version(self):
        cases = [
            ('Click "Search"', 'In the only visible table, every visible row has "ESS" in column "User Role"',
             "click", {"kind": "table_column_equals", "target": None, "value": "ESS", "column": "User Role"}),
            ('Click "Reset"', 'In table "System Users", there are 8 visible data rows',
             "click", {"kind": "table_row_count", "target": "System Users", "value": 8}),
            ('Enter iframe "Address"', '"Delivery" heading is visible', "enter_frame", {"kind": "heading", "value": "Delivery"}),
            ('Switch to popup window at "/details"', 'View "/details" is open', "switch_popup", {"kind": "view", "value": "/details"}),
            ('Click "Details"', "A single popup window is open", "click", {"kind": "popup_open"}),
            ('Close the popup window', '"Orders" heading is visible', "close_popup", {"kind": "heading", "value": "Orders"}),
        ]
        for instruction, expected, action, check in cases:
            with self.subTest(instruction=instruction):
                plan, issues = self.compile(instruction, expected, library=EXTENDED_VERSION)
                self.assertEqual(issues, [])
                self.assertEqual(plan["action_library"], EXTENDED_VERSION)
                self.assertEqual(plan["steps"][0]["action"]["kind"], action)
                self.assertEqual(plan["steps"][0]["check"], check)
                self.assertTrue(self.compile(instruction, expected, library=VERSION)[1])

        old = self.compile('Activate "Search"', 'Text "Results" is visible', library=VERSION)
        self.assertEqual(old, self.compile('Activate "Search"', 'Text "Results" is visible', library=EXTENDED_VERSION))
        self.assertTrue(self.compile('Switch to popup window at "https://other.example/details"', 'View "/details" is open',
                                     library=EXTENDED_VERSION)[1])
        self.assertTrue(self.compile('Click "Search"', 'In the only visible table, there are 51 visible data rows',
                                     library=EXTENDED_VERSION)[1])

    def test_generated_draft_keeps_flow_steps_and_ambiguous_expectations_for_manual_review(self):
        case = {"procedure": [
            {"instruction": "Sign in using the selected environment role", "expected": 'The heading "Dashboard" appears.'},
            {"instruction": 'Select "ESS" in "User Role" dropdown', "expected": 'Option "ESS" is selected in "User Role" dropdown'},
            {"instruction": 'Click "Reset"', "expected": "All filters clear and the unfiltered list is restored."},
            {"instruction": 'Verify that Text "Ready" is visible', "expected": 'Text "Ready" is visible'},
        ], "assertions": ["Records Found equals the total number of users"], "cleanup": ["Restore saved settings"]}
        report = check_generated_case(case, action_library=EXTENDED_VERSION, protected_steps={1})
        self.assertEqual(case["procedure"][0]["expected"], 'The heading "Dashboard" appears.')
        self.assertEqual(case["procedure"][1]["instruction"], 'Select "ESS" in "User Role" dropdown')
        self.assertEqual(case["procedure"][2]["expected"], "All filters clear and the unfiltered list is restored.")
        self.assertEqual(case["procedure"][3]["instruction"], 'Wait until Text "Ready" is visible')
        self.assertEqual(case["assertions"], ["Records Found equals the total number of users"])
        self.assertEqual(case["cleanup"], ["Restore saved settings"])
        self.assertEqual(report["wording_fixes"], 1)
        self.assertEqual(report["status"], "needs_manual")
        self.assertEqual(report["issues"], [
            "Step 1: expected result is unsupported.",
            "Step 2: action is unsupported.",
            "Step 2: expected result is unsupported.",
            "Step 3: expected result is unsupported.",
            "Additional expectation 1: check is unsupported.",
            "This case includes cleanup steps that require manual execution.",
        ])

    def test_generated_role_filter_gets_labeled_dropdown_wording_and_keeps_manual_checks(self):
        case = {"procedure": [
            {"instruction": 'Select User Role = ESS in "User Role" dropdown',
             "expected": 'Option "ESS" is selected in "User Role" dropdown'},
            {"instruction": 'Select Status = Active in "User Role" dropdown',
             "expected": 'Text "Active" is visible'},
            {"instruction": "Sign in using the selected environment role", "expected": "The login form is visible"},
        ], "assertions": ["Every returned user meets the filters."]}
        report = check_generated_case(case, action_library=DROPDOWN_VERSION)
        self.assertEqual(case["procedure"][0], {
            "instruction": 'Choose "ESS" from dropdown "User Role"',
            "expected": 'Option "ESS" is selected in dropdown "User Role"',
        })
        self.assertEqual(case["procedure"][1]["instruction"], 'Select Status = Active in "User Role" dropdown')
        self.assertEqual(report["wording_fixes"], 2)
        self.assertEqual(report["issues"], [
            "Step 2: action is unsupported.",
            "Step 3: sign-in needs an expected result from after authentication.",
            "Additional expectation 1: check is unsupported.",
        ])
        plan, issues = self.compile(**case["procedure"][0], library=DROPDOWN_VERSION)
        self.assertEqual(issues, [])
        self.assertEqual(plan["action_library"], DROPDOWN_VERSION)
        _, old_issues = self.compile(**case["procedure"][0], library=EXTENDED_VERSION)
        self.assertEqual(len(old_issues), 2)
        plan, issues = self.compile('Click "Search"', 'In table "System Users", there are 2 visible data rows',
                                    library=DROPDOWN_VERSION)
        self.assertEqual(issues, [])
        self.assertEqual(plan["action_library"], EXTENDED_VERSION)

    def test_copied_business_flow_dropdown_compiles_without_wording_changes(self):
        step = {"instruction": 'Select "User Role = ESS" in "User Role" dropdown',
                "expected": 'Option "ESS" is selected in "User Role" dropdown'}
        case = {"procedure": [step.copy()], "assertions": [step["expected"]]}
        report = check_generated_case(case, action_library=DROPDOWN_VERSION, protected_steps={1})
        self.assertEqual(case["procedure"][0], step)
        self.assertEqual(report, {"status": "supported_wording", "wording_fixes": 1, "issues": []})
        plan, issues = compile_case(case, action_library=DROPDOWN_VERSION)
        self.assertEqual(issues, [])
        self.assertEqual(plan["action_library"], DROPDOWN_VERSION)

    def test_approved_version_data_mapping_can_be_used_for_entry_and_checks(self):
        case = {"public_data": {"Sample name": "Taylor"}, "procedure": [{
            "instruction": 'Enter data "Sample name" in "Name"',
            "expected": 'Field "Name" has data "Sample name"',
        }]}
        plan, issues = compile_case(case, "https://qa.example.com", "qa.example.com", None, action_library=VERSION)
        self.assertEqual(issues, [])
        self.assertEqual(plan["steps"][0]["action"]["value"], "Taylor")
        self.assertEqual(plan["steps"][0]["check"]["value"], "Taylor")

    def test_new_phrase_definitions_supply_both_compilation_and_prompt_wording(self):
        example = project_actions.Phrase("activate", rf"Invoke {project_actions.TARGET}", 'Invoke "<exact label>"')
        with patch.object(project_actions, "PORTABLE_ACTIONS", (*project_actions.PORTABLE_ACTIONS, example)):
            self.assertNotIn(example.wording, project_actions.supported_wording(portable=False))
            self.assertIn(example.wording, project_actions.supported_wording(portable=True))
            plan, issues = self.compile('Invoke "Save"', 'Text "Saved" is visible')
            self.assertEqual(issues, [])
            self.assertEqual(plan["steps"][0]["action"], {"kind": "activate", "target": "Save"})
