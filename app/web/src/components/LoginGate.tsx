"use client";

import React, { useState } from "react";
import { Lock, ShieldCheck, ArrowRight, Eye, EyeOff, Stethoscope } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api";
import type { UserProfile } from "@/lib/types";

export function LoginGate({
  onAuthenticated,
  notice = "",
}: {
  onAuthenticated: (u: UserProfile) => void;
  /** Shown above the form, e.g. after the session expired mid-study. */
  notice?: string;
}) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const res = await apiFetch<{ user: UserProfile }>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      onAuthenticated(res.user);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sign-in failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center p-4 bg-[var(--bg)] text-[var(--ink)]">
      <div className="w-full max-w-md rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 sm:p-8 shadow-sm">
        <div className="flex items-center gap-3 mb-6">
          <div className="h-10 w-10 rounded-xl bg-[var(--primary)] text-white flex items-center justify-center shrink-0">
            <Stethoscope className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-lg font-bold tracking-tight">Sutton 8e FCPS Workbench</h1>
            <p className="text-xs text-[var(--ink-muted)]">Private Diagnostic Radiology Knowledge Base</p>
          </div>
        </div>

        <div className="mb-5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3.5 py-2.5 flex items-center gap-2.5 text-xs text-[var(--ink-muted)]">
          <ShieldCheck className="h-4 w-4 text-[var(--accent)] shrink-0" />
          <span>Invite-only private study workspace. Use your invited account credentials.</span>
        </div>

        {notice && (
          <div
            role="status"
            className="mb-4 rounded-xl border border-amber-500/35 bg-[var(--amber-soft)] px-3.5 py-2.5 text-xs font-medium text-[var(--ink)]"
          >
            {notice}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="login-email" className="block text-xs font-semibold uppercase tracking-wider text-[var(--ink-muted)] mb-1.5">
              Email Address
            </label>
            <input
              id="login-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="radiologist@hospital.org"
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3.5 py-2.5 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
            />
          </div>

          <div>
            <label htmlFor="login-pw" className="block text-xs font-semibold uppercase tracking-wider text-[var(--ink-muted)] mb-1.5">
              Password
            </label>
            <div className="relative">
              <input
                id="login-pw"
                type={showPw ? "text" : "password"}
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter your password"
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3.5 py-2.5 pr-10 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
              />
              <button
                type="button"
                aria-label={showPw ? "Hide password" : "Show password"}
                onClick={() => setShowPw((v) => !v)}
                className="cursor-pointer absolute right-2.5 top-1/2 -translate-y-1/2 p-1 text-[var(--ink-muted)] hover:text-[var(--ink)]"
              >
                {showPw ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            </div>
          </div>

          {error && (
            <div role="alert" className="rounded-lg border border-red-500/30 bg-[var(--danger-soft)] px-3 py-2 text-xs font-medium text-[var(--danger)]">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="cursor-pointer w-full rounded-xl bg-[var(--primary)] px-4 py-2.5 text-sm font-semibold text-white hover:opacity-95 disabled:opacity-60 flex items-center justify-center gap-2 transition"
          >
            <Lock className="h-4 w-4" />
            <span>{loading ? "Signing in..." : "Sign In"}</span>
            <ArrowRight className="h-4 w-4" />
          </button>
        </form>
      </div>
    </div>
  );
}
