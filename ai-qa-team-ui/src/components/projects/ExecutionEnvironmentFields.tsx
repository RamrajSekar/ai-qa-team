"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/utils/api";

type Environment = { env_id: string; name: string; roles: string[]; browsers: string[]; default_headed?: boolean };
export type EnvironmentSelection = { environment_id: string; browser: string; credential_role: string | null };
export const emptyEnvironmentSelection: EnvironmentSelection = { environment_id: "", browser: "", credential_role: null };
const browserLabels: Record<string, string> = { local: "Local Chrome", browserstack: "BrowserStack" };

export default function ExecutionEnvironmentFields({ projectId, value, onChange, disabled }: {
  projectId: string; value: EnvironmentSelection; onChange: (selection: EnvironmentSelection) => void; disabled: boolean;
}) {
  const [environments, setEnvironments] = useState<Environment[]>();
  const [error, setError] = useState(false);
  const environment = environments?.find(item => item.env_id === value.environment_id);
  useEffect(() => {
    const controller = new AbortController();
    apiFetch(`/projects/${encodeURIComponent(projectId)}/test-results/automation-environments`,
      { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]), cache: "no-store" })
      .then(response => {
        if (!response.ok || !Array.isArray(response.data)) throw new Error();
        if (!controller.signal.aborted) setEnvironments(response.data);
      }).catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [projectId]);

  return <>
    <label>Project environment<select aria-label="Project environment" required value={value.environment_id}
      disabled={disabled || !environments} onChange={event => {
        const next = environments?.find(item => item.env_id === event.target.value);
        onChange({ environment_id: event.target.value, browser: next?.browsers[0] || "", credential_role: null });
      }}>
      <option value="">{environments?.length === 0 ? "No supported environments" : "Select a saved environment"}</option>
      {environments?.map(item => <option key={item.env_id} value={item.env_id}>{item.name} ({item.env_id})</option>)}
    </select></label>
    <label>Browser<select aria-label="Browser" required value={value.browser} disabled={disabled || !environment?.browsers.length}
      onChange={event => onChange({ ...value, browser: event.target.value })}>
      <option value="">{environment && !environment.browsers.length ? "No browser configured for this environment" : "Select a browser"}</option>
      {Object.entries(browserLabels).map(([key, label]) => <option key={key} value={key} disabled={!environment?.browsers.includes(key)}>{label}</option>)}
    </select></label>
    {value.browser === "local" && environment && <p className="workspace-metadata">
      {environment.default_headed ? "Chrome opens on the worker’s desktop." : "Chrome runs headless."}
    </p>}
    <label>Credential role<select aria-label="Credential role" value={value.credential_role || ""} disabled={disabled || !environment}
      onChange={event => onChange({ ...value, credential_role: event.target.value || null })}>
      <option value="">No saved login</option>{environment?.roles.map(item => <option key={item}>{item}</option>)}
    </select></label>
    {error && <p role="alert">Could not load project environments for automation.</p>}
  </>;
}
