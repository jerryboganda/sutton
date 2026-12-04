"use client";

import React, { useEffect, useRef, useState } from "react";
import { Bookmark, CheckCircle2, Layers, Play, Timer } from "lucide-react";
import { apiFetch, errorMessage, tierBadgeClass } from "@/lib/api";
import type { ProgressFlags, TopicLaunchParams, TopicQueueItem, TopicQueueState } from "@/lib/types";
import { ErrorNotice } from "../../ErrorNotice";

export function BookmarksPanel({
  active,
  progressOverrides,
  onStartQueue,
  onLaunchFsrs,
  onLaunchToacs,
}: {
  /** True while this sub-tab is on screen; the list refreshes each time it becomes visible. */
  active: boolean;
  progressOverrides: Record<string, ProgressFlags>;
  onStartQueue: (queue: TopicQueueState) => void;
  onLaunchFsrs: (params: TopicLaunchParams) => void;
  onLaunchToacs: (params: TopicLaunchParams) => void;
}) {
  const [bookmarks, setBookmarks] = useState<TopicQueueItem[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const seq = useRef(0);

  async function refreshBookmarks() {
    const id = ++seq.current;
    setError("");
    try {
      const res = await apiFetch<{ bookmarks: TopicQueueItem[] }>("/api/bookmarks");
      if (id !== seq.current) return;
      setBookmarks(res.bookmarks);
      setLoaded(true);
    } catch (err) {
      if (id !== seq.current) return;
      setError(errorMessage(err, "Your bookmarks could not be loaded."));
    }
  }

  useEffect(() => {
    if (active) void refreshBookmarks();
  }, [active]);

  const isMastered = (it: TopicQueueItem) => progressOverrides[it.card_id]?.mastered ?? !!it.mastered;
  const queueItems = bookmarks.map((it) => ({ ...it, mastered: isMastered(it) }));

  return (
    <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 sm:p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] pb-3">
        <div>
          <h2 className="text-base font-bold flex items-center gap-2">
            <Bookmark className="h-4 w-4 text-[var(--amber)]" /> Bookmarked Sutton Topics{loaded ? ` (${bookmarks.length})` : ""}
          </h2>
          <p className="text-xs text-[var(--ink-muted)]">Every card or verbatim source section you bookmarked across both volumes.</p>
        </div>
        {loaded && !error && bookmarks.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => onStartQueue({ title: "Bookmarks", items: queueItems, index: 0 })}
              className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-3 py-1.5 text-xs font-semibold text-white"
            >
              <Play className="h-3.5 w-3.5" /> Study All {bookmarks.length} Bookmarks
            </button>
            <button
              type="button"
              onClick={() => onLaunchFsrs({ bookmarkedOnly: true, cram: true })}
              className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-semibold"
            >
              <Layers className="h-3.5 w-3.5 text-[var(--accent)]" /> Drill in FSRS / Cram
            </button>
            <button
              type="button"
              onClick={() => onLaunchToacs({ bookmarkedOnly: true })}
              className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-semibold"
            >
              <Timer className="h-3.5 w-3.5 text-[var(--amber)]" /> TOACS
            </button>
          </div>
        )}
      </div>

      {error ? (
        <ErrorNotice message={error} onRetry={() => void refreshBookmarks()} />
      ) : !loaded ? (
        <p className="text-xs text-[var(--ink-muted)] text-center py-8" role="status">
          Loading bookmarks...
        </p>
      ) : bookmarks.length === 0 ? (
        <p className="text-xs text-[var(--ink-muted)] text-center py-8">
          No bookmarked cards yet. Click the Bookmark icon in the Reader header to add cards here.
        </p>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
          {bookmarks.map((b, idx) => (
            <button
              key={b.card_id}
              type="button"
              onClick={() => onStartQueue({ title: "Bookmarks", items: queueItems, index: idx })}
              className="cursor-pointer text-left rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] p-3 transition"
            >
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="font-mono-num font-bold text-[var(--primary)]">
                  Vol {b.volume} · {b.chapter_id}
                  {b.is_raw_fallback ? " · Verbatim Source" : ""}
                </span>
                <span className={`px-1.5 py-0.5 rounded border font-bold ${tierBadgeClass(b.tier)}`}>T{b.tier}</span>
              </div>
              <div className="text-xs font-bold text-[var(--ink)] mt-1 flex items-center justify-between gap-2">
                <span>{b.topic_title}</span>
                {isMastered(b) && (
                  <span className="shrink-0" title="Mastered">
                    <CheckCircle2 className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                    <span className="sr-only">Mastered</span>
                  </span>
                )}
              </div>
              <div className="text-[11px] text-[var(--ink-muted)] mt-0.5">{b.chapter_title}</div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
