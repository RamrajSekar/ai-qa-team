"use client";
import { WorkspaceDialog } from "@/components/ui/workspace-dialog";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import CredentialFields from "./CredentialFields";
import ExecutionConnections from "./ExecutionConnections";
import VariablesEditor from "./VariablesEditor";
import { apiFetch } from "@/utils/api";
import type { Environment, EnvironmentFormState } from "@/types/environment";

type UpdateField = <K extends keyof EnvironmentFormState>(key: K, value: EnvironmentFormState[K]) => void;
interface ModalProps {
  open: boolean;
  onClose: () => void;
  mode: "create" | "edit";
  projectId: string;
  env?: Environment | null;
  onSaved: () => void | Promise<void>;
}
interface TabProps { form: EnvironmentFormState; updateField: UpdateField }


// ----------------------------------------
// TABS
// ----------------------------------------
const TABS = ["General", "Auth", "Credentials", "Variables", "Execution"];

// ----------------------------------------
// MAIN MODAL COMPONENT
// ----------------------------------------
export default function EnvironmentModal(props: ModalProps) {
  if (!props.open) return null;
  return <EnvironmentEditor key={`${props.mode}:${props.env?.env_id || "new"}:${props.env?.revision || 0}`} {...props} />;
}

function EnvironmentEditor({ onClose, mode, projectId, env, onSaved }: ModalProps) {
  const initial = mode === "edit" ? env : null;
  const [form, setForm] = useState<EnvironmentFormState>(() => ({
    env_type: initial?.env_type || "",
    base_url: initial?.base_url || "",
    api_base_url: initial?.api_base_url || "",
    auth_type: initial?.auth_type || "none",
    auth_token: "",
    auth_token_configured: initial?.auth_token_configured || false,
    credentials: (initial?.credentials || []).map(credential => ({ ...credential, password: "" })),
    variables: initial?.variables || {},
    default_browser: initial?.default_browser || "chromium",
    browserstack_connection: initial?.browserstack_connection || "managed",
    default_headed: initial?.default_headed || false,
    keep_browser_open_after_run: initial?.keep_browser_open_after_run || false,
    capture_failure_snapshot: initial?.capture_failure_snapshot || false,
    default_timeout_ms: initial?.default_timeout_ms || 10000,
    revision: initial?.revision,
  }));
  const [activeTab, setActiveTab] = useState("General");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const updateField: UpdateField = (key, value) => setForm(previous => ({ ...previous, [key]: value }));

  // -----------------------------------
  // Save
  // -----------------------------------
  async function handleSave() {
    setSaving(true);
    setError("");
    try {
      const url = mode === "edit" ? `/environments/${env?.env_id}` : "/environments";
      const response = await apiFetch(url, {
        method: mode === "edit" ? "PATCH" : "POST",
        body: JSON.stringify({ project_id: projectId, ...form }),
      });
      if (!response.ok) throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Check the environment fields and try again.");
      await onSaved();
      onClose();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not save environment.");
    } finally { setSaving(false); }
  }

  return (
    <WorkspaceDialog open visibleHeader onClose={onClose} title={mode === "edit" ? "Edit Environment" : "Create Environment"}
      busy={saving} className="workspace-dialog-wide environment-dialog" actions={<>
        <button type="button" onClick={onClose} disabled={saving} className="workspace-button">Cancel</button>
        <button type="button" onClick={() => void handleSave()} disabled={saving || !form.env_type || !form.base_url}
          className="workspace-button workspace-primary">{saving ? "Saving…" : "Save Environment"}</button>
      </>}>
        <div className="environment-tabs" aria-label="Environment settings">
          {TABS.map((t) => (
            <button
              key={t}
              aria-pressed={activeTab === t}
              onClick={() => setActiveTab(t)}
            >
              {t}
            </button>
          ))}
        </div>

        <div className="pt-5">
          <AnimatePresence mode="wait">
            {/* GENERAL */}
            {activeTab === "General" && (
              <TabGeneral form={form} updateField={updateField} />
            )}

            {/* AUTH */}
            {activeTab === "Auth" && (
              <TabAuth form={form} updateField={updateField} />
            )}

            {/* CREDENTIALS */}
            {activeTab === "Credentials" && (
              <CredentialFields
                credentials={form.credentials}
                setCredentials={(v) => updateField("credentials", v)}
              />
            )}

            {/* VARIABLES */}
            {activeTab === "Variables" && (
              <VariablesEditor
                variables={form.variables}
                setVariables={value => setForm(previous => ({ ...previous, variables: typeof value === "function" ? value(previous.variables) : value }))}
              />
            )}

            {/* EXEC */}
            {activeTab === "Execution" && (
              <div className="space-y-5">
                <TabExecution form={form} updateField={updateField} />
                <ExecutionConnections projectId={projectId} environmentId={initial?.env_id}
                  connection={form.browserstack_connection}
                  onConnectionChange={value => updateField("browserstack_connection", value)} />
              </div>
            )}
          </AnimatePresence>
        </div>

        {error && <p role="alert" className="mt-4">{error}</p>}
    </WorkspaceDialog>
  );
}

//
// ------------------------------------------------------
// SUB COMPONENTS
// ------------------------------------------------------
//

function TabGeneral({ form, updateField }: TabProps) {
  return (
    <motion.div
      key="general"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      className="space-y-4"
    >
      <div>
        <label className="text-sm font-medium">Environment Name</label>
        <input
          value={form.env_type}
          onChange={(e) => updateField("env_type", e.target.value)}
          placeholder="qa / staging / prod"
          className="w-full border p-2 rounded mt-1"
        />
      </div>

      <div className="grid grid-cols-2 gap-6">
        <div>
          <label className="text-sm font-medium">Base URL</label>
          <input
            value={form.base_url}
            onChange={(e) => updateField("base_url", e.target.value)}
            className="w-full border p-2 rounded mt-1"
          />
        </div>

        <div>
          <label className="text-sm font-medium">API Base URL</label>
          <input
            value={form.api_base_url}
            onChange={(e) => updateField("api_base_url", e.target.value)}
            className="w-full border p-2 rounded mt-1"
          />
        </div>
      </div>
    </motion.div>
  );
}

function TabAuth({ form, updateField }: TabProps) {
  return (
    <motion.div
      key="auth"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      className="space-y-4"
    >
      <label className="text-sm font-medium">Auth Type</label>

      <select
        value={form.auth_type}
        onChange={(e) => updateField("auth_type", e.target.value as EnvironmentFormState["auth_type"])}
        className="border p-2 rounded"
      >
        <option value="none">None</option>
        <option value="basic">Basic Auth</option>
        <option value="bearer">Bearer Token</option>
      </select>

      {form.auth_type !== "none" && (
        <div>
          <label className="text-sm font-medium">{form.auth_type === "bearer" ? "Bearer token" : "Basic authorization token"}</label>
          <input
            type="password"
            autoComplete="new-password"
            placeholder={form.auth_token_configured ? "Saved — leave blank to keep" : "Enter token"}
            value={form.auth_token || ""}
            onChange={(e) => updateField("auth_token", e.target.value)}
            className="w-full border p-2 rounded mt-1"
          />
          <label className="block"><input type="checkbox" checked={!!form.clear_auth_token} onChange={event => updateField("clear_auth_token", event.target.checked)} /> Remove saved token</label>
        </div>
      )}
    </motion.div>
  );
}

function TabExecution({ form, updateField }: TabProps) {
  return (
    <motion.div
      key="exec"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      className="space-y-4"
    >
      <div className="grid gap-4 sm:grid-cols-3">
        <div>
          <label className="text-sm font-medium">Default Browser</label>
          <select
            value={form.default_browser}
            onChange={(e) => updateField("default_browser", e.target.value as EnvironmentFormState["default_browser"])}
            className="border p-2 rounded w-full mt-1"
          >
            <option value="chromium">Chromium</option>
            <option value="firefox">Firefox</option>
            <option value="webkit">Webkit</option>
          </select>
        </div>

        <div>
          <label className="text-sm font-medium flex gap-2 items-center">
            Headed
            <input
              type="checkbox"
              checked={form.default_headed}
              onChange={event => {
                updateField("default_headed", event.target.checked);
                if (!event.target.checked) updateField("keep_browser_open_after_run", false);
              }}
            />
          </label>
        </div>

        <div>
          <label className="text-sm font-medium">Timeout (ms)</label>
          <input
            type="number"
            className="border p-2 rounded w-full mt-1"
            value={form.default_timeout_ms}
            onChange={(e) =>
              updateField("default_timeout_ms", Number(e.target.value))
            }
          />
        </div>
      </div>
      {form.default_headed && <div>
        <label className="flex items-center gap-2 text-sm font-medium">
          <input type="checkbox" checked={form.keep_browser_open_after_run}
            onChange={event => updateField("keep_browser_open_after_run", event.target.checked)} />
          Keep browser open after run
        </label>
        <p className="workspace-metadata">Headed Local Chrome only. Closes automatically after 60 seconds.</p>
      </div>}
      <label className="flex items-center gap-2 text-sm font-medium">
        <input type="checkbox" checked={form.capture_failure_snapshot}
          onChange={event => updateField("capture_failure_snapshot", event.target.checked)} />
        Capture snapshot on failed steps
      </label>
      <p className="workspace-metadata">Automatic capture applies to supported failures. You can also upload snapshots manually.</p>
    </motion.div>
  );
}
