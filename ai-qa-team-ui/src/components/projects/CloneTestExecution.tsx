"use client";

import { useId, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { WorkspaceDialog } from "@/components/ui/workspace-dialog";
import { apiFetch } from "@/utils/api";

export type ExecutionToClone = { execution_id: string; title: string; release_cycle: string; mode?: string };

export default function CloneTestExecution({ projectId, source, onClose }: {
  projectId: string;
  source: ExecutionToClone;
  onClose: () => void;
}) {
  const formId = useId();
  const router = useRouter();
  const keys = useRef(new Map<string, string>());
  const [title, setTitle] = useState(`${source.title.slice(0, 233)} (copy)`);
  const [release, setRelease] = useState(source.release_cycle);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const valid = Boolean(title.trim() && release.trim());

  async function clone() {
    setBusy(true);
    setError("");
    const content = { title: title.trim(), release_cycle: release.trim() };
    const fingerprint = JSON.stringify(content);
    const key = keys.current.get(fingerprint) || crypto.randomUUID().replaceAll("-", "");
    keys.current.set(fingerprint, key);
    const root = `/projects/${encodeURIComponent(projectId)}`;
    try {
      const reply = await apiFetch(`${root}/test-results/executions/${encodeURIComponent(source.execution_id)}/clone`, {
        method: "POST", body: JSON.stringify({ ...content, idempotency_key: key }), signal: AbortSignal.timeout(30000),
      });
      if (!reply.ok || typeof reply.data?.execution_id !== "string") {
        const detail = reply.data?.detail;
        throw new Error(typeof detail === "string" ? detail : detail?.message || "Could not confirm the copy. Retry with the same details.");
      }
      router.push(`${root}/test-execution?execution=${encodeURIComponent(reply.data.execution_id)}`);
      onClose();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not clone the execution.");
    } finally {
      setBusy(false);
    }
  }

  return <WorkspaceDialog open visibleHeader title="Clone test execution"
    description="The copy starts with no results, snapshots, or bugs." onClose={onClose} busy={busy}
    actions={<>
      <button type="button" className="workspace-button" onClick={onClose} disabled={busy}>Cancel</button>
      <button type="submit" form={formId} className="workspace-button workspace-primary" disabled={busy || !valid}>
        {busy ? "Cloning…" : "Clone execution"}
      </button>
    </>}>
    <form id={formId} className="design-page manual-results" onSubmit={event => {
      event.preventDefault();
      if (!busy && valid) void clone();
    }}>
      <label>Execution title<input autoFocus required maxLength={240} value={title} disabled={busy}
        onChange={event => setTitle(event.target.value)} /></label>
      <label>Release / Cycle details<textarea required rows={3} maxLength={2000} value={release} disabled={busy}
        onChange={event => setRelease(event.target.value)} /></label>
      <p>{source.mode === "automated" ? "Automated" : "Manual"} · Same approved case versions</p>
      {error && <p role="alert">{error}</p>}
    </form>
  </WorkspaceDialog>;
}
