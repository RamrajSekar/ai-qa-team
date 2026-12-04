"""Reviewed, ordered product behavior entered by a project member in Teach."""
from typing import Annotated

from pydantic import Field, StringConstraints, model_validator

from app.models.approved_visual_run import Contract

FlowText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


def normalized(text: str) -> str:
    return " ".join(text.split()).casefold()


class BusinessFlowStep(Contract):
    action: FlowText
    expected: FlowText


class BusinessFlow(Contract):
    title: FlowText
    role: FlowText
    conditions: FlowText
    steps: list[BusinessFlowStep] = Field(min_length=1, max_length=10)

    def evidence(self) -> str:
        return "\n".join([
            self.title,
            f"Role: {self.role}",
            f"Conditions: {self.conditions}",
            *(f"{i}. {step.action}\n   Expected: {step.expected}" for i, step in enumerate(self.steps, 1)),
        ])

    def scope(self) -> tuple[str, str]:
        return normalized(self.role), normalized(self.conditions)

    def behavior(self) -> list[tuple[str, str]]:
        return [(normalized(step.action), normalized(step.expected)) for step in self.steps]

    @model_validator(mode="after")
    def source_bound(self):
        if len(self.evidence()) > 1200:
            raise ValueError("Keep each business flow within 1200 characters including labels and step numbers.")
        return self
