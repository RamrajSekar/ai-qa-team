"use client";

import { useRef, useState } from "react";
import { apiFetch } from "@/utils/api";

function signupError(status: number) {
  if (status === 403 || status === 409) return "Check your invitation link, or sign in if you already have an account.";
  if (status === 422) {
    return "Please check your name and email.";
  }
  if (status === 429) return "Too many requests. Please try again in a minute.";
  return "We couldn’t request a verification email. Please try again.";
}

export default function SignupForm() {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const invitation = useRef<string | null>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError("");

    try {
      const params = new URLSearchParams(window.location.hash.slice(1));
      invitation.current ??= params.get("invite");
      const response = await apiFetch("/auth/signup", {
        method: "POST",
        body: JSON.stringify({ name: name.trim(), email: email.trim(), invitation_token: invitation.current }),
      });
      if (!response.ok) {
        setError(signupError(response.status));
        return;
      }
      if (params.has("invite")) {
        window.history.replaceState(null, "", window.location.pathname + window.location.search);
      }
      setSent(true);
    } catch {
      setError(signupError(0));
    } finally {
      setLoading(false);
    }
  }

  return (
    <form onSubmit={submit} className="auth-form">
      {error && (
        <p className="auth-error" role="alert">
          {error}
        </p>
      )}

      {sent ? <p role="status">Check your email for a link to verify your address and choose a password. If you already have an account, sign in or reset your password.</p> : <>
      <label htmlFor="signup-name">Full name</label>
      <input
        id="signup-name"
        name="name"
        type="text"
        autoComplete="name"
        placeholder="Your name"
        value={name}
        maxLength={120}
        onChange={(event) => setName(event.target.value)}
        required
      />

      <label htmlFor="signup-email">Work email</label>
      <input
        id="signup-email"
        name="email"
        type="email"
        autoComplete="email"
        placeholder="you@company.com"
        value={email}
        onChange={(event) => setEmail(event.target.value)}
        required
      />

      </>}

      <button type="submit" className="auth-submit" disabled={loading}>
        {loading ? "Sending…" : sent ? "Resend verification email" : "Send verification email"}
      </button>
      {sent && <button type="button" className="auth-back" disabled={loading} onClick={() => { setSent(false); setError(""); }}>Change email</button>}
    </form>
  );
}
