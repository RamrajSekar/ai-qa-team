"use client";

export interface BusinessFlowDraft {
  role: string;
  conditions: string;
  steps: { action: string; expected: string }[];
}

export const emptyBusinessFlow: BusinessFlowDraft = { role: "", conditions: "", steps: [{ action: "", expected: "" }] };

export default function BusinessFlowFields({ flow, onChange }: {
  flow: BusinessFlowDraft; onChange: (flow: BusinessFlowDraft) => void;
}) {
  return <div className="space-y-3">
    <p className="workspace-metadata">Use the same title, role, and conditions to propose a correction to an approved flow.</p>
    <label className="block">Role<input className="border rounded w-full" maxLength={240} value={flow.role}
      onChange={event => onChange({ ...flow, role: event.target.value })} /></label>
    <label className="block">Conditions and prerequisites<input className="border rounded w-full" maxLength={240} value={flow.conditions}
      onChange={event => onChange({ ...flow, conditions: event.target.value })} /></label>
    <ol className="space-y-3" aria-label="Business flow steps">
      {flow.steps.map((step, index) => <li key={index} className="space-y-1">
        <h3 className="font-semibold">Step {index + 1}</h3>
        <label className="block">Action<input aria-label={`Action for step ${index + 1}`} className="border rounded w-full"
          maxLength={240} value={step.action} onChange={event => onChange({ ...flow, steps: flow.steps.map((item, position) =>
            position === index ? { ...item, action: event.target.value } : item) })} /></label>
        <label className="block">Expected result<input aria-label={`Expected result for step ${index + 1}`} className="border rounded w-full"
          maxLength={240} value={step.expected} onChange={event => onChange({ ...flow, steps: flow.steps.map((item, position) =>
            position === index ? { ...item, expected: event.target.value } : item) })} /></label>
        {flow.steps.length > 1 && <button type="button" className="workspace-button" aria-label={`Remove step ${index + 1}`}
          onClick={() => onChange({ ...flow, steps: flow.steps.filter((_, position) => position !== index) })}>Remove step</button>}
      </li>)}
    </ol>
    <button type="button" className="workspace-button" disabled={flow.steps.length >= 10}
      onClick={() => onChange({ ...flow, steps: [...flow.steps, { action: "", expected: "" }] })}>Add step</button>
  </div>;
}
