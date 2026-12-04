"use client";

import React, { useEffect, useRef, useState } from "react";
import { Check, Copy, KeyRound, Link2, Shield, UserCheck, Users } from "lucide-react";
import { apiFetch, errorMessage } from "@/lib/api";
import { inviteCountLabel, pluralize } from "@/lib/format";
import type { UserProfile } from "@/lib/types";
import { ErrorNotice } from "../ErrorNotice";

interface InviteRow {
  invite_id: number;
  email_hint: string | null;
  role: string;
  note: string;
  created_at: string;
  expires_at: string;
  redeemed_at: string | null;
  redeemed_email: string | null;
}

const INVITE_PREVIEW = 10;

export function AdminAndProfileView({
  active,
  user,
  onUserUpdated,
}: {
  /** The view stays mounted; the admin lists reload each time it is shown. */
  active: boolean;
  user: UserProfile;
  onUserUpdated: (u: UserProfile) => void;
}) {
  const [fullName, setFullName] = useState(user.full_name);
  const [examProfile, setExamProfile] = useState(user.exam_profile);
  const [examDate, setExamDate] = useState(user.exam_date || "");
  const [dailyGoal, setDailyGoal] = useState(user.daily_goal);
  const [dedupPref, setDedupPref] = useState(user.dedup_ch91_92);
  const [savedMsg, setSavedMsg] = useState("");

  // Change password
  const [currentPw, setCurrentPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [confirmPw, setConfirmPw] = useState("");
  const [pwError, setPwError] = useState("");
  const [pwMsg, setPwMsg] = useState("");
  const [pwBusy, setPwBusy] = useState(false);

  // Admin state
  const [invites, setInvites] = useState<InviteRow[]>([]);
  // How many invites exist on the server; null when it does not say. The list holds the most recent ones only.
  const [invitesTotal, setInvitesTotal] = useState<number | null>(null);
  const [usersList, setUsersList] = useState<UserProfile[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteNote, setInviteNote] = useState("");
  const [generatedLink, setGeneratedLink] = useState("");
  const [copied, setCopied] = useState(false);
  const [profileError, setProfileError] = useState("");
  const [adminError, setAdminError] = useState("");
  const [adminLoadError, setAdminLoadError] = useState("");
  const [adminLoaded, setAdminLoaded] = useState(false);
  const [showAllInvites, setShowAllInvites] = useState(false);
  const adminSeq = useRef(0);
  const isAdmin = user.role === "admin";
  const shownInvites = showAllInvites ? invites : invites.slice(0, INVITE_PREVIEW);
  // The server sends the most recent invites and its own total, so the count never stops silently at the page.
  const invitesBeyondList = invitesTotal !== null ? invitesTotal > invites.length : invites.length >= 100;

  async function saveProfile(e: React.FormEvent) {
    e.preventDefault();
    setSavedMsg("");
    setProfileError("");
    try {
      const res = await apiFetch<{ user: UserProfile }>("/api/auth/profile", {
        method: "PATCH",
        body: JSON.stringify({
          full_name: fullName,
          exam_profile: examProfile,
          exam_date: examDate || "",
          daily_goal: dailyGoal,
          dedup_ch91_92: dedupPref,
        }),
      });
      onUserUpdated(res.user);
      setSavedMsg("Profile saved.");
    } catch (err) {
      setProfileError(`The profile was not saved: ${errorMessage(err, "request failed")}`);
    }
  }

  async function changePassword(e: React.FormEvent) {
    e.preventDefault();
    setPwMsg("");
    setPwError("");
    if (newPw.length < 8) {
      setPwError("The new password must be at least 8 characters.");
      return;
    }
    if (newPw !== confirmPw) {
      setPwError("The new password and its confirmation do not match.");
      return;
    }
    setPwBusy(true);
    try {
      await apiFetch<{ ok: boolean }>("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({ current_password: currentPw, new_password: newPw }),
      });
      setCurrentPw("");
      setNewPw("");
      setConfirmPw("");
      setPwMsg("Password changed. Other devices have been signed out.");
    } catch (err) {
      setPwError(`The password was not changed: ${errorMessage(err, "request failed")}`);
    } finally {
      setPwBusy(false);
    }
  }

  // Never throws: a failed reload is reported in place and is not mistaken for a failed change.
  async function loadAdminData() {
    if (!isAdmin) return;
    const seq = ++adminSeq.current;
    setAdminLoadError("");
    try {
      const [invRes, usrRes] = await Promise.all([
        apiFetch<{ invites: InviteRow[]; total?: number }>("/api/admin/invites"),
        apiFetch<{ users: UserProfile[] }>("/api/admin/users"),
      ]);
      if (seq !== adminSeq.current) return;
      setInvites(invRes.invites);
      setInvitesTotal(typeof invRes.total === "number" ? invRes.total : null);
      setUsersList(usrRes.users);
      setAdminLoaded(true);
    } catch (err) {
      if (seq !== adminSeq.current) return;
      setAdminLoadError(errorMessage(err, "request failed"));
    }
  }

  useEffect(() => {
    if (active) void loadAdminData();
  }, [active, isAdmin]);

  async function adminAction(action: () => Promise<void>, failure: string) {
    setAdminError("");
    try {
      await action();
    } catch (err) {
      setAdminError(`${failure}: ${errorMessage(err, "request failed")}`);
      return;
    }
    await loadAdminData();
  }

  function createInvite(e: React.FormEvent) {
    e.preventDefault();
    void adminAction(async () => {
      const res = await apiFetch<{ token: string }>("/api/admin/invites", {
        method: "POST",
        body: JSON.stringify({
          email_hint: inviteEmail.trim() || null,
          note: inviteNote.trim(),
          role: "resident",
        }),
      });
      setGeneratedLink(`${window.location.origin}/invite?token=${res.token}`);
      setInviteEmail("");
      setInviteNote("");
    }, "The invite was not created");
  }

  function toggleUserActive(u: UserProfile) {
    void adminAction(async () => {
      await apiFetch(`/api/admin/users/${u.user_id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: !u.is_active }),
      });
    }, "The account was not updated");
  }

  return (
    <div className="max-w-4xl space-y-6 pb-10">
      {/* Personal Exam Profile */}
      <form onSubmit={saveProfile} className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 space-y-4">
        <div className="flex items-center gap-2 border-b border-[var(--border)] pb-3">
          <UserCheck className="h-5 w-5 text-[var(--primary)]" />
          <h1 className="text-base font-bold">Exam Profile & Study Preferences</h1>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
          <div>
            <label className="block font-semibold text-[var(--ink-muted)] mb-1">Full Name</label>
            <input
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
            />
          </div>
          <div>
            <label className="block font-semibold text-[var(--ink-muted)] mb-1">Target Exam Profile</label>
            <input
              value={examProfile}
              onChange={(e) => setExamProfile(e.target.value)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
            />
          </div>
          <div>
            <label className="block font-semibold text-[var(--ink-muted)] mb-1">Target Exam Date (compresses FSRS intervals)</label>
            <input
              type="date"
              value={examDate}
              onChange={(e) => setExamDate(e.target.value)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
            />
          </div>
          <div>
            <label className="block font-semibold text-[var(--ink-muted)] mb-1">Daily Recall Target</label>
            <input
              type="number"
              min={5}
              max={200}
              value={dailyGoal}
              onChange={(e) => setDailyGoal(Number(e.target.value))}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
            />
          </div>
        </div>

        <label className="flex items-center gap-2 text-xs font-medium cursor-pointer">
          <input type="checkbox" checked={dedupPref} onChange={(e) => setDedupPref(e.target.checked)} className="accent-[var(--primary)]" />
          <span>Automatically hide redundant Ch 91–92 overview duplicates when reading emergency chapters</span>
        </label>

        {profileError && <ErrorNotice compact message={profileError} />}

        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-[var(--accent)]" role="status">
            {savedMsg}
          </span>
          <button type="submit" className="cursor-pointer rounded-xl bg-[var(--primary)] px-4 py-2 text-xs font-semibold text-white">
            Save Preferences
          </button>
        </div>
      </form>

      {/* Change password */}
      <form onSubmit={changePassword} className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 space-y-4">
        <div className="flex items-center gap-2 border-b border-[var(--border)] pb-3">
          <KeyRound className="h-5 w-5 text-[var(--primary)]" />
          <h2 className="text-base font-bold">Change Password</h2>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 text-xs">
          <div>
            <label htmlFor="pw-current" className="block font-semibold text-[var(--ink-muted)] mb-1">Current Password</label>
            <input
              id="pw-current"
              type="password"
              autoComplete="current-password"
              value={currentPw}
              maxLength={200}
              onChange={(e) => setCurrentPw(e.target.value)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
            />
          </div>
          <div>
            <label htmlFor="pw-new" className="block font-semibold text-[var(--ink-muted)] mb-1">New Password (8+ characters)</label>
            <input
              id="pw-new"
              type="password"
              autoComplete="new-password"
              value={newPw}
              maxLength={200}
              onChange={(e) => setNewPw(e.target.value)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
            />
          </div>
          <div>
            <label htmlFor="pw-confirm" className="block font-semibold text-[var(--ink-muted)] mb-1">Confirm New Password</label>
            <input
              id="pw-confirm"
              type="password"
              autoComplete="new-password"
              value={confirmPw}
              maxLength={200}
              onChange={(e) => setConfirmPw(e.target.value)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
            />
          </div>
        </div>
        {pwError && <ErrorNotice compact message={pwError} />}
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-[var(--accent)]" role="status">
            {pwMsg}
          </span>
          <button
            type="submit"
            disabled={pwBusy || !currentPw || !newPw || !confirmPw}
            className="cursor-pointer rounded-xl bg-[var(--primary)] px-4 py-2 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
          >
            {pwBusy ? "Changing..." : "Change Password"}
          </button>
        </div>
      </form>

      {/* Admin Invite & Resident Roster */}
      {isAdmin && (
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 space-y-5">
          <div className="flex items-center gap-2 border-b border-[var(--border)] pb-3">
            <Shield className="h-5 w-5 text-[var(--amber)]" />
            <h2 className="text-base font-bold">Admin: One-Time Invite Links & Residents</h2>
          </div>

          <form onSubmit={createInvite} className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
            <div>
              <label className="block text-xs font-semibold text-[var(--ink-muted)] mb-1">Restrict to Email (optional)</label>
              <input
                type="email"
                value={inviteEmail}
                onChange={(e) => setInviteEmail(e.target.value)}
                placeholder="resident@hospital.org"
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-xs outline-none"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-[var(--ink-muted)] mb-1">Note</label>
              <input
                value={inviteNote}
                onChange={(e) => setInviteNote(e.target.value)}
                placeholder="FCPS Part 2 Batch 2026"
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-xs outline-none"
              />
            </div>
            <button type="submit" className="cursor-pointer inline-flex items-center justify-center gap-1.5 rounded-xl bg-[var(--primary)] px-4 py-2 text-xs font-semibold text-white">
              <Link2 className="h-3.5 w-3.5" /> Generate 1-Time Invite
            </button>
          </form>

          {adminError && <ErrorNotice compact message={adminError} />}

          {generatedLink && (
            <div className="rounded-xl border border-emerald-500/35 bg-[var(--accent-soft)] p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-mono-num break-all">{generatedLink}</span>
              <button
                type="button"
                onClick={() => {
                  navigator.clipboard.writeText(generatedLink);
                  setCopied(true);
                  setTimeout(() => setCopied(false), 1800);
                }}
                className="cursor-pointer inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1 font-semibold text-white shrink-0"
              >
                {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                <span>{copied ? "Copied" : "Copy Link"}</span>
              </button>
            </div>
          )}

          {adminLoadError && (
            <ErrorNotice
              compact
              message={`The admin lists could not be ${adminLoaded ? "refreshed; the lists below may be out of date" : "loaded"}: ${adminLoadError}`}
              onRetry={() => void loadAdminData()}
            />
          )}
          {!adminLoaded && !adminLoadError && (
            <div className="text-xs text-[var(--ink-muted)]" role="status">
              Loading accounts and invites...
            </div>
          )}

          {/* A failed first load shows the error above instead of an empty "0 accounts" roster. */}
          {adminLoaded && (
            <div className="space-y-2">
              <div className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)] flex items-center gap-1.5">
                <Users className="h-3.5 w-3.5" /> Accounts ({usersList.filter((u) => u.is_active).length} active
                {usersList.some((u) => !u.is_active) ? ` · ${usersList.filter((u) => !u.is_active).length} deactivated` : ""})
              </div>
              <div className="divide-y divide-[var(--border)] rounded-xl border border-[var(--border)] text-xs">
                {usersList.map((u) => (
                  <div key={u.user_id} className="px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div className={u.is_active ? "" : "opacity-60"}>
                      <span className="font-bold">{u.full_name}</span>
                      <span className="ml-2 text-[var(--ink-muted)]">{u.email}</span>
                      <span className="ml-2 font-mono-num uppercase text-[10px] rounded bg-[var(--surface-2)] px-1.5 py-0.5">{u.role}</span>
                      {!u.is_active && (
                        <span className="ml-2 font-mono-num uppercase text-[10px] rounded bg-[var(--danger-soft)] text-[var(--danger)] px-1.5 py-0.5">
                          deactivated
                        </span>
                      )}
                    </div>
                    {u.user_id !== user.user_id && (
                      <button
                        type="button"
                        onClick={() => toggleUserActive(u)}
                        className={`cursor-pointer rounded-lg px-2.5 py-1 font-semibold ${
                          u.is_active ? "bg-[var(--danger-soft)] text-[var(--danger)]" : "bg-[var(--accent-soft)] text-[var(--accent)]"
                        }`}
                      >
                        {u.is_active ? "Deactivate" : "Reactivate"}
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          {invites.length > 0 && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                  Recent Invite Tokens
                  <span className="normal-case tracking-normal" role="status">
                    {" "}
                    ({inviteCountLabel(shownInvites.length, invites.length, invitesTotal)})
                  </span>
                </div>
                {invites.length > INVITE_PREVIEW && (
                  <button
                    type="button"
                    aria-expanded={showAllInvites}
                    onClick={() => setShowAllInvites((v) => !v)}
                    className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] px-2.5 py-1 text-[11px] font-semibold text-[var(--primary)]"
                  >
                    {showAllInvites ? `Show the first ${INVITE_PREVIEW}` : `Show all ${invites.length}`}
                  </button>
                )}
              </div>
              {invitesBeyondList && (
                <p className="text-[11px] text-[var(--ink-muted)]">
                  {invitesTotal !== null
                    ? `${pluralize(invitesTotal - invites.length, "older invite")} not listed here: the server sends the ${invites.length} most recent.`
                    : `The server sends the ${invites.length} most recent invites: older ones may exist and are not listed here.`}
                </p>
              )}
              <div className="divide-y divide-[var(--border)] rounded-xl border border-[var(--border)] text-xs">
                {shownInvites.map((inv) => (
                  <div key={inv.invite_id} className="px-3.5 py-2 flex flex-wrap items-center justify-between gap-2">
                    <span>
                      #{inv.invite_id} {inv.email_hint || "Any email"} {inv.note ? `· ${inv.note}` : ""}
                    </span>
                    <span className="font-mono-num text-[11px] text-[var(--ink-muted)]">
                      {inv.redeemed_at ? `Redeemed (${inv.redeemed_email})` : `Open until ${inv.expires_at.slice(0, 10)}`}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
