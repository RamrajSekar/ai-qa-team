"use client";

import ComplexitySelect, { type GenerationComplexity } from "../projects/ComplexitySelect";
import { X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import type { Scenario } from "@/types/scenario";
import { apiFetch } from "@/utils/api";
import { useFeatures } from "@/components/providers/FeatureFlagsProvider";

interface Props {
  open: boolean;
  scenario: Scenario | null;
  onClose: () => void;
  onApproved: (scenario: Scenario) => void;
}

export default function ScenarioViewer({ open, scenario, onClose, onApproved }: Props) {
  const { enabled } = useFeatures();
  const [complexity, setComplexity] = useState<GenerationComplexity>("basic");
  const [requestedCount, setRequestedCount] = useState("1");
  const [request, setRequest] = useState<"POST" | "PUT" | null>(null);
  const busy = request !== null;
  const generating = request === "POST";
  const [error, setError] = useState("");
  const [generatedIds, setGeneratedIds] = useState<string[]>([]);
  if (!open || !scenario) return null;

  async function perform(path: string, method: "POST" | "PUT", onSuccess: (data: unknown) => void) {
    setRequest(method);
    setError("");
    try {
      const response = await apiFetch(path, { method, aiProgress: method === "POST" ? "Generating test cases…" : undefined });
      if (!response.ok) {
        throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "The request was rejected.");
      }
      onSuccess(response.data);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not complete the request.");
    } finally {
      setRequest(null);
    }
  }

  const scenarioId = encodeURIComponent(scenario.scenario_id);
  const projectId = encodeURIComponent(scenario.project_id);
  const hasIntent = scenario.spec_kind === "coverage-intent-v1" && !!scenario.expected_outcome?.trim();
  const canGenerate = enabled("test_generation") && scenario.approved && (hasIntent || scenario.steps.length > 0);
  const count = Number(requestedCount);
  const validCount = Number.isInteger(count) && count >= 1 && count <= 20;
  const generationLocked = busy || generatedIds.length > 0;
  return (
    <div className="fixed inset-0 bg-black/50 z-50 flex items-center justify-center">
      <div className="bg-white rounded-lg w-full max-w-3xl p-6 shadow-xl relative">
        <button
          onClick={onClose}
          aria-label="Close scenario"
          className="absolute right-4 top-4 text-gray-500 hover:text-black"
        >
          <X size={20} />
        </button>

        <h2 className="text-xl font-semibold mb-4">Scenario Details</h2>

        <div className="space-y-3">
          <div>
            <p className="text-xs text-gray-500">Scenario ID</p>
            <p className="font-medium">{scenario.scenario_id}</p>
          </div>

          <div>
            <p className="text-xs text-gray-500">Title</p>
            <p className="font-medium">{scenario.title}</p>
          </div>

          {scenario.description && (
            <div>
              <p className="text-xs text-gray-500">Description</p>
              <p>{scenario.description}</p>
            </div>
          )}

          <div>
            <p className="text-xs text-gray-500">Status</p>
            <p>{scenario.approved ? "Approved" : "Pending approval"}</p>
          </div>

          <div>
            {hasIntent && <div className="space-y-2">
              <p>Coverage intent: {scenario.coverage_type}</p>
              <p>Purpose: {scenario.purpose}</p>
              <p>Role: {scenario.role || "Not specified"}</p>
              <p>Preconditions: {scenario.preconditions?.join("; ")}</p>
              <p>Expected outcome: {scenario.expected_outcome}</p>
            </div>}
            {!hasIntent && <p className="text-xs text-gray-500 mb-1">Legacy scenario steps</p>}

            {scenario.steps.length === 0 ? (
              !hasIntent && <p className="text-gray-500 italic">No steps defined.</p>
            ) : (
              <div className="border rounded p-3 bg-gray-50 max-h-72 overflow-auto">
                {scenario.steps.map((step, idx) => (
                  <div key={idx} className="p-2 border-b last:border-b-0">
                    <p className="font-medium text-sm">
                      Step {idx + 1}: {step.action}
                    </p>
                    {step.expected && (
                      <p className="text-xs text-gray-600">
                        Expected: {step.expected}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {error && <p role="alert" className="mt-4 text-sm text-red-700">{error}</p>}
        {generatedIds.length > 0 && <p role="status" className="mt-4 text-sm">
          Generated {generatedIds.length} of {count} requested {count === 1 ? "test case" : "test cases"} ({generatedIds.join(", ")}).{" "}
          <Link className="underline" href={`/projects/${projectId}/testcases`}>Open Test Cases</Link>
        </p>}
        {canGenerate && <div className="mt-4 flex flex-wrap items-center gap-4">
          <ComplexitySelect value={complexity} onChange={setComplexity} disabled={generationLocked} />
          <label className="flex items-center gap-2">
            Requested count
            <input type="number" min={1} max={20} step={1} value={requestedCount}
              className="w-20 rounded border p-2" disabled={generationLocked} aria-invalid={!validCount}
              aria-describedby={!validCount ? "scenario-count-error" : undefined}
              onChange={event => setRequestedCount(event.target.value)} />
          </label>
          {!validCount && <p id="scenario-count-error" className="w-full text-sm text-red-700">Enter a whole number from 1 to 20.</p>}
        </div>}
        <div className="flex flex-wrap justify-end gap-2 mt-6">
          {!scenario.approved && <button type="button" className="workspace-button" disabled={busy || (!hasIntent && !scenario.steps.length)}
            onClick={() => void perform(`/scenarios/${scenarioId}/approve`, "PUT", data => onApproved(data as Scenario))}>
            Approve scenario
          </button>}
          {canGenerate && <button type="button" className="workspace-button workspace-primary" aria-busy={generating} disabled={generationLocked || !validCount}
            onClick={() => void perform(`/testcases/generate?scenario_id=${scenarioId}&project_id=${projectId}&count=${count}&complexity=${complexity}&request_id=${crypto.randomUUID().replaceAll("-", "")}`, "POST", data => {
              if (!Array.isArray(data) || !data.length) throw new Error("No test cases were returned.");
              setGeneratedIds(data.map(item => item.testcase_id));
            })}>{count > 1 ? "Generate test cases" : "Generate test case"}</button>}
          <button
            onClick={onClose}
            className="px-4 py-2 border rounded hover:bg-gray-100"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
