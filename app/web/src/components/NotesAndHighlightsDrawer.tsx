"use client";

import React, { useRef, useState } from "react";
import { FolderPlus, Layers, Plus, StickyNote, Trash2, X, Check } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { HL_COLORS, type SelectionAnchor } from "@/lib/highlights";
import { useDialogFocus, useLatestRef } from "@/lib/hooks";
import type { HighlightColor, UserCardNote, UserFolder, UserHighlight } from "@/lib/types";

const COLOR_KEYS = Object.keys(HL_COLORS) as HighlightColor[];

export function NotesAndHighlightsDrawer({
  open,
  onClose,
  cardId,
  topicTitle,
  folders,
  highlights,
  notes,
  pendingSelection,
  focusedHighlightId,
  onClearPendingSelection,
  onFoldersChange,
  onHighlightsChange,
  onNotesChange,
}: {
  open: boolean;
  onClose: () => void;
  cardId: string;
  topicTitle: string;
  folders: UserFolder[];
  highlights: UserHighlight[];
  notes: UserCardNote[];
  pendingSelection: SelectionAnchor | null;
  focusedHighlightId: number | null;
  onClearPendingSelection: () => void;
  /** Changes are passed as updates of the latest list, so two changes in quick succession cannot undo each other. */
  onFoldersChange: (update: (prev: UserFolder[]) => UserFolder[]) => void;
  onHighlightsChange: (update: (prev: UserHighlight[]) => UserHighlight[]) => void;
  onNotesChange: (update: (prev: UserCardNote[]) => UserCardNote[]) => void;
}) {
  const [hlColor, setHlColor] = useState<HighlightColor>("amber");
  const [hlFolderId, setHlFolderId] = useState<string>("");
  const [hlTag, setHlTag] = useState("");
  const [hlNote, setHlNote] = useState("");

  const [noteBody, setNoteBody] = useState("");
  const [noteColor, setNoteColor] = useState<HighlightColor>("amber");
  const [noteFolderId, setNoteFolderId] = useState<string>("");
  const [noteTag, setNoteTag] = useState("");

  const [showNewFolder, setShowNewFolder] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");
  const [newFolderColor, setNewFolderColor] = useState<HighlightColor>("amber");
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");

  const dialogRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const cardRef = useLatestRef(cardId);
  // Focus moves into the drawer and stays there; Escape closes it even from one of its text fields.
  useDialogFocus(dialogRef, open, { onEscape: onClose, initialFocus: panelRef });

  if (!open) return null;

  async function handleCreateFolder() {
    const clean = newFolderName.trim();
    if (!clean) return;
    setErrorMsg("");
    try {
      const res = await apiFetch<{ folder: UserFolder }>("/api/folders", {
        method: "POST",
        body: JSON.stringify({ name: clean, color: newFolderColor }),
      });
      onFoldersChange((prev) =>
        [...prev.filter((f) => f.folder_id !== res.folder.folder_id), res.folder].sort((a, b) => a.name.localeCompare(b.name))
      );
      setHlFolderId(String(res.folder.folder_id));
      setNoteFolderId(String(res.folder.folder_id));
      setNewFolderName("");
      setShowNewFolder(false);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not create folder.");
    }
  }

  async function handleSavePendingHighlight(e: React.FormEvent) {
    e.preventDefault();
    if (!pendingSelection) return;
    const forCard = cardId;
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await apiFetch<{ highlight: UserHighlight }>(`/api/cards/${encodeURIComponent(forCard)}/highlights`, {
        method: "POST",
        body: JSON.stringify({
          section_key: pendingSelection.sectionKey,
          item_index: pendingSelection.itemIndex,
          start_offset: pendingSelection.startOffset,
          end_offset: pendingSelection.endOffset,
          quote_text: pendingSelection.quoteText,
          color: hlColor,
          folder_id: hlFolderId ? Number(hlFolderId) : null,
          custom_tag: hlTag.trim(),
          note: hlNote.trim(),
        }),
      });
      // Saved for the card it was made on; if another card is open by now it must not join that card's list.
      if (cardRef.current !== forCard) return;
      // By id: a refreshed copy of the card may already hold this highlight.
      onHighlightsChange((prev) => (prev.some((h) => h.highlight_id === res.highlight.highlight_id) ? prev : [...prev, res.highlight]));
      onClearPendingSelection();
      setHlTag("");
      setHlNote("");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save highlight.");
    } finally {
      setBusy(false);
    }
  }

  async function handleAddNote(e: React.FormEvent) {
    e.preventDefault();
    if (!noteBody.trim()) return;
    const forCard = cardId;
    setBusy(true);
    setErrorMsg("");
    try {
      const res = await apiFetch<{ note: UserCardNote }>(`/api/cards/${encodeURIComponent(forCard)}/notes`, {
        method: "POST",
        body: JSON.stringify({
          body: noteBody.trim(),
          color: noteColor,
          folder_id: noteFolderId ? Number(noteFolderId) : null,
          custom_tag: noteTag.trim(),
        }),
      });
      if (cardRef.current !== forCard) return;
      onNotesChange((prev) => (prev.some((n) => n.note_id === res.note.note_id) ? prev : [res.note, ...prev]));
      setNoteBody("");
      setNoteTag("");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save note.");
    } finally {
      setBusy(false);
    }
  }

  // Every change reports its failure in the drawer; a silent failure here would look like a saved highlight or note.
  async function guarded(action: () => Promise<void>, failure: string) {
    setErrorMsg("");
    try {
      await action();
    } catch (err) {
      setErrorMsg(`${failure}: ${err instanceof Error && err.message ? err.message : "request failed"}`);
    }
  }

  function updateHighlight(id: number, patch: Record<string, unknown>) {
    return guarded(async () => {
      const res = await apiFetch<{ highlight: UserHighlight }>(`/api/highlights/${id}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      onHighlightsChange((prev) => prev.map((h) => (h.highlight_id === id ? res.highlight : h)));
    }, "The highlight was not updated");
  }

  function removeHighlight(id: number) {
    return guarded(async () => {
      await apiFetch(`/api/highlights/${id}`, { method: "DELETE" });
      onHighlightsChange((prev) => prev.filter((h) => h.highlight_id !== id));
    }, "The highlight was not deleted");
  }

  function promoteHighlight(h: UserHighlight) {
    return guarded(async () => {
      await apiFetch(`/api/highlights/${h.highlight_id}/to-flashcard`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      onHighlightsChange((prev) => prev.map((it) => (it.highlight_id === h.highlight_id ? { ...it, promoted_to_fsrs: true } : it)));
    }, "The highlight was not added to the FSRS deck");
  }

  function updateNote(id: number, patch: Record<string, unknown>) {
    return guarded(async () => {
      const res = await apiFetch<{ note: UserCardNote }>(`/api/notes/${id}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      onNotesChange((prev) => prev.map((n) => (n.note_id === id ? res.note : n)));
    }, "The note was not updated");
  }

  function removeNote(id: number) {
    return guarded(async () => {
      await apiFetch(`/api/notes/${id}`, { method: "DELETE" });
      onNotesChange((prev) => prev.filter((n) => n.note_id !== id));
    }, "The note was not deleted");
  }

  return (
    <div
      ref={dialogRef}
      className="fixed inset-0 z-50 flex justify-end bg-slate-950/50 backdrop-blur-[1px]"
      role="dialog"
      aria-modal="true"
      aria-label="Notes and Highlights Drawer"
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        className="w-full sm:max-w-xl h-[100dvh] bg-[var(--surface)] border-l border-[var(--border)] flex flex-col shadow-2xl outline-none"
      >
        <div className="flex items-center justify-between px-4 sm:px-5 py-3.5 border-b border-[var(--border)]">
          <div className="min-w-0">
            <div className="flex items-center gap-2 text-sm font-bold">
              <StickyNote className="h-4 w-4 text-[var(--primary)] shrink-0" />
              <span>Notes & Highlights</span>
              <span className="font-mono-num text-[11px] rounded-full bg-[var(--surface-2)] px-2 py-0.5">
                {notes.length + highlights.length}
              </span>
            </div>
            <p className="text-[11px] text-[var(--ink-muted)] truncate mt-0.5">{topicTitle}</p>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setShowNewFolder((v) => !v)}
              className="cursor-pointer inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1 text-[11px] font-semibold hover:border-[var(--primary)]"
            >
              <FolderPlus className="h-3.5 w-3.5 text-[var(--primary)]" /> Folder
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close notes drawer"
              className="cursor-pointer rounded-lg p-1.5 text-[var(--ink-muted)] hover:bg-[var(--surface-2)]"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-5 text-xs">
          {errorMsg && (
            <div role="alert" className="rounded-xl border border-red-500/30 bg-[var(--danger-soft)] px-3 py-2 text-[var(--danger)]">
              {errorMsg}
            </div>
          )}

          {/* Inline Custom Folder Creator */}
          {showNewFolder && (
            <div className="rounded-xl border border-[var(--primary)]/40 bg-[var(--surface-2)] p-3 space-y-2.5">
              <div className="font-bold text-[11px] uppercase tracking-wider text-[var(--primary)]">Create Custom Classification Folder</div>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  value={newFolderName}
                  onChange={(e) => setNewFolderName(e.target.value)}
                  placeholder="e.g. Chest Viva, Physics Cutoffs..."
                  className="flex-1 min-w-[160px] rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs outline-none"
                />
                <div className="flex items-center gap-1">
                  {COLOR_KEYS.map((c) => (
                    <button
                      key={c}
                      type="button"
                      onClick={() => setNewFolderColor(c)}
                      title={HL_COLORS[c].label}
                      className={`cursor-pointer h-5 w-5 rounded-full ${HL_COLORS[c].swatchBg} ${
                        newFolderColor === c ? "ring-2 ring-offset-2 ring-[var(--ink)]" : "opacity-70"
                      }`}
                    />
                  ))}
                </div>
                <button
                  type="button"
                  onClick={handleCreateFolder}
                  className="cursor-pointer rounded-lg bg-[var(--primary)] px-3 py-1.5 font-semibold text-white"
                >
                  Add
                </button>
              </div>
            </div>
          )}

          {/* Pending Text Selection Composer */}
          {pendingSelection && (
            <form onSubmit={handleSavePendingHighlight} className="rounded-2xl border-2 border-[var(--primary)] bg-[var(--primary-soft)] p-3.5 space-y-3">
              <div className="flex items-center justify-between">
                <span className="font-bold text-[11px] uppercase tracking-wider text-[var(--primary)]">Save Selected Highlight</span>
                <button type="button" onClick={onClearPendingSelection} className="cursor-pointer text-[var(--ink-muted)] hover:text-[var(--ink)]">
                  Cancel
                </button>
              </div>
              <blockquote className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-2 italic text-[var(--ink)]">
                &ldquo;{pendingSelection.quoteText}&rdquo;
              </blockquote>
              <div className="flex flex-wrap items-center gap-2">
                {COLOR_KEYS.map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => setHlColor(c)}
                    className={`cursor-pointer inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-semibold ${
                      hlColor === c ? HL_COLORS[c].badgeClass : "border-[var(--border)] bg-[var(--surface)] text-[var(--ink-muted)]"
                    }`}
                  >
                    <span className={`h-2.5 w-2.5 rounded-full ${HL_COLORS[c].swatchBg}`} />
                    <span>{HL_COLORS[c].label}</span>
                  </button>
                ))}
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <select
                  aria-label="Highlight Folder"
                  value={hlFolderId}
                  onChange={(e) => setHlFolderId(e.target.value)}
                  className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs outline-none"
                >
                  <option value="">No Folder (Color Only)</option>
                  {folders.map((f) => (
                    <option key={f.folder_id} value={f.folder_id}>
                      {f.name}
                    </option>
                  ))}
                </select>
                <input
                  value={hlTag}
                  onChange={(e) => setHlTag(e.target.value)}
                  placeholder="Optional tag (e.g. Mnemonic)"
                  className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs outline-none"
                />
              </div>
              <textarea
                rows={2}
                value={hlNote}
                onChange={(e) => setHlNote(e.target.value)}
                placeholder="Optional note about this highlighted phrase..."
                className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface)] p-2 text-xs outline-none"
              />
              <button
                type="submit"
                disabled={busy}
                className="cursor-pointer w-full rounded-xl bg-[var(--primary)] py-2 font-semibold text-white hover:opacity-95"
              >
                Save Classified Highlight
              </button>
            </form>
          )}

          {/* Add Card Note Form */}
          <form onSubmit={handleAddNote} className="rounded-2xl border border-[var(--border)] bg-[var(--surface-2)] p-3.5 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="font-bold text-[11px] uppercase tracking-wider text-[var(--ink-muted)]">Add Classified Note</span>
              <div className="flex items-center gap-1">
                {COLOR_KEYS.map((c) => (
                  <button
                    key={c}
                    type="button"
                    title={HL_COLORS[c].label}
                    onClick={() => setNoteColor(c)}
                    className={`cursor-pointer h-4 w-4 rounded-full ${HL_COLORS[c].swatchBg} ${
                      noteColor === c ? "ring-2 ring-offset-1 ring-[var(--ink)]" : "opacity-60"
                    }`}
                  />
                ))}
              </div>
            </div>
            <textarea
              rows={2}
              value={noteBody}
              onChange={(e) => setNoteBody(e.target.value)}
              placeholder="Write bedside viva notes, examiner catchphrases, or mnemonics..."
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] p-2.5 text-xs outline-none focus:ring-2 focus:ring-[var(--primary)]"
            />
            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Note Folder"
                value={noteFolderId}
                onChange={(e) => setNoteFolderId(e.target.value)}
                className="flex-1 min-w-[130px] rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs outline-none"
              >
                <option value="">No Folder</option>
                {folders.map((f) => (
                  <option key={f.folder_id} value={f.folder_id}>
                    {f.name}
                  </option>
                ))}
              </select>
              <input
                value={noteTag}
                onChange={(e) => setNoteTag(e.target.value)}
                placeholder="Tag"
                className="w-24 rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2 py-1.5 text-xs outline-none"
              />
              <button
                type="submit"
                disabled={busy || !noteBody.trim()}
                className="cursor-pointer inline-flex items-center gap-1 rounded-lg bg-[var(--primary)] px-3 py-1.5 font-semibold text-white disabled:opacity-50"
              >
                <Plus className="h-3.5 w-3.5" /> Save Note
              </button>
            </div>
          </form>

          {/* Saved Highlights on Card */}
          <section className="space-y-2.5">
            <h3 className="text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
              Saved Highlights on This Card ({highlights.length})
            </h3>
            {highlights.length === 0 ? (
              <p className="text-[11px] text-[var(--ink-muted)] italic">
                Select any text inside the card to highlight and classify it here.
              </p>
            ) : (
              highlights.map((h) => {
                const isFocused = focusedHighlightId === h.highlight_id;
                return (
                  <div
                    key={h.highlight_id}
                    className={`rounded-xl border p-3 space-y-2 transition ${
                      isFocused ? "border-[var(--primary)] bg-[var(--primary-soft)]" : "border-[var(--border)] bg-[var(--bg)]"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className={`rounded border px-1.5 py-0.5 text-[10px] font-bold ${HL_COLORS[h.color].badgeClass}`}>
                          {HL_COLORS[h.color].label}
                        </span>
                        {h.folder_name && (
                          <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-[10px] font-semibold">
                            {h.folder_name}
                          </span>
                        )}
                        {h.custom_tag && (
                          <span className="font-mono-num text-[10px] text-[var(--primary)]">#{h.custom_tag}</span>
                        )}
                      </div>
                      <div className="flex items-center gap-1.5">
                        {COLOR_KEYS.map((c) => (
                          <button
                            key={c}
                            type="button"
                            onClick={() => updateHighlight(h.highlight_id, { color: c })}
                            className={`cursor-pointer h-5 w-5 sm:h-4 sm:w-4 rounded-full ${HL_COLORS[c].swatchBg} ${
                              h.color === c ? "ring-1 ring-offset-1 ring-[var(--ink)]" : "opacity-55 hover:opacity-100"
                            }`}
                          />
                        ))}
                        <button
                          type="button"
                          onClick={() => removeHighlight(h.highlight_id)}
                          aria-label="Delete highlight"
                          className="cursor-pointer ml-0.5 p-1.5 text-[var(--ink-muted)] hover:text-[var(--danger)]"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    <p className="font-medium text-[var(--ink)] break-words">&ldquo;{h.quote_text}&rdquo;</p>
                    {h.note && <p className="text-[11px] text-[var(--ink-muted)] break-words">Note: {h.note}</p>}

                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-[var(--border)]">
                      <select
                        aria-label="Move highlight to folder"
                        value={h.folder_id ? String(h.folder_id) : ""}
                        onChange={(e) =>
                          updateHighlight(
                            h.highlight_id,
                            e.target.value ? { folder_id: Number(e.target.value) } : { clear_folder: true }
                          )
                        }
                        className="rounded border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-[11px] outline-none"
                      >
                        <option value="">Unfiled</option>
                        {folders.map((f) => (
                          <option key={f.folder_id} value={f.folder_id}>
                            {f.name}
                          </option>
                        ))}
                      </select>

                      <button
                        type="button"
                        disabled={!!h.promoted_to_fsrs}
                        onClick={() => promoteHighlight(h)}
                        className={`cursor-pointer inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-[11px] font-semibold ${
                          h.promoted_to_fsrs
                            ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                            : "bg-[var(--surface-2)] text-[var(--primary)] hover:bg-[var(--primary-soft)]"
                        }`}
                      >
                        {h.promoted_to_fsrs ? <Check className="h-3 w-3" /> : <Layers className="h-3 w-3" />}
                        <span>{h.promoted_to_fsrs ? "In FSRS Deck" : "Add to FSRS"}</span>
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </section>

          {/* Saved Notes on Card */}
          <section className="space-y-2.5">
            <h3 className="text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
              Card Notes ({notes.length})
            </h3>
            {notes.map((n) => (
              <div key={n.note_id} className="rounded-xl border border-[var(--border)] bg-[var(--bg)] p-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className={`rounded border px-1.5 py-0.5 text-[10px] font-bold ${HL_COLORS[n.color].badgeClass}`}>
                      {HL_COLORS[n.color].label}
                    </span>
                    {n.folder_name && (
                      <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-[10px] font-semibold">
                        {n.folder_name}
                      </span>
                    )}
                    {n.custom_tag && <span className="font-mono-num text-[10px] text-[var(--primary)]">#{n.custom_tag}</span>}
                  </div>
                  <button
                    type="button"
                    onClick={() => removeNote(n.note_id)}
                    aria-label="Delete note"
                    className="cursor-pointer p-1.5 text-[var(--ink-muted)] hover:text-[var(--danger)]"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
                <p className="text-xs leading-relaxed text-[var(--ink)] whitespace-pre-wrap break-words">{n.body}</p>
                <div className="flex items-center gap-2 pt-1">
                  <select
                    aria-label="Move note to folder"
                    value={n.folder_id ? String(n.folder_id) : ""}
                    onChange={(e) =>
                      updateNote(n.note_id, e.target.value ? { folder_id: Number(e.target.value) } : { clear_folder: true })
                    }
                    className="rounded border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[11px] outline-none"
                  >
                    <option value="">Unfiled</option>
                    {folders.map((f) => (
                      <option key={f.folder_id} value={f.folder_id}>
                        {f.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            ))}
          </section>
        </div>
      </div>
    </div>
  );
}
