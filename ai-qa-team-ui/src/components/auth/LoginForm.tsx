"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/components/providers/AuthProvider";
import { apiFetch } from "@/utils/api";

export default function LoginForm() {
  const router = useRouter();
  const { closeAuth, setUser } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [recovering, setRecovering] = useState(false);
  const [sent, setSent] = useState(false);

  function switchRecovery(recovery: boolean) {
    setRecovering(recovery);
    setSent(false);
    setPassword("");
    setError("");
  }

  async function handleLogin(event: React.FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError("");

    try {
      if (recovering) {
        const response = await apiFetch("/auth/forgot-password", {
          method: "POST",
          body: JSON.stringify({ email: email.trim() }),
        });
        if (!response.ok) {
          setError(response.status === 429 ? "Too many requests. Please try again in a minute." : "We couldn’t request a reset email. Please try again.");
          return;
        }
        setSent(true);
        return;
      }
      const response = await apiFetch("/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });

      if (!response.ok) {
        setError("The email or password you entered is incorrect.");
        return;
      }

      setUser(response.data.user);
      closeAuth();
      router.push("/dashboard");
    } catch {
      setError(recovering ? "We couldn’t request a reset email. Please try again." : "We couldn’t sign you in. Please try again.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <form onSubmit={handleLogin} className="auth-form">
      {error && (
        <p className="auth-error" role="alert">
          {error}
        </p>
      )}

      {sent ? <p role="status">If this email has an account with a password, we’ll send a reset link.</p> : <>
      <label htmlFor="login-email">Email</label>
      <input
        id="login-email"
        name="email"
        type="email"
        autoComplete="email"
        placeholder="you@company.com"
        value={email}
        onChange={(event) => setEmail(event.target.value)}
        required
      />

      {!recovering && <><label htmlFor="login-password">Password</label>
      <input
        id="login-password"
        name="password"
        type="password"
        autoComplete="current-password"
        placeholder="Enter your password"
        value={password}
        onChange={(event) => setPassword(event.target.value)}
        required
      /></>}
      </>}

      {!sent && <button type="submit" className="auth-submit" disabled={loading}>
        {recovering ? (loading ? "Sending…" : "Send reset link") : (loading ? "Signing in…" : "Sign in")}
      </button>}
      <button type="button" className="auth-back" disabled={loading} onClick={() => switchRecovery(!recovering)}>
        {recovering ? "Back to sign in" : "Forgot password?"}
      </button>
    </form>
  );
}
