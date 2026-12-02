"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/components/providers/AuthProvider";
import { apiFetch } from "@/utils/api";
import { openHostedBillingPage } from "@/utils/billing";
import styles from "./SubscriptionUsage.module.css";

export default function ManageBilling({ portalPage = false }: { portalPage?: boolean }) {
  const { user } = useAuth();
  const accountId = (user?.account_role === "OWNER" || user?.account_role === "ADMIN") ? user.account_id : undefined;
  const [portal, setPortal] = useState<{ accountId: string; host: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!accountId) return;
    const controller = new AbortController();
    void apiFetch("/account/billing", { cache: "no-store", signal: controller.signal }).then(response => {
      const host = response.data?.hosted_domains?.portal;
      if (!controller.signal.aborted && response.ok && response.data?.portal_available === true && typeof host === "string") {
        setPortal({ accountId, host });
      }
    }).catch(() => {});
    return () => controller.abort();
  }, [accountId]);

  if (!portal || portal.accountId !== accountId) return null;
  if (!portalPage) {
    return <Link href="/settings/account/billing" className="workspace-button workspace-primary">Manage billing</Link>;
  }
  const host = portal.host;

  async function manageBilling() {
    setBusy(true);
    setError("");
    try {
      const response = await apiFetch("/account/billing/portal", { method: "POST", retry: true });
      if (!response.ok) {
        throw new Error(typeof response.data?.detail === "string" ? response.data.detail : "Billing management is temporarily unavailable.");
      }
      openHostedBillingPage(response.data?.url, host, "Billing returned an invalid page.");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Billing management is temporarily unavailable.");
    } finally {
      setBusy(false);
    }
  }

  return <div className={styles.billingAction}>
    <button type="button" className="workspace-button workspace-primary" disabled={busy} onClick={() => void manageBilling()}>Open Stripe billing portal</button>
    {error && <p role="alert" className={styles.warning}>{error}</p>}
  </div>;
}
