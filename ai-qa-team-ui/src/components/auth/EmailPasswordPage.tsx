"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { apiFetch } from "@/utils/api";
import "./auth.css";

export default function EmailPasswordPage({ reset = false }: { reset?: boolean }) {
  const [token, setToken] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [complete, setComplete] = useState(false);
  const [error, setError] = useState("");
  const [invalid, setInvalid] = useState(false);

  useEffect(() => {
    if (window.location.hash) {
      setToken(new URLSearchParams(window.location.hash.slice(1)).get("token"));
      window.history.replaceState(null, "", window.location.pathname);
    }
    setReady(true);
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!token || busy) return;
    if (password !== confirmation) {
      setError("The passwords don’t match.");
      return;
    }
    if (new TextEncoder().encode(password).length > 72) {
      setError("Choose a shorter password.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const response = await apiFetch(reset ? "/auth/reset-password" : "/auth/verify-email", {
        method: "POST",
        credentials: reset ? "include" : "omit",
        body: JSON.stringify({ token, password }),
      });
      if (!response.ok) {
        setInvalid(response.status === 400);
        setError(typeof response.data?.detail === "string" ? response.data.detail : "We couldn’t save your password. Please try again.");
        return;
      }
      setToken(null);
      setPassword("");
      setConfirmation("");
      setComplete(true);
    } catch {
      setError("We couldn’t save your password. Try signing in or request a fresh link.");
    } finally {
      setBusy(false);
    }
  }

  return <main className="auth-email-page">
    <section className="auth-modal auth-email-card" aria-labelledby="email-password-title">
      <div className="auth-pane">
        <div className="auth-heading">
          <h1 id="email-password-title">{reset ? "Reset your password" : "Verify your email"}</h1>
          {!complete && <p>{reset ? "Choose a new password for your account." : "Choose a password to finish creating your account."}</p>}
        </div>
        {complete ? <p role="status">{reset ? "Password updated. Sign in with your new password." : "Email verified. You can now sign in."}</p>
          : ready && !token ? <p role="alert">This link is missing or invalid. Request a new email.</p>
          : null}
        {error && <p className="auth-error" role="alert">{error}</p>}
        {token && !invalid && !complete && <form className="auth-form" onSubmit={submit}>
          <label htmlFor="email-new-password">New password</label>
          <input id="email-new-password" type="password" autoComplete="new-password" value={password}
            onChange={event => setPassword(event.target.value)} minLength={8} maxLength={72} required />
          <label htmlFor="email-confirm-password">Confirm password</label>
          <input id="email-confirm-password" type="password" autoComplete="new-password" value={confirmation}
            onChange={event => setConfirmation(event.target.value)} minLength={8} maxLength={72} required />
          <button type="submit" className="auth-submit" disabled={busy}>
            {busy ? "Saving…" : reset ? "Reset password" : "Verify email and create account"}
          </button>
        </form>}
        <a className="auth-back" href="/auth?mode=login">Sign in</a>
        {!reset && !complete && <Link className="auth-back" href="/auth?mode=signup">Request a new verification email</Link>}
      </div>
    </section>
  </main>;
}
