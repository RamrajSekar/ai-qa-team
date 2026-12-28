"use client";

import { useEffect, useId, useState } from "react";
import { apiFetch } from "@/utils/api";

type Environment = { env_id: string; name: string; roles: string[]; browsers: string[]; default_headed?: boolean;
  keep_browser_open_after_run?: boolean; browserstack_connection?: "managed" | "own"; device_online?: boolean };
export type EnvironmentSelection = { environment_id: string; browser: string; credential_role: string | null };
export const emptyEnvironmentSelection: EnvironmentSelection = { environment_id: "", browser: "", credential_role: null };

export default function ExecutionEnvironmentFields({ projectId, value, onChange, disabled, showBrowser = true }: {
  projectId: string; value: EnvironmentSelection; onChange: (selection: EnvironmentSelection) => void; disabled: boolean;
  showBrowser?: boolean;
}) {
  const [environments, setEnvironments] = useState<Environment[]>();
  const [error, setError] = useState(false);
  const browserHelp = useId();
  const environment = environments?.find(item => item.env_id === value.environment_id);
  const browserStackUnavailable = environment && !environment.browsers.includes("browserstack");
  const showBrowserHelp = environment && (value.browser === "local" || value.browser === "device" || browserStackUnavailable);
  const browserLabels: Record<string, string> = {
    local: "Local Chrome",
    browserstack: environment?.browserstack_connection === "own" ? "Bring Your Own BrowserStack" : "Managed BrowserStack",
    ...(environment?.device_online ? { device: "Bring Your Own Device" } : {}),
  };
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

  return <div className="execution-environment-fields">
    <label>Project environment<select aria-label="Project environment" required value={value.environment_id}
      disabled={disabled || !environments} onChange={event => {
        const next = environments?.find(item => item.env_id === event.target.value);
        onChange({ environment_id: event.target.value, browser: next?.browsers[0] || "", credential_role: null });
      }}>
      <option value="">{environments?.length === 0 ? "No supported environments" : "Select a saved environment"}</option>
      {environments?.map(item => <option key={item.env_id} value={item.env_id}>{item.name} ({item.env_id})</option>)}
    </select></label>
    {showBrowser && <><label>Browser<select aria-label="Browser" aria-describedby={showBrowserHelp ? browserHelp : undefined}
      required value={value.browser} disabled={disabled || !environment?.browsers.length}
      onChange={event => onChange({ ...value, browser: event.target.value })}>
      <option value="">{environment && !environment.browsers.length ? "No browser configured for this environment" : "Select a browser"}</option>
      {Object.entries(browserLabels).map(([key, label]) => <option key={key} value={key} disabled={!environment?.browsers.includes(key)}>
        {key === "browserstack" && browserStackUnavailable ? `${label} (unavailable)` : label}
      </option>)}
    </select></label>
    {showBrowserHelp && <div id={browserHelp} className="workspace-metadata">
      {value.browser === "local" && <p>{environment.default_headed ? "Chrome opens on the worker’s desktop." : "Chrome runs headless."}</p>}
      {value.browser === "local" && environment.keep_browser_open_after_run && <p>Chrome stays open for up to 60 seconds after the run.</p>}
      {value.browser === "device" && <p>{environment.default_headed ? "Chrome opens on the paired device." : "Chrome runs headless on the paired device."}</p>}
      {browserStackUnavailable && <p>Check the BrowserStack connection under Environment Setup → Execution.</p>}
    </div>}</>}
    <label>Credential role<select aria-label="Credential role" value={value.credential_role || ""} disabled={disabled || !environment}
      onChange={event => onChange({ ...value, credential_role: event.target.value || null })}>
      <option value="">No saved login</option>{environment?.roles.map(item => <option key={item}>{item}</option>)}
    </select></label>
    {error && <p role="alert">Could not load project environments for automation.</p>}
  </div>;
}
