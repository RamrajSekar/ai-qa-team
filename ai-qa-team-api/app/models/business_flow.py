"""Reviewed, ordered product behavior entered by a project member in Teach."""
import re
from typing import Annotated

from pydantic import Field, StringConstraints, model_validator

from app.models.approved_visual_run import Contract

FlowText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


def normalized(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()


LIST_MARKER = re.compile(r"^(?:\d+[.):]|[-*+•])\s+(.*)$")
CONTEXT_LINE = re.compile(r"^(role|conditions(?: and prerequisites)?):\s*(.+)$", re.IGNORECASE)
EXPECTED_LINE = re.compile(r"^expected(?: result)?:\s*(.+)$", re.IGNORECASE)


class BusinessFlowStep(Contract):
    action: FlowText
    expected: FlowText | None = None


class BusinessFlow(Contract):
    title: FlowText
    role: FlowText | None = None
    conditions: FlowText | None = None
    steps: list[BusinessFlowStep] = Field(min_length=1, max_length=10)

    @classmethod
    def from_notes(cls, title: str, text: str):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        contains_list = any(LIST_MARKER.match(line) for line in lines)
        context = {}
        steps: list[dict[str, str]] = []
        for line in lines:
            if not steps and (heading := CONTEXT_LINE.match(line)):
                field = "role" if heading[1].casefold() == "role" else "conditions"
                context[field] = heading[2]
            elif steps and (expected := EXPECTED_LINE.match(line)):
                steps[-1]["expected"] = expected[1]
            elif marker := LIST_MARKER.match(line):
                steps.append({"action": marker[1]})
            elif contains_list and steps:
                field = "expected" if "expected" in steps[-1] else "action"
                steps[-1][field] += f"\n{line}"
            else:
                steps.append({"action": line})
        return cls(title=title, steps=steps, **context)

    def evidence(self) -> str:
        lines = [self.title]
        if self.role:
            lines.append(f"Role: {self.role}")
        if self.conditions:
            lines.append(f"Conditions: {self.conditions}")
        for index, step in enumerate(self.steps, 1):
            lines.append(f"{index}. {step.action}")
            if step.expected:
                lines.append(f"   Expected: {step.expected}")
        return "\n".join(lines)

    def scope(self) -> tuple[str, str]:
        return normalized(self.role), normalized(self.conditions)

    def behavior(self) -> list[tuple[str, str]]:
        return [(normalized(step.action), normalized(step.expected)) for step in self.steps]

    @model_validator(mode="after")
    def source_bound(self):
        if len(self.evidence()) > 1200:
            raise ValueError("Keep each business flow within 1200 characters including labels and step numbers.")
        return self
