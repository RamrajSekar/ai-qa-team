"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@/components/providers/AuthProvider";
import { apiFetch } from "@/utils/api";
import styles from "./SubscriptionUsage.module.css";

const labels = {
  succeeded: "Refunded",
  pending: "Pending",
  requires_action: "Action required",
  failed: "Failed",
  canceled: "Canceled",
};
const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const date = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

type Refund = { amount_cents: number; status: keyof typeof labels; created_at: number };
type History = { test_mode: boolean; refunds: Refund[] };

export default function BillingRefunds() {
  const { user } = useAuth();
  const accountId = user?.account_role === "OWNER" || user?.account_role === "ADMIN" ? user.account_id : undefined;
  const [result, setResult] = useState<{ accountId: string; history: History | null } | null>(null);

  useEffect(() => {
    if (!accountId) return;
    const controller = new AbortController();
    void apiFetch("/account/billing/refunds", { cache: "no-store", signal: controller.signal })
      .then(response => {
        if (!response.ok || !Array.isArray(response.data?.refunds)) throw new Error();
        if (!controller.signal.aborted) setResult({ accountId, history: response.data });
      })
      .catch(() => {
        if (!controller.signal.aborted) setResult({ accountId, history: null });
      });
    return () => controller.abort();
  }, [accountId]);

  if (!result || result.accountId !== accountId) return null;
  const history = result.history;
  return <section className={styles.group} aria-labelledby="billing-refunds-title">
    <h2 id="billing-refunds-title">Recent billing refunds</h2>
    {history ? <>
      {history.test_mode && <p className={styles.note}>Stripe test mode. No real money was refunded.</p>}
      {history.refunds.length === 0 ? <p className={styles.note}>No recent refunds.</p> : <ul className={styles.notices}>
        {history.refunds.map((refund, index) => <li key={index} className={styles.usageNotice}>
          <div><strong>{money.format(refund.amount_cents / 100)}</strong><p className={styles.note}>{date.format(refund.created_at * 1000)}</p></div>
          <span>{labels[refund.status]}</span>
        </li>)}
      </ul>}
    </> : <p className={styles.note} role="status">Refund history is temporarily unavailable.</p>}
  </section>;
}
