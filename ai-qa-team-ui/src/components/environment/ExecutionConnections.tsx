"use client";

import { useEffect, useState } from "react";
import type { BrowserStackConnection } from "@/types/environment";
import { apiFetch } from "@/utils/api";

type BrowserStackStatus = { available: boolean; configured: boolean; can_manage: boolean };
type DeviceStatus = { available?: boolean; paired: boolean; online?: boolean; token?: string };

export default function ExecutionConnections({ projectId, environmentId, connection, onConnectionChange }: {
  projectId: string;
  environmentId?: string;
  connection: BrowserStackConnection;
  onConnectionChange: (connection: BrowserStackConnection) => void;
}) {
  const root = `/environments/execution-settings/${encodeURIComponent(projectId)}`;
  const browserstackUrl = `${root}/browserstack`;
  const deviceUrl = environmentId ? `${root}/${encodeURIComponent(environmentId)}/device` : undefined;
  const [browserstack, setBrowserStack] = useState<BrowserStackStatus>();
  const [device, setDevice] = useState<DeviceStatus>();
  const [username, setUsername] = useState("");
  const [accessKey, setAccessKey] = useState("");
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal, cache: "no-store" as const };
    void apiFetch(browserstackUrl, options).then(result => {
      if (result.ok && !controller.signal.aborted) setBrowserStack(result.data);
    }).catch(() => {});
    if (deviceUrl) {
      void apiFetch(deviceUrl, options).then(result => {
        if (result.ok && !controller.signal.aborted) setDevice(result.data);
      }).catch(() => {});
    }
    return () => controller.abort();
  }, [browserstackUrl, deviceUrl]);

  async function changeBrowserStack(method: "PUT" | "DELETE") {
    setBusy(true);
    setError("");
    try {
      const result = await apiFetch(browserstackUrl, { method,
        body: method === "PUT" ? JSON.stringify({ username, access_key: accessKey }) : undefined });
      if (!result.ok) throw new Error(typeof result.data?.detail === "string" ? result.data.detail : "Could not save BrowserStack connection.");
      setAccessKey("");
      setUsername("");
      setBrowserStack(previous => previous && { ...previous, configured: method === "PUT" });
      setNotice(method === "PUT" ? "Account BrowserStack connection saved." : "Account BrowserStack connection removed.");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not update the BrowserStack connection.");
    } finally {
      setBusy(false);
    }
  }

  async function changeDevice(method: "GET" | "POST" | "DELETE") {
    if (!deviceUrl) return;
    setBusy(true);
    setError("");
    try {
      const result = await apiFetch(deviceUrl, { method, cache: "no-store" });
      if (!result.ok) throw new Error(typeof result.data?.detail === "string" ? result.data.detail : "Could not update the device.");
      const { token: newToken, ...status } = result.data as DeviceStatus;
      setDevice(previous => ({ ...previous, ...status, online: status.online ?? false }));
      if (method !== "GET") setToken(newToken || "");
      setNotice(method === "DELETE" ? "Device revoked." : "");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not update the device.");
    } finally {
      setBusy(false);
    }
  }

  if (!browserstack?.available && !device?.available) return null;

  return <div className="space-y-5">
    {browserstack?.available && <section className="space-y-2">
      <label className="block text-sm font-medium">
        BrowserStack connection
        <select className="mt-1 block w-full rounded border p-2" value={connection}
          onChange={event => onConnectionChange(event.target.value === "own" ? "own" : "managed")}>
          <option value="managed">Managed BrowserStack</option>
          <option value="own">Bring Your Own BrowserStack</option>
        </select>
      </label>
      {connection === "own" && <>
        <p className="workspace-metadata">{browserstack.configured ? "Account connection configured." : "An account admin must connect BrowserStack before it can run."}</p>
        {browserstack.can_manage && <>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-sm">BrowserStack username
              <input className="mt-1 block w-full rounded border p-2" autoComplete="off" value={username}
                onChange={event => setUsername(event.target.value)} />
            </label>
            <label className="text-sm">BrowserStack access key
              <input className="mt-1 block w-full rounded border p-2" type="password" autoComplete="new-password" value={accessKey}
                onChange={event => setAccessKey(event.target.value)} />
            </label>
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="button" className="workspace-button" disabled={busy || !username.trim() || !accessKey}
              onClick={() => void changeBrowserStack("PUT")}>{browserstack.configured ? "Replace account connection" : "Connect BrowserStack"}</button>
            {browserstack.configured && <button type="button" className="workspace-button" disabled={busy}
              onClick={() => void changeBrowserStack("DELETE")}>Disconnect account</button>}
          </div>
        </>}
      </>}
    </section>}
    {device?.available && <section className="space-y-2">
      <h3 className="font-semibold">Bring Your Own Device</h3>
      <p className="workspace-metadata">{device.online ? "Paired Windows device online." : device.paired ? "Paired Windows device offline." : "Pair a Windows computer or VM to run Chrome on it."}</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="workspace-button" disabled={busy || device.paired}
          onClick={() => void changeDevice("POST")}>Generate pairing token</button>
        {device.paired && <>
          <button type="button" className="workspace-button" disabled={busy} onClick={() => void changeDevice("GET")}>Refresh device status</button>
          <button type="button" className="workspace-button" disabled={busy} onClick={() => void changeDevice("DELETE")}>Revoke device</button>
        </>}
      </div>
      {token && <div className="space-y-1">
        <p className="workspace-metadata">Copy this one-time display of the pairing token. Enter it at the private prompt when you start the device worker.</p>
        <button type="button" className="workspace-button" onClick={() => {
          void navigator.clipboard.writeText(token).then(() => setNotice("Pairing token copied."))
            .catch(() => setError("Clipboard access is unavailable."));
        }}>Copy pairing token</button>
      </div>}
    </section>}
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
  </div>;
}
