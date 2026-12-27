"use client";

import { useId, useState } from "react";
import { WorkspaceDialog } from "@/components/ui/workspace-dialog";
import { apiFetch } from "@/utils/api";
import ExecutionEnvironmentFields, { emptyEnvironmentSelection } from "./ExecutionEnvironmentFields";

export default function ChangeExecutionMode({ projectId, executionId, currentMode, onClose, onSaved }: {
  projectId: string; executionId: string; currentMode: string; onClose: () => void; onSaved: () => Promise<void>;
}) {
  const mode = currentMode === "automated" ? "manual" : "automated";
  const formId = useId();
  const [selection, setSelection] = useState(emptyEnvironmentSelection);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function save(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const path = `/projects/${encodeURIComponent(projectId)}/test-results/executions/${encodeURIComponent(executionId)}/mode`;
      const response = await apiFetch(path, { method: "PATCH", body: JSON.stringify({ mode, ...(mode === "automated" ? selection : {}) }),
        signal: AbortSignal.timeout(15000) });
      if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Mode change was not confirmed.");
      await onSaved();
      onClose();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not change execution mode.");
    } finally {
      setBusy(false);
    }
  }

  return <WorkspaceDialog open visibleHeader title="Change execution mode" onClose={onClose} busy={busy}
    description={mode === "automated" ? "Switch to Automated and choose where the browser will run." : "Switch to Manual to record the results yourself."}
    actions={<>
      <button className="workspace-button" type="button" disabled={busy} onClick={onClose}>Cancel</button>
      <button className="workspace-button workspace-primary" type="submit" form={formId}
        disabled={busy || (mode === "automated" && (!selection.environment_id || !selection.browser))}>{busy ? "Saving…" : "Save mode"}</button>
    </>}>
    <form id={formId} className="space-y-4" onSubmit={event => void save(event)}>
      {mode === "automated" && <ExecutionEnvironmentFields projectId={projectId} value={selection} onChange={setSelection} disabled={busy} />}
      {error && <p role="alert">{error}</p>}
    </form>
  </WorkspaceDialog>;
}
