"use client";

import React, { useRef } from "react";
import { ErrorNotice } from "../../ErrorNotice";

/**
 * "Showing n of N" for one result layer, with Load more / Load all.
 * A partial list is always labelled as partial; "all shown" appears only when n reaches N.
 * A failed or stalled load is shown in both blocks, so it is visible next to whichever button was used.
 */
export function LayerStatus({
  noun,
  shown,
  total,
  busy,
  error,
  stalled,
  pageSize,
  onMore,
  onAll,
  position,
}: {
  noun: string;
  shown: number;
  total: number;
  busy: "more" | "all" | null;
  error: string;
  stalled: boolean;
  pageSize: number;
  onMore: () => void;
  onAll: () => void;
  position: "top" | "bottom";
}) {
  // Retry repeats the request that failed: "Load all" stays "Load all".
  const lastMode = useRef<"more" | "all">("more");
  if (busy) lastMode.current = busy;

  if (total === 0) return null;
  const remaining = Math.max(0, total - shown);
  const complete = remaining === 0;
  const retry = () => (lastMode.current === "all" ? onAll() : onMore());
  // Both blocks show the message; only the lower one is announced, so a screen reader reads it once.
  const announce = position === "bottom";
  const notice = error ? (
    <ErrorNotice compact announce={announce} message={`More ${noun} could not be loaded: ${error}`} onRetry={busy ? undefined : retry} />
  ) : stalled ? (
    <ErrorNotice
      compact
      announce={announce}
      message={`The server returned no further rows: ${remaining} of ${total} ${noun} are still not shown.`}
      onRetry={busy ? undefined : retry}
    />
  ) : null;

  if (position === "top") {
    return (
      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ink-muted)]">
          <span role="status" aria-live="polite">
            Showing <strong className="font-mono-num text-[var(--ink)]">{shown}</strong> of{" "}
            <strong className="font-mono-num text-[var(--ink)]">{total}</strong> {noun}
            {complete ? " (all loaded)" : ""}
          </span>
          {!complete && (
            <button
              type="button"
              disabled={!!busy}
              onClick={onAll}
              className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] px-2.5 py-1 font-semibold text-[var(--primary)] disabled:opacity-50"
            >
              {busy === "all" ? "Loading all..." : `Load all ${total}`}
            </button>
          )}
        </div>
        {notice}
      </div>
    );
  }

  return (
    <div className="space-y-2 pt-2">
      {notice}
      <div className="flex flex-wrap items-center justify-center gap-2 text-xs">
        <span className="text-[var(--ink-muted)]">
          {complete ? (
            <>
              All <span className="font-mono-num">{total}</span> {noun} shown
            </>
          ) : (
            <>
              <span className="font-mono-num">{shown}</span> of <span className="font-mono-num">{total}</span> {noun} shown
            </>
          )}
        </span>
        {!complete && (
          <>
            <button
              type="button"
              disabled={!!busy}
              onClick={onMore}
              className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] px-4 py-2 font-semibold disabled:opacity-50"
            >
              {busy === "more" ? "Loading..." : `Load ${Math.min(pageSize, remaining)} more`}
            </button>
            <button
              type="button"
              disabled={!!busy}
              onClick={onAll}
              className="cursor-pointer rounded-xl border border-[var(--primary)] bg-[var(--surface)] px-4 py-2 font-semibold text-[var(--primary)] disabled:opacity-50"
            >
              {busy === "all" ? "Loading all..." : `Load all ${total}`}
            </button>
          </>
        )}
      </div>
    </div>
  );
}
