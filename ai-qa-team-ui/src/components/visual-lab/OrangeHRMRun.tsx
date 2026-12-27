"use client";

import { useEffect, useRef, useState } from "react";
import { apiFetch } from "@/utils/api";

type Browser = "local" | "browserstack";
type Run = {
  run_id: string;
  browser: Browser;
  state: string;
  verdict: string | null;
  checks?: { sign_in?: string; dashboard?: string };
  reason?: string;
  cleanup_confirmed?: boolean;
};

const labels: Record<string, string> = {
  queued: "Queued", running: "Running", cancelling: "Stopping", completed: "Completed",
  cancelled: "Cancelled", passed: "Passed", failed: "Failed", blocked: "Blocked",
  needs_review: "Needs review", not_run: "Not run",
};

function inFlight(run: Run | undefined) {
  return run && ["queued", "running", "cancelling"].includes(run.state);
}

export default function OrangeHRMRun({ projectId, testcaseId, environmentId, preview }: {
  projectId: string; testcaseId: string; environmentId: string;
  preview?: { version_id: string; environment_revision: number };
}) {
  const [roles, setRoles] = useState<string[]>([]);
  const [role, setRole] = useState("");
  const [browser, setBrowser] = useState<Browser>("local");
  const [run, setRun] = useState<Run>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState(false);
  const request = useRef<{ selection: string; key: string } | undefined>(undefined);
  const project = encodeURIComponent(projectId);
  const base = `/projects/${project}/test-design`;
  const runPath = `${base}/cases/${encodeURIComponent(testcaseId)}/automation-runs`;

  useEffect(() => {
    setRoles([]);
    setRole("");
    if (!environmentId || !preview) return;
    const controller = new AbortController();
    apiFetch(`${base}/automation-preview/environments/${encodeURIComponent(environmentId)}/roles`, {
      cache: "no-store", signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]),
    }).then(response => {
      if (!controller.signal.aborted && response.ok && Array.isArray(response.data)) setRoles(response.data);
    }).catch(() => {});
    return () => controller.abort();
  }, [base, environmentId, preview]);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const response = await apiFetch(runPath, {
          cache: "no-store", signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]),
        });
        if (controller.signal.aborted) return;
        if (response.ok) {
          setRun(response.data ?? undefined);
          setPollError(false);
        } else setPollError(true);
      } catch {
        if (!controller.signal.aborted) setPollError(true);
      }
      if (!controller.signal.aborted) timer = setTimeout(() => void poll(), 2500);
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [runPath]);

  async function send(path: string, body?: object) {
    setBusy(true);
    setError("");
    try {
      const response = await apiFetch(path, { method: "POST", body: body ? JSON.stringify(body) : undefined,
        signal: AbortSignal.timeout(15000) });
      if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Automation request failed.");
      setRun(response.data);
      if (body) request.current = undefined;
    } catch (error) {
      setError(error instanceof Error ? error.message : "Automation request failed.");
    } finally {
      setBusy(false);
    }
  }

  function start() {
    if (!preview || !role || busy || inFlight(run)) return;
    const fields = { version_id: preview.version_id, environment_revision: preview.environment_revision,
      environment_id: environmentId, role, browser };
    const selection = JSON.stringify(fields);
    if (request.current?.selection !== selection) {
      request.current = { selection, key: crypto.randomUUID().replaceAll("-", "") };
    }
    void send(runPath, { ...fields, idempotency_key: request.current.key });
  }

  return <section className="space-y-3" aria-label="OrangeHRM automation">
    {preview && <div className="flex flex-wrap items-end gap-3">
      <label>Browser<select aria-label="Browser" className="workspace-input block" value={browser} disabled={busy || !!inFlight(run)}
        onChange={event => setBrowser(event.target.value === "browserstack" ? "browserstack" : "local")}>
        <option value="local">Local Chrome</option><option value="browserstack">BrowserStack</option>
      </select></label>
      <label>Environment role<select aria-label="Environment role" className="workspace-input block" value={role} disabled={busy || !!inFlight(run)}
        onChange={event => setRole(event.target.value)}>
        <option value="">{roles.length ? "Choose a role" : "No credential role available"}</option>
        {roles.map(option => <option key={option}>{option}</option>)}
      </select></label>
      <button className="workspace-button" type="button" onClick={start} disabled={busy || !!inFlight(run) || !role}>Run automation</button>
    </div>}
    {error && <p role="alert">{error}</p>}
    {pollError && <p role="status">Could not refresh automation results.</p>}
    {run && <div className="space-y-2" aria-label="Latest automation result">
      <h3 className="font-semibold">Latest automation result</h3>
      <p>{run.browser === "local" ? "Local Chrome" : "BrowserStack"} · {labels[run.verdict || run.state]}</p>
      <dl className="grid max-w-sm grid-cols-2 gap-x-4">
        <dt>OrangeHRM sign-in</dt><dd>{labels[run.checks?.sign_in || "not_run"]}</dd>
        <dt>Dashboard check</dt><dd>{labels[run.checks?.dashboard || "not_run"]}</dd>
      </dl>
      {run.reason && <p>{run.reason}</p>}
      {run.state !== "cancelling" && inFlight(run) && <button className="workspace-button" type="button" disabled={busy}
        onClick={() => void send(`${base}/automation-runs/${encodeURIComponent(run.run_id)}/cancel`)}>Cancel automation</button>}
    </div>}
  </section>;
}
