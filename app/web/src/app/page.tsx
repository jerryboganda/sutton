"use client";

import React, { useEffect, useRef, useState } from "react";
import { apiFetch, onUnauthorized } from "@/lib/api";
import type { UserProfile } from "@/lib/types";
import { LoginGate } from "@/components/LoginGate";
import { AppShell } from "@/components/AppShell";

export default function HomePage() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [checking, setChecking] = useState(true);
  const [sessionExpired, setSessionExpired] = useState(false);
  const userRef = useRef<UserProfile | null>(null);
  userRef.current = user;

  useEffect(() => {
    apiFetch<{ user: UserProfile }>("/api/auth/me")
      .then((res) => setUser(res.user))
      .catch(() => setUser(null))
      .finally(() => setChecking(false));
  }, []);

  // Any API call answering 401 means the session ended: return to the login gate instead of showing empty views.
  useEffect(() => {
    return onUnauthorized(() => {
      if (!userRef.current) return;
      setSessionExpired(true);
      setUser(null);
    });
  }, []);

  async function handleLogout() {
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    setSessionExpired(false);
    setUser(null);
  }

  if (checking) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[var(--bg)] text-xs text-[var(--ink-muted)]">
        Verifying session...
      </div>
    );
  }

  if (!user) {
    return (
      <LoginGate
        onAuthenticated={(u) => {
          setSessionExpired(false);
          setUser(u);
        }}
        notice={sessionExpired ? "Your session expired. Sign in again to continue where you left off." : ""}
      />
    );
  }

  return <AppShell user={user} onUserChange={setUser} onLogout={handleLogout} />;
}
