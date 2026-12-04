"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  Check,
  Download,
  Folder,
  FolderPlus,
  Layers,
  Printer,
  Search,
  StickyNote,
  Trash2,
} from "lucide-react";
import { apiDownload, apiFetch, errorMessage, tierBadgeClass } from "@/lib/api";
import { HL_COLORS } from "@/lib/highlights";
import type { HighlightColor, UserCardNote, UserFolder, UserHighlight } from "@/lib/types";
import { ErrorNotice } from "../ErrorNotice";

interface NotebookHighlight extends UserHighlight {
  chapter_id: string;
  chapter_title: string;
  tier: number;
  topic_title: string;
}

interface NotebookNote extends UserCardNote {
  chapter_id: string;
  chapter_title: string;
  tier: number;
  topic_title: string;
}

const COLOR_KEYS = Object.keys(HL_COLORS) as HighlightColor[];

export const NotebookView = React.memo(function NotebookView({
  active,
  onOpenCard,
}: {
  /** The notebook stays mounted; it reloads each time it is shown because highlights are made in the reader. */
  active: boolean;
  onOpenCard: (cardId: string) => void;
}) {
  const [folders, setFolders] = useState<UserFolder[]>([]);
  const [highlights, setHighlights] = useState<NotebookHighlight[]>([]);
  const [notes, setNotes] = useState<NotebookNote[]>([]);
  const [folderId, setFolderId] = useState<number | null>(null);
  const [colorFilter, setColorFilter] = useState<string>("");
  const [tierFilter, setTierFilter] = useState<string>("");
  const [query, setQuery] = useState("");
  const [newFolderName, setNewFolderName] = useState("");
  const [newFolderColor, setNewFolderColor] = useState<HighlightColor>("amber");
  const [loading, setLoading] = useState(true);
  const [loadedOnce, setLoadedOnce] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [exportBusy, setExportBusy] = useState(false);
  const [exportError, setExportError] = useState("");
  const exportBusyRef = useRef(false);
  const refreshSeq = useRef(0);

  function buildFilterQs() {
    const p = new URLSearchParams();
    if (folderId !== null) p.set("folder_id", String(folderId));
    if (colorFilter) p.set("color", colorFilter);
    if (tierFilter) p.set("tier", tierFilter);
    if (query.trim()) p.set("q", query.trim());
    return p.toString();
  }

  async function refresh() {
    const seq = ++refreshSeq.current;
    setLoading(true);
    setLoadError("");
    try {
      const qs = buildFilterQs();
      const res = await apiFetch<{ folders: UserFolder[]; highlights: NotebookHighlight[]; notes: NotebookNote[] }>(
        `/api/notebook${qs ? `?${qs}` : ""}`
      );
      if (seq !== refreshSeq.current) return;
      setFolders(res.folders);
      setHighlights(res.highlights);
      setNotes(res.notes);
      setLoadedOnce(true);
    } catch (err) {
      if (seq !== refreshSeq.current) return;
      setLoadError(errorMessage(err, "The notebook could not be loaded."));
    } finally {
      if (seq === refreshSeq.current) setLoading(false);
    }
  }

  useEffect(() => {
    if (!active) return;
    const t = setTimeout(refresh, 140);
    return () => clearTimeout(t);
  }, [active, folderId, colorFilter, tierFilter, query]);

  // A failed change must be visible: a silent failure would look like a promoted or deleted item.
  async function guarded(action: () => Promise<void>, failure: string) {
    setActionError("");
    try {
      await action();
    } catch (err) {
      setActionError(`${failure}: ${errorMessage(err, "request failed")}`);
    }
  }

  function handleCreateFolder(e: React.FormEvent) {
    e.preventDefault();
    if (!newFolderName.trim()) return;
    void guarded(async () => {
      await apiFetch("/api/folders", {
        method: "POST",
        body: JSON.stringify({ name: newFolderName.trim(), color: newFolderColor }),
      });
      setNewFolderName("");
      await refresh();
    }, "The folder was not created");
  }

  function handleDeleteFolder(id: number) {
    void guarded(async () => {
      await apiFetch(`/api/folders/${id}`, { method: "DELETE" });
      if (folderId === id) setFolderId(null);
      await refresh();
    }, "The folder was not deleted");
  }

  function handlePromote(hlId: number) {
    void guarded(async () => {
      await apiFetch(`/api/highlights/${hlId}/to-flashcard`, { method: "POST", body: JSON.stringify({}) });
      setHighlights((prev) => prev.map((h) => (h.highlight_id === hlId ? { ...h, promoted_to_fsrs: true } : h)));
    }, "The highlight was not promoted to FSRS");
  }

  function handleDeleteHighlight(hlId: number) {
    void guarded(async () => {
      await apiFetch(`/api/highlights/${hlId}`, { method: "DELETE" });
      await refresh();
    }, "The highlight was not deleted");
  }

  function handleDeleteNote(noteId: number) {
    void guarded(async () => {
      await apiFetch(`/api/notes/${noteId}`, { method: "DELETE" });
      await refresh();
    }, "The note was not deleted");
  }

  const exportUrl = `/api/notebook/export${buildFilterQs() ? `?${buildFilterQs()}` : ""}`;

  // Fetched (not a bare link), so an expired session or a server error is reported here instead of saving a broken file.
  async function exportNotebook() {
    if (exportBusyRef.current) return;
    exportBusyRef.current = true;
    setExportBusy(true);
    setExportError("");
    try {
      await apiDownload(exportUrl, "sutton-fcps-notebook.md");
    } catch (err) {
      setExportError(`The notebook was not exported: ${errorMessage(err, "request failed")}`);
    } finally {
      exportBusyRef.current = false;
      setExportBusy(false);
    }
  }

  return (
    <div className="space-y-4 pb-10">
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-3">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <h1 className="text-lg font-bold flex items-center gap-2">
              <StickyNote className="h-5 w-5 text-[var(--primary)]" /> My Study Notebook & Classified Highlights
            </h1>
            <p className="text-xs text-[var(--ink-muted)] mt-0.5">
              All persistent highlights and bedside notes organized by custom folders & color categories across Sutton 8e.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={exportBusy}
              aria-busy={exportBusy}
              onClick={() => void exportNotebook()}
              className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-1.5 text-xs font-semibold disabled:opacity-60"
            >
              <Download className="h-3.5 w-3.5 text-[var(--primary)]" /> {exportBusy ? "Exporting..." : "Export .md"}
            </button>
            <button
              type="button"
              onClick={() => window.print()}
              className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-1.5 text-xs font-semibold"
            >
              <Printer className="h-3.5 w-3.5 text-[var(--primary)]" /> Print Sheet
            </button>
          </div>
        </div>
        {exportError && <ErrorNotice compact message={exportError} onRetry={() => void exportNotebook()} />}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-[270px_1fr] gap-4 items-start">
        {/* Custom Folders Manager */}
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-3.5 space-y-3">
          <div className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)] flex items-center gap-1.5">
            <Folder className="h-3.5 w-3.5 text-[var(--primary)]" /> Classification Folders
          </div>

          <div className="space-y-1 text-xs">
            <button
              type="button"
              onClick={() => setFolderId(null)}
              className={`cursor-pointer w-full flex items-center justify-between rounded-xl px-3 py-2 font-semibold transition ${
                folderId === null ? "bg-[var(--primary-soft)] text-[var(--primary)]" : "hover:bg-[var(--surface-2)]"
              }`}
            >
              <span>All Folders</span>
              <span className="font-mono-num text-[11px]">{highlights.length + notes.length}</span>
            </button>

            {folders.map((f) => (
              <div
                key={f.folder_id}
                className={`flex items-center justify-between rounded-xl px-3 py-2 transition ${
                  folderId === f.folder_id ? "bg-[var(--primary-soft)] text-[var(--primary)]" : "hover:bg-[var(--surface-2)]"
                }`}
              >
                <button
                  type="button"
                  onClick={() => setFolderId(f.folder_id)}
                  className="cursor-pointer flex items-center gap-2 font-semibold min-w-0 flex-1 text-left"
                >
                  <span className={`h-2.5 w-2.5 rounded-full shrink-0 ${HL_COLORS[f.color]?.swatchBg || "bg-amber-400"}`} />
                  <span className="truncate">{f.name}</span>
                </button>
                <div className="flex items-center gap-1.5 shrink-0">
                  <span className="font-mono-num text-[11px] text-[var(--ink-muted)]">{f.highlight_count + f.note_count}</span>
                  <button
                    type="button"
                    onClick={() => handleDeleteFolder(f.folder_id)}
                    aria-label={`Delete folder ${f.name}`}
                    className="cursor-pointer text-[var(--ink-muted)] hover:text-[var(--danger)]"
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                </div>
              </div>
            ))}
          </div>

          <form onSubmit={handleCreateFolder} className="pt-2 border-t border-[var(--border)] space-y-2">
            <div className="text-[11px] font-semibold text-[var(--ink-muted)] flex items-center gap-1">
              <FolderPlus className="h-3.5 w-3.5 text-[var(--primary)]" /> New Custom Folder
            </div>
            <input
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              placeholder="Folder name..."
              className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs outline-none"
            />
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1">
                {COLOR_KEYS.map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => setNewFolderColor(c)}
                    className={`cursor-pointer h-4 w-4 rounded-full ${HL_COLORS[c].swatchBg} ${
                      newFolderColor === c ? "ring-2 ring-offset-1 ring-[var(--ink)]" : "opacity-60"
                    }`}
                  />
                ))}
              </div>
              <button type="submit" className="cursor-pointer rounded-lg bg-[var(--primary)] px-2.5 py-1 text-[11px] font-semibold text-white">
                Create
              </button>
            </div>
          </form>
        </div>

        {/* Highlights + Notes Feed */}
        <div className="min-w-0 space-y-4">
          <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-3 flex flex-wrap items-center gap-2 text-xs">
            <div className="relative w-full sm:w-auto sm:flex-1 sm:min-w-[180px]">
              <Search className="h-3.5 w-3.5 text-[var(--ink-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Filter highlights, notes, or tags..."
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] pl-8 pr-3 py-1.5 text-xs outline-none focus:ring-2 focus:ring-[var(--primary)]"
              />
            </div>

            <div className="flex flex-wrap items-center gap-1">
              <button
                type="button"
                onClick={() => setColorFilter("")}
                className={`cursor-pointer rounded-lg border px-2 py-1 text-[11px] font-semibold ${
                  !colorFilter ? "bg-[var(--primary)] text-white border-[var(--primary)]" : "border-[var(--border)] text-[var(--ink-muted)]"
                }`}
              >
                All Colors
              </button>
              {COLOR_KEYS.map((c) => (
                <button
                  key={c}
                  type="button"
                  onClick={() => setColorFilter(colorFilter === c ? "" : c)}
                  className={`cursor-pointer inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-semibold ${
                    colorFilter === c ? HL_COLORS[c].badgeClass : "border-[var(--border)] text-[var(--ink-muted)]"
                  }`}
                >
                  <span className={`h-2 w-2 rounded-full ${HL_COLORS[c].swatchBg}`} />
                  <span>{HL_COLORS[c].label}</span>
                </button>
              ))}
            </div>

            <select
              aria-label="Tier filter"
              value={tierFilter}
              onChange={(e) => setTierFilter(e.target.value)}
              className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs outline-none"
            >
              <option value="">All Tiers</option>
              <option value="1">Tier 1 Core</option>
              <option value="2">Tier 2 Moderate</option>
              <option value="3">Tier 3 Low Yield</option>
            </select>
          </div>

          {actionError && <ErrorNotice message={actionError} />}

          {loadError ? (
            <ErrorNotice message={loadError} onRetry={() => void refresh()} />
          ) : loading && !loadedOnce ? (
            <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center text-xs text-[var(--ink-muted)]" role="status">
              Loading notebook items...
            </div>
          ) : highlights.length === 0 && notes.length === 0 ? (
            <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center space-y-1.5">
              <div className="text-sm font-bold">No Saved Highlights or Notes Yet</div>
              <p className="text-xs text-[var(--ink-muted)]">
                Open any chapter card, select text to highlight & classify it, or click the Note icon beside Bookmark.
              </p>
            </div>
          ) : (
            <div className="space-y-3">
              {highlights.map((h) => (
                <div key={`hl-${h.highlight_id}`} className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className={`rounded border px-2 py-0.5 font-bold ${HL_COLORS[h.color].badgeClass}`}>
                        {HL_COLORS[h.color].label}
                      </span>
                      {h.folder_name && (
                        <span className="rounded bg-[var(--surface-2)] px-2 py-0.5 font-semibold">{h.folder_name}</span>
                      )}
                      {h.custom_tag && <span className="font-mono-num text-[var(--primary)]">#{h.custom_tag}</span>}
                      <span className={`font-bold px-1.5 py-0.5 rounded border ${tierBadgeClass(h.tier)}`}>T{h.tier}</span>
                      <span className="font-mono-num text-[var(--ink-muted)]">{h.chapter_id}</span>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        disabled={!!h.promoted_to_fsrs}
                        onClick={() => handlePromote(h.highlight_id)}
                        className={`cursor-pointer inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 sm:py-1 font-semibold ${
                          h.promoted_to_fsrs
                            ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                            : "bg-[var(--surface-2)] text-[var(--primary)] hover:bg-[var(--primary-soft)]"
                        }`}
                      >
                        {h.promoted_to_fsrs ? <Check className="h-3 w-3" /> : <Layers className="h-3 w-3" />}
                        <span>{h.promoted_to_fsrs ? "In FSRS" : "Promote to FSRS"}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => onOpenCard(h.card_id)}
                        className="cursor-pointer inline-flex items-center gap-1 rounded-lg bg-[var(--primary-soft)] text-[var(--primary)] px-2.5 py-1.5 sm:py-1 font-semibold max-w-[200px] sm:max-w-[280px]"
                      >
                        <span className="truncate">{h.topic_title}</span>
                        <ArrowUpRight className="h-3.5 w-3.5 shrink-0" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteHighlight(h.highlight_id)}
                        aria-label="Delete highlight"
                        className="cursor-pointer p-1.5 text-[var(--ink-muted)] hover:text-[var(--danger)]"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  <p className="text-sm font-medium leading-relaxed text-[var(--ink)] break-words">&ldquo;{h.quote_text}&rdquo;</p>
                  {h.note && <p className="text-xs text-[var(--ink-muted)] bg-[var(--surface-2)] rounded-lg px-3 py-1.5 break-words">Note: {h.note}</p>}
                </div>
              ))}

              {notes.map((n) => (
                <div key={`nt-${n.note_id}`} className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className={`rounded border px-2 py-0.5 font-bold ${HL_COLORS[n.color].badgeClass}`}>
                        Note · {HL_COLORS[n.color].label}
                      </span>
                      {n.folder_name && (
                        <span className="rounded bg-[var(--surface-2)] px-2 py-0.5 font-semibold">{n.folder_name}</span>
                      )}
                      {n.custom_tag && <span className="font-mono-num text-[var(--primary)]">#{n.custom_tag}</span>}
                      <span className={`font-bold px-1.5 py-0.5 rounded border ${tierBadgeClass(n.tier)}`}>T{n.tier}</span>
                      <span className="font-mono-num text-[var(--ink-muted)]">{n.chapter_id}</span>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => onOpenCard(n.card_id)}
                        className="cursor-pointer inline-flex items-center gap-1 rounded-lg bg-[var(--primary-soft)] text-[var(--primary)] px-2.5 py-1.5 sm:py-1 font-semibold max-w-[200px] sm:max-w-[280px]"
                      >
                        <span className="truncate">{n.topic_title}</span>
                        <ArrowUpRight className="h-3.5 w-3.5 shrink-0" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteNote(n.note_id)}
                        aria-label="Delete note"
                        className="cursor-pointer p-1.5 text-[var(--ink-muted)] hover:text-[var(--danger)]"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  <p className="text-xs leading-relaxed text-[var(--ink)] whitespace-pre-wrap break-words">{n.body}</p>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
});
