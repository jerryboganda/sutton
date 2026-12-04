"use client";

import React from "react";
import { RefreshCw, ShieldAlert } from "lucide-react";

/** Visible, announced failure state with an optional Retry. Rendered instead of an empty or "complete" state. */
export function ErrorNotice({
  message,
  onRetry,
  retryLabel = "Retry",
  compact = false,
  announce = true,
  className = "",
}: {
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
  compact?: boolean;
  /** False for a second copy of a message that is already announced elsewhere on the page. */
  announce?: boolean;
  className?: string;
}) {
  return (
    <div
      role={announce ? "alert" : undefined}
      className={`flex flex-wrap items-center justify-between gap-2 border border-red-500/30 bg-[var(--danger-soft)] text-[var(--danger)] ${
        compact ? "rounded-lg px-2.5 py-1.5 text-[11px]" : "rounded-2xl px-4 py-3 text-xs"
      } ${className}`}
    >
      <span className="flex items-start gap-2 min-w-0 font-medium">
        <ShieldAlert className={`${compact ? "h-3.5 w-3.5" : "h-4 w-4"} shrink-0 mt-0.5`} aria-hidden="true" />
        <span className="break-words min-w-0">{message}</span>
      </span>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="cursor-pointer inline-flex items-center gap-1 rounded-lg border border-red-500/40 bg-[var(--surface)] px-2.5 py-1 text-[11px] font-semibold text-[var(--danger)] hover:opacity-90 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--primary)] shrink-0"
        >
          <RefreshCw className="h-3 w-3" aria-hidden="true" /> {retryLabel}
        </button>
      )}
    </div>
  );
}
