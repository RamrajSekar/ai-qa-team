"use client";

import { useEffect, useRef, useState } from "react";
import Image from "next/image";
import { Paperclip } from "lucide-react";
import { WorkspaceDialog } from "@/components/ui/workspace-dialog";
import { apiFetch } from "@/utils/api";

interface Snapshot {
  snapshot_id: string;
  size_bytes: number;
  width: number;
  height: number;
  source?: "automatic";
  step?: string;
}

interface SnapshotList {
  snapshots: Snapshot[];
  max_images: number;
  max_bytes: number;
}

async function snapshotRequest(path: string, options: RequestInit = {}) {
  const response = await apiFetch(path, { cache: "no-store", ...options });
  if (!response.ok) {
    throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Could not load or save snapshots.");
  }
  return response.data;
}

function SnapshotFiles({ path, setBusy }: { path: string; setBusy: (busy: boolean) => void }) {
  const [list, setList] = useState<SnapshotList | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [uploading, setUploading] = useState(false);
  const [preview, setPreview] = useState<{ id: string; src: string } | null>(null);
  const [opening, setOpening] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const manualCount = list?.snapshots.filter(snapshot => snapshot.source !== "automatic").length || 0;

  useEffect(() => {
    const controller = new AbortController();
    void snapshotRequest(path, { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) setList(data);
    }).catch(() => {
      if (!controller.signal.aborted) setError("Could not load snapshots. Close and reopen to retry.");
    });
    return () => controller.abort();
  }, [path]);

  async function upload(file: File) {
    if (!list || uploading) return;
    setError("");
    setMessage("");
    if (!["image/png", "image/jpeg"].includes(file.type) || file.size > list.max_bytes) {
      setError(`Choose a PNG or JPEG under ${list.max_bytes / 1024 / 1024} MB.`);
      return;
    }
    setUploading(true);
    setBusy(true);
    try {
      const saved: Snapshot = await snapshotRequest(path, {
        method: "POST", body: file, headers: { "Content-Type": file.type },
        signal: AbortSignal.timeout(15000),
      });
      setList(current => current && !current.snapshots.some(item => item.snapshot_id === saved.snapshot_id)
        ? { ...current, snapshots: [...current.snapshots, saved] } : current);
      setMessage("Snapshot attached.");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Upload could not be confirmed.");
    } finally {
      setBusy(false);
      setUploading(false);
    }
  }

  async function view(snapshot: Snapshot) {
    const id = snapshot.snapshot_id;
    if (preview?.id === id) { setPreview(null); return; }
    setOpening(id);
    setError("");
    try {
      const [endpoint, query] = path.split("?");
      const data = await snapshotRequest(`${endpoint}/${id}${query ? `?${query}` : ""}`, { signal: AbortSignal.timeout(15000) });
      if (!["image/png", "image/jpeg"].includes(data.media_type) || typeof data.base64 !== "string") {
        throw new Error("The snapshot could not be displayed.");
      }
      setPreview({ id, src: `data:${data.media_type};base64,${data.base64}` });
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "The snapshot could not be displayed.");
    } finally {
      setOpening("");
    }
  }

  return <>
    {error && <p role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
    {list ? <>
      <p className="workspace-metadata">PNG or JPEG, up to {list.max_bytes / 1024 / 1024} MB each. {manualCount} of {list.max_images} attached manually.</p>
      <input hidden ref={input} type="file" accept="image/png,image/jpeg" onChange={event => {
        const [file] = event.target.files || [];
        event.target.value = "";
        if (file) void upload(file);
      }} />
      <button className="workspace-button workspace-primary" type="button" disabled={uploading || manualCount >= list.max_images}
        onClick={() => input.current?.click()}>
        <Paperclip size={16} aria-hidden="true" /> {uploading ? "Uploading…" : "Upload snapshot"}
      </button>
      {list.snapshots.length > 0 && <ul className="space-y-2">
        {list.snapshots.map((snapshot, index) => <li key={snapshot.snapshot_id}>
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className="workspace-button" aria-expanded={preview?.id === snapshot.snapshot_id}
              disabled={!!opening} onClick={() => void view(snapshot)}>
              {preview?.id === snapshot.snapshot_id ? "Hide" : "View"} snapshot {index + 1}
            </button>
            <span className="workspace-metadata">{Math.ceil(snapshot.size_bytes / 1024)} KB</span>
            {snapshot.source === "automatic" && snapshot.step && <span className="workspace-metadata">
              Automatic · Step {Number(snapshot.step.split(":")[1]) + 1} · Dashboard heading
            </span>}
          </div>
          {preview?.id === snapshot.snapshot_id && <Image unoptimized src={preview.src} alt={`Test evidence snapshot ${index + 1}`}
            width={snapshot.width} height={snapshot.height} className="mt-2 h-auto max-w-full rounded-md border" />}
        </li>)}
      </ul>}
    </> : !error && <p role="status">Loading snapshots…</p>}
  </>;
}

export default function ManualSnapshotDialog({ base, initialRunId, results, onClose, caseId }: {
  base: string; initialRunId: string; results: { runId: string; title: string }[]; onClose: () => void;
  caseId?: string;
}) {
  const [runId, setRunId] = useState(initialRunId);
  const [busy, setBusy] = useState(false);
  const path = `${base}/snapshots${caseId ? `?case_id=${encodeURIComponent(caseId)}` : runId ? `?run_id=${encodeURIComponent(runId)}` : ""}`;
  return <WorkspaceDialog open title="Execution snapshots" onClose={onClose} busy={busy} className="workspace-dialog-wide">
    <div className="space-y-4">
      <h2 className="text-xl font-semibold">Execution snapshots</h2>
      {caseId ? <p>Review and redact credentials and personal data before uploading a snapshot.</p> : <label className="flex flex-wrap items-center gap-2">
        Attach to
        <select value={runId} disabled={busy} onChange={event => setRunId(event.target.value)}>
          <option value="">Whole execution</option>
          {results.map(result => <option key={result.runId} value={result.runId}>{result.title}</option>)}
        </select>
      </label>}
      <SnapshotFiles key={path} path={path} setBusy={setBusy} />
    </div>
  </WorkspaceDialog>;
}
