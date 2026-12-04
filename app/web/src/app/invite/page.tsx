"use client";

import React, { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { CheckCircle2, Stethoscope, ShieldAlert } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api";

function InviteAcceptForm() {
  const params = useSearchParams();
  const router = useRouter();
  const token = params.get("token") || "";

  const [checking, setChecking] = useState(true);
  const [validInfo, setValidInfo] = useState<{ email_hint: string | null; role: string; expires_at: string } | null>(null);
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [examProfile, setExamProfile] = useState("FCPS Part 2 Diagnostic Radiology");
  const [examDate, setExamDate] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!token) {
      setChecking(false);
      setError("Missing invite token.");
      return;
    }
    apiFetch<{ email_hint: string | null; role: string; expires_at: string }>(`/api/auth/invite/${encodeURIComponent(token)}`)
      .then((res) => {
        setValidInfo(res);
        if (res.email_hint) setEmail(res.email_hint);
      })
      .catch(() => setError("Invite link is invalid, expired, or has already been redeemed."))
      .finally(() => setChecking(false));
  }, [token]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      await apiFetch("/api/auth/accept-invite", {
        method: "POST",
        body: JSON.stringify({
          token,
          email,
          full_name: fullName,
          password,
          exam_profile: examProfile,
          exam_date: examDate || null,
        }),
      });
      router.push("/");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not activate account.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center p-4 bg-[var(--bg)] text-[var(--ink)]">
      <div className="w-full max-w-md rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 sm:p-8 shadow-sm space-y-5">
        <div className="flex items-center gap-3">
          <div className="h-10 w-10 rounded-xl bg-[var(--primary)] text-white flex items-center justify-center">
            <Stethoscope className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-lg font-bold">Activate Private Sutton Access</h1>
            <p className="text-xs text-[var(--ink-muted)]">One-time Diagnostic Radiology Resident Invite</p>
          </div>
        </div>

        {checking ? (
          <p className="text-xs text-[var(--ink-muted)] py-6 text-center">Validating invite link...</p>
        ) : !validInfo ? (
          <div className="rounded-xl border border-red-500/30 bg-[var(--danger-soft)] p-4 flex items-start gap-2.5 text-xs text-[var(--danger)]">
            <ShieldAlert className="h-4 w-4 shrink-0 mt-0.5" />
            <span>{error}</span>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-3.5 text-xs">
            <div className="rounded-xl border border-emerald-500/30 bg-[var(--accent-soft)] p-3 flex items-center gap-2 text-[var(--accent)] font-semibold">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>Valid single-use {validInfo.role} invite</span>
            </div>

            <div>
              <label className="block font-semibold text-[var(--ink-muted)] mb-1">Full Name</label>
              <input
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Dr. Sarah Ahmed"
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
              />
            </div>

            <div>
              <label className="block font-semibold text-[var(--ink-muted)] mb-1">Email Address</label>
              <input
                required
                type="email"
                value={email}
                readOnly={!!validInfo.email_hint}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="resident@hospital.org"
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
              />
            </div>

            <div>
              <label className="block font-semibold text-[var(--ink-muted)] mb-1">Password (min 8 chars)</label>
              <input
                required
                type="password"
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block font-semibold text-[var(--ink-muted)] mb-1">Exam Profile</label>
                <input
                  value={examProfile}
                  onChange={(e) => setExamProfile(e.target.value)}
                  className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-xs outline-none"
                />
              </div>
              <div>
                <label className="block font-semibold text-[var(--ink-muted)] mb-1">Exam Date (optional)</label>
                <input
                  type="date"
                  value={examDate}
                  onChange={(e) => setExamDate(e.target.value)}
                  className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-xs outline-none"
                />
              </div>
            </div>

            {error && <div className="rounded-lg bg-[var(--danger-soft)] p-2.5 text-[var(--danger)]">{error}</div>}

            <button
              type="submit"
              disabled={submitting}
              className="cursor-pointer w-full rounded-xl bg-[var(--primary)] px-4 py-2.5 text-sm font-semibold text-white hover:opacity-95"
            >
              {submitting ? "Creating Private Account..." : "Activate Account"}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}

export default function InvitePage() {
  return (
    <Suspense fallback={<div className="min-h-screen flex items-center justify-center text-xs">Loading invite...</div>}>
      <InviteAcceptForm />
    </Suspense>
  );
}
