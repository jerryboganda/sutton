"use client";

import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen,
  Bookmark,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  GitBranch,
  Image as ImageIcon,
  Layers,
  ListChecks,
  MessageSquare,
  Plus,
  ShieldAlert,
  Sparkles,
  StickyNote,
  Table2,
  X,
  Zap,
} from "lucide-react";
import { apiFetch, errorMessage, tierBadgeClass } from "@/lib/api";
import { STUDY_SET_NAME_MAX, tableCellImageAlt } from "@/lib/format";
import {
  computeSelectionAnchor,
  findTermRanges,
  HL_COLORS,
  summarizeCardTerms,
  type CardTermsState,
  type SelectionAnchor,
} from "@/lib/highlights";
import type { TermOrigin } from "@/lib/queue";
import type {
  CardDetailResponse,
  HighlightColor,
  StudySetSummary,
  TableCell,
  UserCardNote,
  UserFolder,
  UserHighlight,
} from "@/lib/types";
import { ErrorNotice } from "./ErrorNotice";
import { HighlightableText, TermMarkedPath, TermMarkedText } from "./HighlightableText";
import { ImageLightbox } from "./ImageLightbox";
import { NotesAndHighlightsDrawer } from "./NotesAndHighlightsDrawer";
import { NO_SOURCE_TERMS, TermSummaryLine, type SourceTermState } from "./TermSummaryLine";

const COLOR_KEYS = Object.keys(HL_COLORS) as HighlightColor[];

interface LightboxImage {
  label: string;
  caption: string;
  mediaRel: string;
}

export function StrictCardView({
  detail,
  detailVersion = 0,
  actionError = "",
  onLocalEdit,
  onOpenSources,
  onNavigateCard,
  onToggleProgress,
  notesOpen,
  onNotesOpenChange,
  terms = null,
  onRetryTerms,
  focusMatchNonce = 0,
  sourceTerms = NO_SOURCE_TERMS,
  onRetrySourceTerms,
  matchOrigin = "unknown",
  showTermsNonce = 0,
  onHighlightsChanged,
}: {
  detail: CardDetailResponse;
  /** Changes when a freshly fetched copy of the card arrives (also for the card already shown). */
  detailVersion?: number;
  /** Why Mark Done, Bookmark or the note was not saved; shown in the sticky header, next to those buttons. */
  actionError?: string;
  /** Called whenever this view changes the card's highlights, notes, folders or set membership. */
  onLocalEdit?: () => void;
  onOpenSources: () => void;
  onNavigateCard: (cardId: string) => void;
  /** Resolves to false when the change could not be saved (the caller reports the reason). */
  onToggleProgress: (patch: { mastered?: boolean; bookmarked?: boolean; personal_note?: string }) => Promise<boolean>;
  notesOpen?: boolean;
  onNotesOpenChange?: (open: boolean) => void;
  /**
   * The search this item was opened with and the server's marks for it (null: opened without a search, as from
   * the chapter list). Every range of every text this card shows is marked; the texts are passed on unchanged.
   */
  terms?: CardTermsState | null;
  /** Ask again for the marks of this item. */
  onRetryTerms?: () => void;
  /** Bump to scroll a verbatim packet to its first search-term match. */
  focusMatchNonce?: number;
  /** The search in the verbatim source of a synthesized card (read by the caller). */
  sourceTerms?: SourceTermState;
  onRetrySourceTerms?: () => void;
  /** Why the item is shown with a search; decides what is said when it prints none of it. */
  matchOrigin?: TermOrigin;
  /** Bump to scroll to (and briefly outline) the first mark on the card itself. */
  showTermsNonce?: number;
  onHighlightsChanged?: (cardId: string, highlights: UserHighlight[]) => void;
}) {
  const { card, chapter } = detail;
  const [flippedMap, setFlippedMap] = useState<Record<number, boolean>>({});
  const [lightbox, setLightbox] = useState<LightboxImage | null>(null);
  const [noteDraft, setNoteDraft] = useState(detail.progress.personal_note || "");
  const [savingNote, setSavingNote] = useState(false);
  const [noteStatus, setNoteStatus] = useState<"" | "saved" | "failed">("");

  const [internalNotesOpen, setInternalNotesOpen] = useState(false);
  const isNotesOpen = notesOpen ?? internalNotesOpen;
  const setNotesOpen = onNotesOpenChange ?? setInternalNotesOpen;

  const [folders, setFolders] = useState<UserFolder[]>(detail.folders || []);
  const [highlights, setHighlights] = useState<UserHighlight[]>(detail.highlights || []);
  const [notes, setNotes] = useState<UserCardNote[]>(detail.notes || []);
  const [pendingSelection, setPendingSelection] = useState<SelectionAnchor | null>(null);
  const [focusedHighlightId, setFocusedHighlightId] = useState<number | null>(null);
  const [quickFolderId, setQuickFolderId] = useState<string>("");
  const [savingQuickHl, setSavingQuickHl] = useState(false);
  const [quickHlError, setQuickHlError] = useState("");
  const [studySetOpen, setStudySetOpen] = useState(false);
  const [studySets, setStudySets] = useState<StudySetSummary[]>([]);
  const [studySetsLoading, setStudySetsLoading] = useState(false);
  const [studySetError, setStudySetError] = useState("");
  const [studySetBusy, setStudySetBusy] = useState(false);
  const [memberSetIds, setMemberSetIds] = useState<number[]>(detail.study_set_ids || []);
  const [newSetName, setNewSetName] = useState("");
  const studySetPopRef = useRef<HTMLDivElement>(null);
  const studySetWrapRef = useRef<HTMLDivElement>(null);
  // Like any popover: a click anywhere else, or Escape, puts it away.
  useEffect(() => {
    if (!studySetOpen) return;
    const onPointerDown = (e: PointerEvent) => {
      if (studySetWrapRef.current && e.target instanceof Node && !studySetWrapRef.current.contains(e.target)) {
        setStudySetOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setStudySetOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [studySetOpen]);
  // The popover hangs from its button's right edge. When the toolbar wraps under the title on a narrow screen the
  // button sits near the left edge and the popover would run off the screen: slide it back inside.
  const [studySetShift, setStudySetShift] = useState(0);
  useLayoutEffect(() => {
    if (!studySetOpen) {
      setStudySetShift(0);
      return;
    }
    const el = studySetPopRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const margin = 8;
    const left = rect.left - studySetShift; // where it would sit without the shift
    let shift = 0;
    if (left < margin) shift = margin - left;
    else if (left + rect.width > window.innerWidth - margin) shift = window.innerWidth - margin - (left + rect.width);
    if (Math.abs(shift - studySetShift) > 0.5) setStudySetShift(shift);
  }, [studySetOpen, studySetShift]);

  const rootRef = useRef<HTMLDivElement>(null);
  const rawProseRef = useRef<HTMLDivElement>(null);
  const activeRawHit = useRef(-1);
  const flashTimer = useRef<number | null>(null);
  const [rawHitLabel, setRawHitLabel] = useState(0);
  const cardIdRef = useRef(detail.card_id);
  cardIdRef.current = detail.card_id;

  // The search's own matches in the texts of this item, built once by the reader. Null without a search, and
  // while the marks are loading or could not be loaded.
  const termMatcher = terms ? terms.matcher : null;
  // Where this item prints the search. The parts are listed one by one because `detail` itself is a new
  // object on every render of a queue, while its parts are not.
  const termSummary = useMemo(
    () =>
      summarizeCardTerms(
        {
          card: detail.card,
          tables: detail.tables,
          boxes: detail.boxes,
          figures: detail.figures,
          flowcharts: detail.flowcharts,
          raw_chunks: detail.raw_chunks,
          is_raw_fallback: detail.is_raw_fallback,
        },
        termMatcher,
        flippedMap
      ),
    [detail.card, detail.tables, detail.boxes, detail.figures, detail.flowcharts, detail.raw_chunks, detail.is_raw_fallback, termMatcher, flippedMap]
  );
  const rawHitCount = termSummary.blocks.find((b) => b.key === "prose")?.count ?? 0;

  useEffect(() => {
    setFlippedMap({});
    setLightbox(null);
    setNoteDraft(detail.progress.personal_note || "");
    setSavingNote(false);
    setNoteStatus("");
    setFolders(detail.folders || []);
    setHighlights(detail.highlights || []);
    setNotes(detail.notes || []);
    setPendingSelection(null);
    setFocusedHighlightId(null);
    setQuickHlError("");
    setMemberSetIds(detail.study_set_ids || []);
    setStudySetOpen(false);
    setStudySetError("");
    activeRawHit.current = -1;
    setRawHitLabel(0);
  }, [detail.card_id]);

  // A fresh copy of the card already on screen (the reader was shown again): take over what may have been changed
  // in another view. The note draft, an open popover and the reading position stay as they are.
  const syncedVersion = useRef(detailVersion);
  useEffect(() => {
    if (detailVersion === syncedVersion.current) return;
    syncedVersion.current = detailVersion;
    setFolders(detail.folders || []);
    setHighlights(detail.highlights || []);
    setNotes(detail.notes || []);
    setMemberSetIds(detail.study_set_ids || []);
  }, [detailVersion]);

  // The reader shows the same highlights in the Source Drawer, so it needs the live list.
  useEffect(() => {
    onHighlightsChanged?.(cardIdRef.current, highlights);
  }, [highlights]);

  // Other marks on screen (they arrived, or the card is shown with another search): stepping starts over.
  useEffect(() => {
    activeRawHit.current = -1;
    setRawHitLabel(0);
  }, [termMatcher]);

  function stepRawHit(delta: number) {
    // By occurrence: a match cut in two by a highlight has one first piece.
    const marks = rawProseRef.current?.querySelectorAll<HTMLElement>("mark[data-term-first]");
    if (!marks || marks.length === 0) return;
    const next = activeRawHit.current < 0 ? 0 : (activeRawHit.current + delta + marks.length) % marks.length;
    marks.forEach((m) => m.removeAttribute("data-active"));
    marks[next].setAttribute("data-active", "true");
    marks[next].scrollIntoView({ block: "center" });
    activeRawHit.current = next;
    setRawHitLabel(next + 1);
  }

  /** Scroll to the first mark of a block of this card and outline it for a moment. */
  function jumpToBlock(key: string) {
    if (key === "prose") {
      activeRawHit.current = -1;
      stepRawHit(1);
      return;
    }
    const root = rootRef.current;
    const mark = root?.querySelector<HTMLElement>(`[data-term-block="${key}"] mark[data-term-first]`);
    if (!root || !mark) return;
    root.querySelectorAll("mark[data-flash]").forEach((m) => m.removeAttribute("data-flash"));
    mark.setAttribute("data-flash", "true");
    mark.scrollIntoView({ block: "center" });
    if (flashTimer.current !== null) window.clearTimeout(flashTimer.current);
    flashTimer.current = window.setTimeout(() => mark.removeAttribute("data-flash"), 2400);
  }

  useEffect(
    () => () => {
      if (flashTimer.current !== null) window.clearTimeout(flashTimer.current);
    },
    []
  );

  // "Show it in the item" from the Source Drawer: the first mark on the card itself (the title only when the
  // terms are printed nowhere else; the prose of a verbatim packet is what the drawer already shows).
  const handledShowNonce = useRef(showTermsNonce);
  useEffect(() => {
    if (showTermsNonce === handledShowNonce.current) return;
    handledShowNonce.current = showTermsNonce;
    const onCard = termSummary.blocks.filter((b) => b.key !== "prose");
    const target = onCard.find((b) => b.key !== "title") || onCard[0];
    if (target) jumpToBlock(target.key);
  }, [showTermsNonce]);

  // Only a new request scrolls: stepping to later verbatim packets must not jump into their prose.
  const handledFocusNonce = useRef(focusMatchNonce);
  useEffect(() => {
    if (focusMatchNonce === handledFocusNonce.current) return;
    handledFocusNonce.current = focusMatchNonce;
    if (!detail.is_raw_fallback) return;
    activeRawHit.current = -1;
    stepRawHit(1);
  }, [focusMatchNonce, detail.card_id, detail.is_raw_fallback]);

  async function toggleStudySetPopover() {
    const next = !studySetOpen;
    setStudySetOpen(next);
    if (!next) return;
    const forCard = detail.card_id;
    setStudySetError("");
    setStudySetsLoading(true);
    try {
      const res = await apiFetch<{ study_sets: StudySetSummary[] }>("/api/study-sets");
      if (cardIdRef.current === forCard) setStudySets(res.study_sets);
    } catch (err) {
      if (cardIdRef.current === forCard) setStudySetError(errorMessage(err, "Could not load your study sets."));
    } finally {
      setStudySetsLoading(false);
    }
  }

  async function toggleMembership(setId: number) {
    if (studySetBusy) return;
    const forCard = detail.card_id;
    setStudySetBusy(true);
    setStudySetError("");
    try {
      if (memberSetIds.includes(setId)) {
        await apiFetch(`/api/study-sets/${setId}/items/${encodeURIComponent(forCard)}`, { method: "DELETE" });
        if (cardIdRef.current === forCard) {
          onLocalEdit?.();
          setMemberSetIds((prev) => prev.filter((x) => x !== setId));
        }
      } else {
        await apiFetch(`/api/study-sets/${setId}/items`, {
          method: "POST",
          body: JSON.stringify({ item_ids: [forCard] }),
        });
        if (cardIdRef.current === forCard) {
          onLocalEdit?.();
          setMemberSetIds((prev) => (prev.includes(setId) ? prev : [...prev, setId]));
        }
      }
    } catch (err) {
      if (cardIdRef.current === forCard) setStudySetError(errorMessage(err, "Could not update the study set."));
    } finally {
      setStudySetBusy(false);
    }
  }

  async function createAndAddStudySet(e: React.FormEvent) {
    e.preventDefault();
    if (!newSetName.trim() || studySetBusy) return;
    const forCard = detail.card_id;
    setStudySetBusy(true);
    setStudySetError("");
    try {
      // No replace_items: an existing set of the same name is appended to, never overwritten.
      const res = await apiFetch<{ study_set: StudySetSummary }>("/api/study-sets", {
        method: "POST",
        body: JSON.stringify({ name: newSetName.trim(), item_ids: [forCard] }),
      });
      setStudySets((prev) => [res.study_set, ...prev.filter((s) => s.study_set_id !== res.study_set.study_set_id)]);
      if (cardIdRef.current === forCard) {
        onLocalEdit?.();
        setMemberSetIds((prev) => (prev.includes(res.study_set.study_set_id) ? prev : [...prev, res.study_set.study_set_id]));
      }
      setNewSetName("");
    } catch (err) {
      setStudySetError(errorMessage(err, "Could not create the study set."));
    } finally {
      setStudySetBusy(false);
    }
  }

  async function saveNote() {
    if (savingNote) return;
    const forCard = detail.card_id;
    setSavingNote(true);
    setNoteStatus("");
    let ok = false;
    try {
      ok = await onToggleProgress({ personal_note: noteDraft });
    } catch {
      ok = false;
    } finally {
      // Always release the button, even after a failed save, so the note can be retried.
      if (cardIdRef.current === forCard) {
        setSavingNote(false);
        setNoteStatus(ok ? "saved" : "failed");
      }
    }
  }

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    function onSelectionChange() {
      if (isNotesOpen) return;
      const active = document.activeElement;
      if (active && (active.closest("[data-hl-floating='true']") || active instanceof HTMLSelectElement)) return;
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        const anchor = computeSelectionAnchor(window.getSelection());
        setPendingSelection(anchor);
        setQuickHlError("");
      }, 120);
    }
    document.addEventListener("selectionchange", onSelectionChange);
    return () => {
      if (timer) clearTimeout(timer);
      document.removeEventListener("selectionchange", onSelectionChange);
    };
  }, [isNotesOpen]);

  function handleSelectionCapture(target: EventTarget | null) {
    if (target instanceof HTMLElement && target.closest("[data-hl-floating='true']")) return;
    window.requestAnimationFrame(() => {
      const anchor = computeSelectionAnchor(window.getSelection());
      setPendingSelection(anchor);
      setQuickHlError("");
    });
  }

  const activeQuickFolderId = folders.some((f) => String(f.folder_id) === quickFolderId) ? quickFolderId : "";

  async function quickSaveHighlight(color: HighlightColor) {
    if (!pendingSelection || savingQuickHl) return;
    const forCard = detail.card_id;
    setSavingQuickHl(true);
    setQuickHlError("");
    try {
      const res = await apiFetch<{ highlight: UserHighlight }>(`/api/cards/${encodeURIComponent(forCard)}/highlights`, {
        method: "POST",
        body: JSON.stringify({
          section_key: pendingSelection.sectionKey,
          item_index: pendingSelection.itemIndex,
          start_offset: pendingSelection.startOffset,
          end_offset: pendingSelection.endOffset,
          quote_text: pendingSelection.quoteText,
          color,
          folder_id: activeQuickFolderId ? Number(activeQuickFolderId) : null,
          custom_tag: "",
          note: "",
        }),
      });
      // The card may have changed while this was saving: the highlight belongs to the card it was made on and
      // must not appear in another card's list. It is there again when that card is opened.
      if (cardIdRef.current !== forCard) return;
      onLocalEdit?.();
      // By id: a refreshed copy of the card that arrived meanwhile may already hold this highlight.
      setHighlights((prev) => (prev.some((h) => h.highlight_id === res.highlight.highlight_id) ? prev : [...prev, res.highlight]));
      setPendingSelection(null);
      window.getSelection()?.removeAllRanges();
    } catch (err) {
      if (cardIdRef.current === forCard) setQuickHlError(err instanceof Error ? err.message : "Could not save highlight.");
    } finally {
      setSavingQuickHl(false);
    }
  }

  function openHighlightInDrawer(hl: UserHighlight) {
    setPendingSelection(null);
    setFocusedHighlightId(hl.highlight_id);
    setNotesOpen(true);
  }

  const totalAnnotations = notes.length + highlights.length;

  const compressionPct =
    detail.word_count_source > 0
      ? Math.max(0, Math.round((1 - detail.word_count_study / detail.word_count_source) * 100))
      : null;

  return (
    <div
      ref={rootRef}
      className="space-y-4 pb-10"
      onMouseUp={(e) => handleSelectionCapture(e.target)}
      onTouchEnd={(e) => handleSelectionCapture(e.target)}
      onKeyUp={(e) => {
        if (e.key === "Escape") {
          setPendingSelection(null);
        } else if (e.shiftKey) {
          handleSelectionCapture(e.target);
        }
      }}
    >
      {/* Sticky Strict 1-Screen Header */}
      <div className="sticky top-[48px] lg:top-0 z-20 rounded-2xl border border-[var(--border)] bg-[var(--surface)]/95 backdrop-blur px-3 py-2.5 sm:px-4 sm:py-3 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2.5 sm:gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--ink-muted)]">
              <span className="font-mono-num font-semibold text-[var(--primary)]">
                Vol {chapter.volume} · {chapter.chapter_id}
              </span>
              <span>/</span>
              <span className="truncate max-w-[160px] sm:max-w-none">{chapter.title}</span>
              <span className={`font-bold px-1.5 py-0.5 rounded border ${tierBadgeClass(detail.tier)}`}>
                Tier {detail.tier}
              </span>
              {compressionPct !== null && (
                <span className="font-mono-num rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-[10px]">
                  {detail.word_count_study}w / {detail.word_count_source}w (-{compressionPct}%)
                </span>
              )}
              {detail.dedup_role !== "unique" && detail.overlap_target && (
                <button
                  type="button"
                  onClick={() => onNavigateCard(detail.overlap_target!.card_id)}
                  className="cursor-pointer rounded bg-[var(--amber-soft)] text-[var(--amber)] px-2 py-0.5 font-semibold hover:underline"
                >
                  {detail.dedup_role === "emergency_delta" ? "Emergency Delta" : "Overview"} vs {detail.overlap_target.chapter_id}
                </button>
              )}
            </div>
            <h1 data-term-block="title" className="text-lg sm:text-xl font-bold tracking-tight text-[var(--ink)] mt-0.5">
              <TermMarkedText text={card.topic_title} matcher={termMatcher} />
            </h1>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={onOpenSources}
              className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-semibold hover:border-[var(--primary)] transition"
            >
              <BookOpen className="h-3.5 w-3.5 text-[var(--primary)]" />
              <span>Source [S]</span>
            </button>
            <button
              type="button"
              onClick={() => onToggleProgress({ bookmarked: !detail.progress.bookmarked })}
              aria-label="Toggle bookmark"
              aria-pressed={!!detail.progress.bookmarked}
              title={detail.progress.bookmarked ? "Bookmarked (click to remove)" : "Bookmark card"}
              className={`cursor-pointer rounded-xl border p-1.5 transition ${
                detail.progress.bookmarked
                  ? "border-amber-500/40 bg-[var(--amber-soft)] text-[var(--amber)]"
                  : "border-[var(--border)] text-[var(--ink-muted)] hover:text-[var(--ink)]"
              }`}
            >
              <Bookmark className="h-4 w-4" />
            </button>
            <div className="relative" ref={studySetWrapRef}>
              <button
                type="button"
                onClick={toggleStudySetPopover}
                aria-label="Add to Study Set"
                title="Add to Study Set"
                className={`cursor-pointer inline-flex items-center gap-1 rounded-xl border px-2 py-1.5 text-xs font-semibold transition ${
                  memberSetIds.length > 0
                    ? "border-[var(--primary)]/40 bg-[var(--primary-soft)] text-[var(--primary)]"
                    : "border-[var(--border)] text-[var(--ink-muted)] hover:text-[var(--ink)]"
                }`}
              >
                <ListChecks className="h-4 w-4" />
                {memberSetIds.length > 0 && <span className="font-mono-num text-[10px] font-bold">{memberSetIds.length}</span>}
              </button>
              {studySetOpen && (
                <div
                  ref={studySetPopRef}
                  style={studySetShift ? { transform: `translateX(${studySetShift}px)` } : undefined}
                  className="absolute right-0 mt-1.5 w-64 max-w-[calc(100vw-2rem)] rounded-2xl border border-[var(--border)] bg-[var(--surface)] shadow-xl p-3 space-y-2.5 z-40"
                >
                  <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">Save to Study Set</div>
                  {studySetError && <ErrorNotice compact message={studySetError} />}
                  <div className="max-h-40 overflow-y-auto space-y-1 text-xs">
                    {studySetsLoading ? (
                      <p className="text-[11px] text-[var(--ink-muted)]" role="status">
                        Loading your study sets...
                      </p>
                    ) : studySets.length === 0 ? (
                      !studySetError && <p className="text-[11px] text-[var(--ink-muted)]">No sets yet — create one below.</p>
                    ) : (
                      studySets.map((s) => (
                        <label key={s.study_set_id} className="cursor-pointer flex items-center gap-2 rounded-lg px-2 py-1 hover:bg-[var(--surface-2)]">
                          <input
                            type="checkbox"
                            checked={memberSetIds.includes(s.study_set_id)}
                            disabled={studySetBusy}
                            onChange={() => toggleMembership(s.study_set_id)}
                            className="accent-[var(--primary)]"
                          />
                          <span className="truncate flex-1">{s.name}</span>
                        </label>
                      ))
                    )}
                  </div>
                  <form onSubmit={createAndAddStudySet} className="flex items-center gap-1.5 pt-2 border-t border-[var(--border)]">
                    <input
                      value={newSetName}
                      onChange={(e) => setNewSetName(e.target.value)}
                      maxLength={STUDY_SET_NAME_MAX}
                      aria-label="New study set name"
                      placeholder="New study set..."
                      className="flex-1 min-w-0 rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2 py-1 text-xs outline-none focus:ring-2 focus:ring-[var(--primary)]"
                    />
                    <button
                      type="submit"
                      disabled={studySetBusy || !newSetName.trim()}
                      className="cursor-pointer rounded-lg bg-[var(--primary)] px-2.5 py-1 text-[11px] font-semibold text-white disabled:opacity-50"
                    >
                      Add
                    </button>
                  </form>
                </div>
              )}
            </div>
            <button
              type="button"
              onClick={() => {
                setFocusedHighlightId(null);
                setNotesOpen(!isNotesOpen);
              }}
              aria-label="Notes & Highlights"
              title="Notes & Highlights [N]"
              className={`cursor-pointer inline-flex items-center gap-1 rounded-xl border px-2 py-1.5 text-xs font-semibold transition ${
                isNotesOpen || totalAnnotations > 0
                  ? "border-[var(--primary)]/40 bg-[var(--primary-soft)] text-[var(--primary)]"
                  : "border-[var(--border)] text-[var(--ink-muted)] hover:text-[var(--ink)] hover:border-[var(--primary)]"
              }`}
            >
              <StickyNote className="h-4 w-4" />
              {totalAnnotations > 0 && (
                <span className="font-mono-num text-[10px] font-bold leading-none">{totalAnnotations}</span>
              )}
            </button>
            <button
              type="button"
              onClick={() => onToggleProgress({ mastered: !detail.progress.mastered })}
              aria-pressed={!!detail.progress.mastered}
              className={`cursor-pointer inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-xs font-semibold transition ${
                detail.progress.mastered
                  ? "border-emerald-500/40 bg-[var(--accent-soft)] text-[var(--accent)]"
                  : "border-[var(--border)] text-[var(--ink-muted)] hover:text-[var(--ink)]"
              }`}
            >
              <CheckCircle2 className="h-3.5 w-3.5" />
              <span>{detail.progress.mastered ? "Mastered" : "Mark Done"}</span>
            </button>
            <div className="flex items-center border border-[var(--border)] rounded-xl overflow-hidden">
              <button
                type="button"
                disabled={!detail.prev_card_id}
                onClick={() => detail.prev_card_id && onNavigateCard(detail.prev_card_id)}
                aria-label="Previous topic"
                className="cursor-pointer p-1.5 hover:bg-[var(--surface-2)] disabled:opacity-35"
              >
                <ChevronLeft className="h-4 w-4" />
              </button>
              <button
                type="button"
                disabled={!detail.next_card_id}
                onClick={() => detail.next_card_id && onNavigateCard(detail.next_card_id)}
                aria-label="Next topic"
                className="cursor-pointer p-1.5 border-l border-[var(--border)] hover:bg-[var(--surface-2)] disabled:opacity-35"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        </div>
        {/* In the sticky header, so a failed Mark Done or Bookmark is seen wherever the card is scrolled to */}
        {actionError && <ErrorNotice compact className="mt-2" message={actionError} />}
      </div>

      {/* Opened with a search: where it is printed in this item, each entry a jump to its first mark */}
      {terms && (
        <TermSummaryLine
          terms={terms}
          blocks={termSummary.blocks}
          hiddenAnswerHits={termSummary.hiddenAnswerHits}
          source={sourceTerms}
          origin={matchOrigin}
          onJump={jumpToBlock}
          onOpenSources={onOpenSources}
          onRetry={() => onRetryTerms?.()}
          onRetrySources={() => onRetrySourceTerms?.()}
        />
      )}

      {detail.is_raw_fallback ? (
        <div className="rounded-2xl border border-cyan-500/35 bg-[var(--surface)] p-4 sm:p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] pb-3">
            <div>
              <span className="inline-block rounded-full border border-cyan-500/30 bg-cyan-500/10 px-2.5 py-0.5 text-[11px] font-bold text-cyan-700 dark:text-cyan-300">
                Verbatim Sutton 8e Textbook Section
              </span>
              <p className="text-xs text-[var(--ink-muted)] mt-1">
                Full source text, tables, boxes &amp; figures are active and highlightable below while 1-screen synthesis finishes.
              </p>
            </div>
            {termMatcher && (
              <div className="flex items-center gap-2 text-[11px] text-[var(--ink-muted)]" role="status" aria-live="polite">
                <span>
                  {rawHitCount > 0 ? (
                    <>
                      <strong className="text-[var(--ink)]">{rawHitCount}</strong> search-term{" "}
                      {rawHitCount === 1 ? "match" : "matches"} outlined below
                      {rawHitLabel > 0 ? ` (at ${rawHitLabel})` : ""}
                    </>
                  ) : (
                    "No literal occurrence of the search terms in this prose."
                  )}
                </span>
                {rawHitCount > 0 && (
                  <button
                    type="button"
                    onClick={() => stepRawHit(1)}
                    className="cursor-pointer inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1 font-semibold text-[var(--ink)] hover:border-[var(--primary)]"
                  >
                    <ChevronDown className="h-3 w-3" /> Next match
                  </button>
                )}
              </div>
            )}
          </div>

          <div ref={rawProseRef} data-term-block="prose" className="space-y-4">
            {(detail.raw_chunks || []).length === 0 && (
              <p className="rounded-xl border border-dashed border-[var(--border)] p-4 text-xs text-[var(--ink-muted)]">
                No verbatim prose blocks are attached to this section. Any tables, boxes and figures are listed below.
              </p>
            )}
            {(detail.raw_chunks || []).map((chk) => (
              <article key={chk.chunk_id} className="rounded-xl border border-[var(--border)] bg-[var(--bg)] p-4 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] pb-2">
                  <span className="text-xs font-bold text-[var(--primary)]">
                    <TermMarkedPath path={chk.heading_path} matcher={termMatcher} />
                  </span>
                  <span className="font-mono-num text-[11px] text-[var(--ink-muted)]">
                    {chk.chunk_id} · {chk.word_count}w
                  </span>
                </div>
                <div className="space-y-2.5 text-sm leading-relaxed text-[var(--ink)]">
                  {chk.paragraphs.map((p, pIdx) => (
                    <p key={pIdx}>
                      <HighlightableText
                        text={p.text}
                        sectionKey={`raw_chunk_${chk.chunk_id}`}
                        itemIndex={pIdx}
                        highlights={highlights}
                        onClickHighlight={openHighlightInDrawer}
                        matcher={termMatcher}
                      />
                    </p>
                  ))}
                </div>
              </article>
            ))}
          </div>
        </div>
      ) : (
        <>
          {/* Core Pattern + Modality Strip */}
          <div className="rounded-2xl border border-[var(--border)] border-l-4 border-l-[var(--primary)] bg-[var(--surface)] p-4 shadow-sm">
            <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
              <div>
                <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--primary)] mb-1">Core Pattern</div>
                <p data-term-block="core_pattern" className="text-sm font-medium leading-relaxed text-[var(--ink)]">
                  <HighlightableText
                    text={card.core_pattern}
                    sectionKey="core_pattern"
                    highlights={highlights}
                    onClickHighlight={openHighlightInDrawer}
                    matcher={termMatcher}
                  />
                </p>
              </div>
              <div className="shrink-0 sm:max-w-[260px] rounded-xl border border-emerald-500/30 bg-[var(--accent-soft)] px-3 py-2">
                <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--accent)]">Modality of Choice</div>
                <div data-term-block="modality_of_choice" className="text-xs font-semibold text-[var(--ink)] mt-0.5">
                  <HighlightableText
                    text={card.modality_of_choice}
                    sectionKey="modality_of_choice"
                    highlights={highlights}
                    onClickHighlight={openHighlightInDrawer}
                    matcher={termMatcher}
                  />
                </div>
              </div>
            </div>
          </div>

          {/* 2x2 High-Density Clinical Quadrants */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
            <div data-term-block="key_imaging_findings" className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
              <h2 className="text-xs font-bold uppercase tracking-wider text-[var(--primary)] mb-2.5 flex items-center gap-1.5">
                <Sparkles className="h-3.5 w-3.5" /> Key Imaging Findings
              </h2>
              <ul className="space-y-1.5 text-[13px] leading-snug">
                {card.key_imaging_findings.map((item, i) => (
                  <li key={i} className="flex items-start gap-2">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--primary)] mt-1.5 shrink-0" />
                    <HighlightableText
                      text={item}
                      sectionKey="key_imaging_findings"
                      itemIndex={i}
                      highlights={highlights}
                      onClickHighlight={openHighlightInDrawer}
                      matcher={termMatcher}
                    />
                  </li>
                ))}
              </ul>
            </div>

            <div data-term-block="top_differentials" className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
              <h2 className="text-xs font-bold uppercase tracking-wider text-[var(--amber)] mb-2.5 flex items-center gap-1.5">
                <Layers className="h-3.5 w-3.5" /> Top Differentials
              </h2>
              <ul className="space-y-1.5 text-[13px] leading-snug">
                {card.top_differentials.map((item, i) => (
                  <li key={i} className="flex items-start gap-2">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--amber)] mt-1.5 shrink-0" />
                    <HighlightableText
                      text={item}
                      sectionKey="top_differentials"
                      itemIndex={i}
                      highlights={highlights}
                      onClickHighlight={openHighlightInDrawer}
                      matcher={termMatcher}
                    />
                  </li>
                ))}
              </ul>
            </div>

            <div data-term-block="cutoffs_and_staging" className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
              <h2 className="text-xs font-bold uppercase tracking-wider text-cyan-600 dark:text-cyan-400 mb-2.5 flex items-center gap-1.5">
                <Zap className="h-3.5 w-3.5" /> Cutoffs & Staging
              </h2>
              <ul className="space-y-1.5 text-[13px] leading-snug font-medium">
                {card.cutoffs_and_staging.map((item, i) => (
                  <li key={i} className="flex items-start gap-2">
                    <span className="h-1.5 w-1.5 rounded-full bg-cyan-500 mt-1.5 shrink-0" />
                    <HighlightableText
                      text={item}
                      sectionKey="cutoffs_and_staging"
                      itemIndex={i}
                      highlights={highlights}
                      onClickHighlight={openHighlightInDrawer}
                      matcher={termMatcher}
                    />
                  </li>
                ))}
              </ul>
            </div>

            <div data-term-block="pitfalls_and_contraindications" className="rounded-2xl border border-red-500/25 bg-[var(--surface)] p-4">
              <h2 className="text-xs font-bold uppercase tracking-wider text-[var(--danger)] mb-2.5 flex items-center gap-1.5">
                <ShieldAlert className="h-3.5 w-3.5" /> Pitfalls & Contraindications
              </h2>
              <ul className="space-y-1.5 text-[13px] leading-snug">
                {card.pitfalls_and_contraindications.map((item, i) => (
                  <li key={i} className="flex items-start gap-2">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--danger)] mt-1.5 shrink-0" />
                    <HighlightableText
                      text={item}
                      sectionKey="pitfalls_and_contraindications"
                      itemIndex={i}
                      highlights={highlights}
                      onClickHighlight={openHighlightInDrawer}
                      matcher={termMatcher}
                    />
                  </li>
                ))}
              </ul>
            </div>
          </div>

          {/* Next Best Step */}
          <div data-term-block="next_best_step" className="rounded-2xl border border-emerald-500/30 bg-[var(--accent-soft)] px-4 py-3">
            <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--accent)]">Next Best Step / Management</div>
            <p className="text-sm font-semibold text-[var(--ink)] mt-0.5">
              <HighlightableText
                text={card.next_best_step}
                sectionKey="next_best_step"
                highlights={highlights}
                onClickHighlight={openHighlightInDrawer}
                matcher={termMatcher}
              />
            </p>
          </div>

          {/* TOACS Viva Script */}
          <div data-term-block="toacs_viva_script" className="rounded-2xl border border-slate-800 bg-[var(--viva-bg)] text-[var(--viva-ink)] p-4">
            <div className="text-[11px] font-bold uppercase tracking-wider text-sky-400 mb-1.5 flex items-center gap-1.5">
              <MessageSquare className="h-3.5 w-3.5" /> TOACS Viva Drill
            </div>
            <p className="text-sm leading-relaxed">
              <HighlightableText
                text={card.toacs_viva_script}
                sectionKey="toacs_viva_script"
                highlights={highlights}
                onClickHighlight={openHighlightInDrawer}
                matcher={termMatcher}
              />
            </p>
          </div>
        </>
      )}

      {/* Cross-Volume Correlator Chips */}
      {(detail.related_cards.length > 0 || detail.emergency_supplements.length > 0) && (
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-2.5">
          <div className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)] flex items-center gap-1.5">
            <GitBranch className="h-3.5 w-3.5 text-[var(--primary)]" /> Cross-Volume Sutton Links
          </div>
          <div className="flex flex-wrap gap-2">
            {detail.emergency_supplements.map((s) => (
              <button
                key={s.card_id}
                type="button"
                onClick={() => onNavigateCard(s.card_id)}
                className="cursor-pointer rounded-xl border border-amber-500/35 bg-[var(--amber-soft)] px-3 py-1.5 text-xs font-semibold text-[var(--amber)] hover:opacity-90"
              >
                Emergency Note ({s.chapter_id}): {s.topic_title}
              </button>
            ))}
            {detail.related_cards.map((rel) => (
              <button
                key={rel.related_card_id}
                type="button"
                onClick={() => onNavigateCard(rel.related_card_id)}
                className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-1.5 text-left text-xs transition"
              >
                <span className="font-semibold text-[var(--ink)]">{rel.topic_title}</span>
                <span className="ml-1.5 font-mono-num text-[11px] text-[var(--primary)]">
                  Vol {rel.volume} · {rel.chapter_id}
                </span>
                <span className="block text-[10px] text-[var(--ink-muted)]">
                  Shared: {rel.shared_entities.slice(0, 3).join(", ")}
                  {rel.shared_entities.length > 3 ? ` +${rel.shared_entities.length - 3} more` : ""}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Verbatim Flowcharts */}
      {detail.flowcharts.map((fc, fi) => (
        <div
          key={fc.figure_id}
          data-term-block={`flowchart:${fi}`}
          className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-bold uppercase tracking-wider text-[var(--primary)]">
              Verified Flowchart: <TermMarkedText text={fc.label} matcher={termMatcher} /> — <TermMarkedText text={fc.entry_node} matcher={termMatcher} />
            </div>
            <span className="text-[11px] font-semibold text-[var(--accent)]">Codex Visual Verified</span>
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <img
                src={`/media/${fc.media_rel}`}
                alt={fc.caption}
                className="w-full rounded-xl border border-[var(--border)] bg-white object-contain max-h-96"
              />
              {fc.caption && (
                <p className="text-[11px] text-[var(--ink-muted)]">
                  <TermMarkedText text={fc.caption} matcher={termMatcher} />
                </p>
              )}
            </div>
            <div className="space-y-2 text-xs">
              {fc.rules.map((r, i) => (
                <div key={i} className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
                  <div className="font-semibold text-[var(--ink)]">
                    <TermMarkedText text={r.condition_path} matcher={termMatcher} />
                  </div>
                  <div className="text-[var(--accent)] font-semibold mt-0.5">
                    → <TermMarkedText text={r.action_or_diagnosis} matcher={termMatcher} />
                  </div>
                </div>
              ))}
              {/* The rest of what the flowchart says: the search also matches in these, so they are on screen */}
              {(fc.key_cutoffs || []).length > 0 && (
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {fc.key_cutoffs.map((cutoff, i) => (
                    <span
                      key={i}
                      className="font-mono-num rounded bg-[var(--amber-soft)] text-[var(--amber)] px-2 py-0.5 text-[11px] font-semibold"
                    >
                      <TermMarkedText text={cutoff} matcher={termMatcher} />
                    </span>
                  ))}
                </div>
              )}
              {(fc.summary_bullets || []).length > 0 && (
                <ul className="list-disc pl-5 space-y-1 text-[var(--ink)]">
                  {fc.summary_bullets.map((bullet, i) => (
                    <li key={i}>
                      <TermMarkedText text={bullet} matcher={termMatcher} />
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>
      ))}

      {/* Verbatim Sutton Tables (Horizontal Scroll Safe on Mobile) */}
      {detail.tables.map((t, ti) => {
        const caption = t.caption || t.table_id;
        const columnLabels = t.headers.length > 0 ? t.headers[t.headers.length - 1].map((c) => c.text) : [];
        // Text and, where the book prints one, the image of a cell. A cell that is only an image shows that image.
        const cellContent = (cell: TableCell, ri: number, ci: number, rowLabel: string, columnLabel: string) => {
          const rels = cell.media_rels || [];
          const unservable = rels.length === 0 && (cell.images || []).length > 0;
          return (
            <>
              <TermMarkedText text={cell.text} matcher={termMatcher} />
              {rels.length > 0 && (
                <span className={`flex flex-wrap gap-1.5 ${cell.text ? "mt-1.5" : ""}`}>
                  {rels.map((rel, ii) => {
                    const alt = tableCellImageAlt({
                      caption,
                      cellText: cell.text,
                      rowLabel,
                      columnLabel,
                      row: ri,
                      column: ci,
                      index: ii,
                      count: rels.length,
                    });
                    return (
                      <button
                        key={`${rel}-${ii}`}
                        type="button"
                        onClick={() => setLightbox({ label: caption, caption: alt, mediaRel: rel })}
                        aria-label={`Enlarge. ${alt}`}
                        className="cursor-pointer rounded-lg border border-[var(--border)] bg-white p-0.5 hover:border-[var(--primary)] transition"
                      >
                        <img src={`/media/${rel}`} alt={alt} loading="lazy" className="max-h-28 max-w-[180px] object-contain rounded" />
                      </button>
                    );
                  })}
                </span>
              )}
              {unservable && (
                <span className={`block italic text-[var(--ink-muted)] ${cell.text ? "mt-1" : ""}`}>
                  The book shows an image here; it is not available in this copy.
                </span>
              )}
            </>
          );
        };
        return (
          <div
            key={t.table_id}
            data-term-block={`table:${ti}`}
            className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-2.5"
          >
            <div className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)] flex items-center gap-1.5">
              <Table2 className="h-3.5 w-3.5 text-[var(--primary)]" />
              {/* A table without a caption shows its id, which is not a text of the item: only a caption is marked */}
              <span>{t.caption ? <TermMarkedText text={t.caption} matcher={termMatcher} /> : t.table_id}</span>
            </div>
            <div className="overflow-x-auto rounded-xl border border-[var(--border)]">
              <table className="w-full text-left text-xs border-collapse min-w-[460px]">
                {t.headers.length > 0 && (
                  <thead className="bg-[var(--surface-2)]">
                    {t.headers.map((hr, ri) => (
                      <tr key={ri} className="border-b border-[var(--border)]">
                        {hr.map((cell, ci) => (
                          <th key={ci} className="px-3 py-2 font-bold text-[var(--ink)]">
                            {cellContent(cell, ri, ci, "header", `column ${ci + 1}`)}
                          </th>
                        ))}
                      </tr>
                    ))}
                  </thead>
                )}
                <tbody className="divide-y divide-[var(--border)]">
                  {t.rows.map((row, ri) => (
                    <tr key={ri} className="hover:bg-[var(--surface-2)]/60">
                      {row.map((cell, ci) => (
                        <td key={ci} className="px-3 py-2 align-top text-[var(--ink)]">
                          {cellContent(cell, ri, ci, ci > 0 ? row[0]?.text || "" : "", columnLabels[ci] || "")}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        );
      })}

      {/* Attached Sutton Boxes */}
      {detail.boxes.map((bx, bi) => (
        <div key={bx.box_id} data-term-block={`box:${bi}`} className="rounded-2xl border border-[var(--border)] bg-[var(--surface-2)] p-4 space-y-2">
          <div className="text-xs font-bold text-[var(--primary)]">
            <TermMarkedText text={bx.label} matcher={termMatcher} />: <TermMarkedText text={bx.title} matcher={termMatcher} />
          </div>
          <ul className="list-disc pl-5 space-y-1 text-xs text-[var(--ink)]">
            {bx.items.map((it, idx) => (
              <li key={idx}>
                <TermMarkedText text={it} matcher={termMatcher} />
              </li>
            ))}
          </ul>
        </div>
      ))}

      {/* Attached Figures Gallery */}
      {detail.figures.length > 0 && (
        <div data-term-block="figures" className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-3">
          <div className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)] flex items-center gap-1.5">
            <ImageIcon className="h-3.5 w-3.5 text-[var(--primary)]" /> Sutton Figures ({detail.figures.length})
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {detail.figures.map((fig) => {
              // A caption that prints the search term is shown in full: a mark cut off by the two-line clamp
              // could not be seen.
              const captionHit = !!termMatcher && findTermRanges(fig.caption, termMatcher).length > 0;
              return (fig.images.length > 0 ? fig.images : [{ media_rel: fig.media_rel }]).map((im, idx) => (
                <button
                  key={`${fig.figure_id}-${idx}`}
                  type="button"
                  onClick={() => setLightbox({ label: fig.label, caption: fig.caption, mediaRel: im.media_rel })}
                  className="cursor-pointer group rounded-xl border border-[var(--border)] bg-[var(--bg)] p-2 text-left hover:border-[var(--primary)] transition"
                >
                  <img
                    src={`/media/${im.media_rel}`}
                    alt={fig.caption}
                    className="w-full h-44 object-contain rounded-lg bg-slate-950"
                  />
                  <div className="mt-2 px-1">
                    <div className="text-[11px] font-bold text-[var(--primary)]">
                      <TermMarkedText text={fig.label} matcher={termMatcher} />
                    </div>
                    <p className={`text-[11px] text-[var(--ink-muted)] mt-0.5 ${captionHit ? "" : "line-clamp-2"}`}>
                      <TermMarkedText text={fig.caption} matcher={termMatcher} />
                    </p>
                  </div>
                </button>
              ));
            })}
          </div>
        </div>
      )}

      {/* Quick Inline Flashcard Recall Strip */}
      {card.flashcards.length > 0 && (
        <div data-term-block="flashcards" className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-3">
          <div className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)]">
            Rapid Active-Recall Check ({card.flashcards.length} card flashcards)
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            {card.flashcards.map((fc, idx) => {
              const flipped = !!flippedMap[idx];
              return (
                <button
                  key={idx}
                  type="button"
                  onClick={() => setFlippedMap((prev) => ({ ...prev, [idx]: !prev[idx] }))}
                  className="cursor-pointer text-left rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] p-3 transition min-h-[104px] flex flex-col justify-between"
                >
                  <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--primary)]">
                    {flipped ? "Answer" : fc.card_type}
                  </div>
                  {/* Only the side on screen is marked: an answer that is still hidden gives nothing away. */}
                  <div className="text-xs font-semibold text-[var(--ink)] my-1.5">
                    <TermMarkedText text={flipped ? fc.back : fc.front} matcher={termMatcher} />
                  </div>
                  <div className="text-[10px] text-[var(--ink-muted)]">Click to {flipped ? "hide" : "reveal"}</div>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Personal Bedside Note */}
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-2">
        <div className="flex items-center justify-between gap-2">
          <label htmlFor="personal-note" className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)]">
            Personal FCPS Viva Note
          </label>
          <div className="flex items-center gap-2">
            {noteStatus === "saved" && (
              <span className="text-[11px] font-semibold text-[var(--accent)]" role="status">
                Note saved
              </span>
            )}
            <button
              type="button"
              disabled={savingNote}
              onClick={saveNote}
              className="cursor-pointer rounded-lg bg-[var(--primary)] px-3 py-1 text-xs font-semibold text-white hover:opacity-95 disabled:opacity-60"
            >
              {savingNote ? "Saving..." : "Save Note"}
            </button>
          </div>
        </div>
        <textarea
          id="personal-note"
          rows={2}
          value={noteDraft}
          onChange={(e) => {
            setNoteDraft(e.target.value);
            setNoteStatus("");
          }}
          placeholder="Add bedside exam pearls or examiner catchphrases..."
          className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] p-2.5 text-xs outline-none focus:ring-2 focus:ring-[var(--primary)]"
        />
        {noteStatus === "failed" && (
          <ErrorNotice compact message="The note was not saved. Your text is still here: check the connection and save again." onRetry={saveNote} />
        )}
      </div>

      {/* Floating Text-Selection Highlight Menu (bottom-docked on mobile, anchored near text on desktop) */}
      {!isNotesOpen && pendingSelection && (
        <div
          data-hl-floating="true"
          onMouseDown={(e) => {
            if (!(e.target instanceof HTMLSelectElement)) e.preventDefault();
          }}
          style={{
            top:
              pendingSelection.rect.top > 110
                ? Math.max(8, pendingSelection.rect.top - 96)
                : Math.min(typeof window !== "undefined" ? window.innerHeight - 104 : 500, pendingSelection.rect.bottom + 8),
            left:
              typeof window !== "undefined"
                ? Math.min(Math.max(12, pendingSelection.rect.left + pendingSelection.rect.width / 2 - 168), Math.max(12, window.innerWidth - 348))
                : 12,
          }}
          className="fixed z-40 w-[336px] max-sm:!top-auto max-sm:!bottom-[64px] max-sm:!left-3 max-sm:!right-3 max-sm:!w-auto rounded-2xl border border-[var(--border)] bg-[var(--surface)]/95 backdrop-blur p-2.5 shadow-xl space-y-2"
        >
          <div className="flex items-center justify-between gap-2 text-[11px]">
            <span className="truncate font-semibold text-[var(--ink-muted)] italic">
              &ldquo;{pendingSelection.quoteText}&rdquo;
            </span>
            <button
              type="button"
              aria-label="Dismiss selection toolbar"
              onClick={() => setPendingSelection(null)}
              className="cursor-pointer rounded p-1 text-[var(--ink-muted)] hover:text-[var(--ink)] shrink-0"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-1.5">
            <div className="flex items-center gap-1" role="group" aria-label="Quick highlight color">
              {COLOR_KEYS.map((c) => (
                <button
                  key={c}
                  type="button"
                  disabled={savingQuickHl}
                  onClick={() => quickSaveHighlight(c)}
                  aria-label={`Highlight ${HL_COLORS[c].label}`}
                  title={`${HL_COLORS[c].label} (${HL_COLORS[c].hint})`}
                  className="cursor-pointer h-8 w-8 sm:h-6 sm:w-6 rounded-full border border-white/60 dark:border-slate-800 shadow-sm hover:scale-110 transition flex items-center justify-center"
                >
                  <span className={`h-5 w-5 sm:h-4 sm:w-4 rounded-full ${HL_COLORS[c].swatchBg}`} />
                </button>
              ))}
            </div>
            <select
              aria-label="Quick classify folder"
              value={activeQuickFolderId}
              onChange={(e) => setQuickFolderId(e.target.value)}
              className="min-w-[90px] flex-1 sm:flex-none sm:max-w-[96px] rounded-lg border border-[var(--border)] bg-[var(--bg)] px-1.5 py-1.5 sm:py-1 text-[11px] sm:text-[10px] outline-none"
            >
              <option value="">No folder</option>
              {folders.map((f) => (
                <option key={f.folder_id} value={f.folder_id}>
                  {f.name}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => {
                setFocusedHighlightId(null);
                setNotesOpen(true);
              }}
              className="cursor-pointer inline-flex items-center gap-1 rounded-lg bg-[var(--primary)] px-2 py-1 text-[11px] font-semibold text-white hover:opacity-95 shrink-0"
            >
              <Plus className="h-3 w-3" /> Note
            </button>
          </div>
          {quickHlError && <div className="text-[10px] font-semibold text-[var(--danger)]">{quickHlError}</div>}
        </div>
      )}

      {/* Side Slide-Over Notes, Highlights & Folders Drawer */}
      <NotesAndHighlightsDrawer
        open={isNotesOpen}
        onClose={() => {
          setNotesOpen(false);
          setFocusedHighlightId(null);
        }}
        cardId={detail.card_id}
        topicTitle={card.topic_title}
        folders={folders}
        highlights={highlights}
        notes={notes}
        pendingSelection={pendingSelection}
        focusedHighlightId={focusedHighlightId}
        onClearPendingSelection={() => {
          setPendingSelection(null);
          if (typeof window !== "undefined") window.getSelection()?.removeAllRanges();
        }}
        onFoldersChange={(update) => {
          onLocalEdit?.();
          setFolders(update);
        }}
        onHighlightsChange={(update) => {
          onLocalEdit?.();
          setHighlights(update);
        }}
        onNotesChange={(update) => {
          onLocalEdit?.();
          setNotes(update);
        }}
      />

      {/* Image lightbox for figures and for images inside table cells */}
      {lightbox && (
        <ImageLightbox label={lightbox.label} caption={lightbox.caption} mediaRel={lightbox.mediaRel} onClose={() => setLightbox(null)} />
      )}
    </div>
  );
}
