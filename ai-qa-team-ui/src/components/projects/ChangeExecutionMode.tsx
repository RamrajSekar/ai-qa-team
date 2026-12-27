"use client";

import { useState } from "react";
import { WorkspaceDialog } from "@/components/ui/workspace-dialog";
import { apiFetch } from "@/utils/api";
import ExecutionEnvironmentFields, { emptyEnvironmentSelection } from "./ExecutionEnvironmentFields";

export default function ChangeExecutionMode({ projectId, executionId, currentMode, onClose, onSaved }: {
  projectId: string; executionId: string; currentMode: string; onClose: () => void; onSaved: () => Promise<void>;
}) {
  const mode = currentMode === "automated" ? "manual" : "automated";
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

  return <WorkspaceDialog open title="Change execution mode" onClose={onClose} busy={busy}>
    <form className="manual-results space-y-3" onSubmit={event => void save(event)}>
      <p>Switch this execution to <strong>{mode === "automated" ? "Automated" : "Manual"}</strong>.</p>
      {mode === "automated" && <ExecutionEnvironmentFields projectId={projectId} value={selection} onChange={setSelection} disabled={busy} />}
      {error && <p role="alert">{error}</p>}
      <div className="design-row-actions">
        <button className="workspace-button" type="button" disabled={busy} onClick={onClose}>Cancel</button>
        <button className="workspace-button workspace-primary" disabled={busy || (mode === "automated" && (!selection.environment_id || !selection.browser))}>Save mode</button>
      </div>
    </form>
  </WorkspaceDialog>;
}
