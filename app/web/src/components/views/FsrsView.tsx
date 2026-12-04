"use client";

import React, { useEffect, useRef, useState } from "react";
import { Ban, BookOpen, Bookmark, BookmarkCheck, Eye, EyeOff, Layers, RotateCcw, Search, Sparkles, Undo2 } from "lucide-react";
import { apiFetch, errorMessage, formatIntervalDays, SEARCH_QUERY_MAX, tierBadgeClass } from "@/lib/api";
import { insertAhead } from "@/lib/format";
import { hasModifierKey, isTypingTarget, useLatestRef, visibleDialogCount } from "@/lib/hooks";
import {
  buildFsrsParams,
  fsrsScopeKey,
  hasAnyFsrsFilter,
  hasTopicFilter,
  reloadsFsrsOnRevisit,
  removeFromDeck,
  restoreToDeck,
  type FsrsFilters,
} from "@/lib/requests";
import type { CardDetailResponse, FlashcardItem, LaunchRequest } from "@/lib/types";
import { useRevisionLists } from "@/lib/useRevisionLists";
import { ErrorNotice } from "../ErrorNotice";

interface FsrsResponse {
  items: FlashcardItem[];
  count: number;
  total_available?: number;
  cram_mode?: boolean;
  pool_meta?: { total_items: number; synthesized_cards: number; raw_only_items: number };
}

const DUE_BATCH = 25;
const PREVIEW_FIGURES = 6;
const UNDO_MS = 10000;

/** A flashcard the user marked "Never": it is out of every deck until restored. */
interface HiddenFlashcard {
  flashcard_id: string;
  card_id: string;
  topic_title: string;
  front: string;
  back: string;
}

/** The last "Never", kept for a few seconds so a mis-click can be undone where the card sat. */
interface NeverUndo {
  card: FlashcardItem;
  index: number;
  /** The deck it was hidden from; if the deck has been replaced since, Undo reloads instead of re-inserting. */
  deckId: number;
}

export const FsrsView = React.memo(function FsrsView({
  active,
  onOpenCard,
  launch,
  onLaunchConsumed,
}: {
  /** False while another tab is shown: the deck and its position stay, but shortcuts are off. */
  active: boolean;
  onOpenCard: (cardId: string) => void;
  /** One-shot launch (topic, set, bookmarks or the plain due queue); applied once, then cleared by the shell. */
  launch: LaunchRequest | null;
  onLaunchConsumed: () => void;
}) {
  const [tier, setTier] = useState<number | null>(null);
  const [volume, setVolume] = useState<number | null>(null);
  const [chapterId, setChapterId] = useState<string>("");
  const [query, setQuery] = useState<string>("");
  const [exact, setExact] = useState<boolean>(false);
  const [studySetId, setStudySetId] = useState<string>("");
  const [folderId, setFolderId] = useState<string>("");
  const [bookmarkedOnly, setBookmarkedOnly] = useState<boolean>(false);
  const [savedOnly, setSavedOnly] = useState<boolean>(false);
  const [cramMode, setCramMode] = useState<boolean>(false);
  const [reloadNonce, setReloadNonce] = useState(0);

  const { chapters, studySets, folders, listsError, reloadLists } = useRevisionLists(active);

  const [queue, setQueue] = useState<FlashcardItem[]>([]);
  const [totalAvailable, setTotalAvailable] = useState<number>(0);
  const [poolMeta, setPoolMeta] = useState<FsrsResponse["pool_meta"]>();
  const [index, setIndex] = useState(0);
  const [flipped, setFlipped] = useState(false);
  const [loading, setLoading] = useState(true);
  const [queueError, setQueueError] = useState("");
  const [reviewedCount, setReviewedCount] = useState(0);
  const [requeuedCount, setRequeuedCount] = useState(0);
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [actionError, setActionError] = useState("");

  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewDetail, setPreviewDetail] = useState<CardDetailResponse | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState("");
  const [showAllFigures, setShowAllFigures] = useState(false);

  const [undoNever, setUndoNever] = useState<NeverUndo | null>(null);
  const [hiddenOpen, setHiddenOpen] = useState(false);
  const [hiddenItems, setHiddenItems] = useState<HiddenFlashcard[] | null>(null);
  const [hiddenLoading, setHiddenLoading] = useState(false);
  const [hiddenError, setHiddenError] = useState("");
  const [restoringId, setRestoringId] = useState("");

  const loadSeq = useRef(0);
  const previewSeq = useRef(0);
  const busyRef = useRef(false);
  const savingRef = useRef(false);

  const filters: FsrsFilters = { tier, volume, chapterId, query, exact, studySetId, folderId, bookmarkedOnly, savedOnly };
  // The deck's scope: its filters and its mode. A new key is a new deck.
  const filterSig = fsrsScopeKey(filters, cramMode);
  const current = queue[index];
  const deckRef = useLatestRef({ queue, index, cramMode });

  useEffect(() => {
    if (!launch) return;
    const p = launch.params;
    const next: FsrsFilters = {
      tier: p.tier ?? null,
      volume: p.volume ?? null,
      chapterId: p.chapterId || "",
      query: (p.q || "").slice(0, SEARCH_QUERY_MAX),
      exact: !!p.exact,
      studySetId: p.studySetId ? String(p.studySetId) : "",
      folderId: p.folderId ? String(p.folderId) : "",
      bookmarkedOnly: !!p.bookmarkedOnly,
      savedOnly: false,
    };
    const nextCram = !!p.cram;
    setQuery(next.query);
    setExact(next.exact);
    setStudySetId(next.studySetId);
    setFolderId(next.folderId);
    setBookmarkedOnly(next.bookmarkedOnly);
    setSavedOnly(next.savedOnly);
    setChapterId(next.chapterId);
    setVolume(next.volume);
    setTier(next.tier);
    setCramMode(nextCram);
    // A launch for the cram session that is already here (same scope, cards loaded) leaves it exactly as it was:
    // position, re-queued misses, summary. Every other launch starts its deck afresh.
    const sameCramSession = nextCram && queue.length > 0 && fsrsScopeKey(next, nextCram) === filterSig;
    if (!sameCramSession) {
      setReviewedCount(0);
      setReloadNonce((n) => n + 1);
    }
    onLaunchConsumed();
  }, [launch]);

  async function loadQueue(id: number = ++loadSeq.current) {
    setLoading(true);
    setQueueError("");
    setActionError("");
    try {
      const endpoint = cramMode ? "/api/fsrs/cram" : "/api/fsrs/due";
      const params = buildFsrsParams(filters, cramMode ? 0 : DUE_BATCH);
      const res = await apiFetch<FsrsResponse>(`${endpoint}?${params.toString()}`);
      // A slower response for older filters must not replace (or reset) the deck now on screen.
      if (id !== loadSeq.current) return;
      setQueue(res.items);
      setTotalAvailable(res.total_available ?? res.count);
      setPoolMeta(res.pool_meta);
      setIndex(0);
      setFlipped(false);
      setRequeuedCount(0);
    } catch (err) {
      if (id !== loadSeq.current) return;
      setQueue([]);
      setPoolMeta(undefined);
      setTotalAvailable(0);
      setQueueError(errorMessage(err, "The flashcards could not be loaded."));
    } finally {
      if (id === loadSeq.current) setLoading(false);
    }
  }

  useEffect(() => {
    // Invalidate at once so the previous deck cannot be shown or rated under the new filters while debouncing.
    const id = ++loadSeq.current;
    setLoading(true);
    const t = window.setTimeout(() => void loadQueue(id), 160);
    return () => window.clearTimeout(t);
  }, [filterSig, reloadNonce]);

  // Coming back to this tab. "Due & New" shows the server's current due list, so it is asked for again. A cram
  // session is the user's own work: half-done or finished, it stays exactly as it was, and only a cram deck
  // without cards (nothing in scope, or a failed load) is asked for again. A change of scope reloads through
  // the scope key above.
  const revisitRef = useLatestRef({ cramMode, deckSize: queue.length, loading });
  const wasActive = useRef(active);
  useEffect(() => {
    const was = wasActive.current;
    wasActive.current = active;
    if (!active || was) return;
    if (reloadsFsrsOnRevisit(revisitRef.current)) setReloadNonce((n) => n + 1);
  }, [active]);

  useEffect(() => {
    previewSeq.current += 1;
    setPreviewOpen(false);
    setPreviewDetail(null);
    setPreviewLoading(false);
    setPreviewError("");
    setShowAllFigures(false);
  }, [current?.flashcard_id, index]);

  async function loadPreview(cardId: string) {
    const seq = ++previewSeq.current;
    setPreviewLoading(true);
    setPreviewError("");
    try {
      const d = await apiFetch<CardDetailResponse>(`/api/cards/${encodeURIComponent(cardId)}`);
      // The flashcard may have changed while this was loading: never show another card's findings.
      if (seq !== previewSeq.current) return;
      setPreviewDetail(d);
    } catch (err) {
      if (seq !== previewSeq.current) return;
      setPreviewError(errorMessage(err, "The parent card could not be loaded."));
    } finally {
      if (seq === previewSeq.current) setPreviewLoading(false);
    }
  }

  function toggleParentPreview() {
    if (!current?.card_id) return;
    const next = !previewOpen;
    setPreviewOpen(next);
    if (next && (!previewDetail || previewDetail.card_id !== current.card_id)) void loadPreview(current.card_id);
  }

  async function handleAction(rating: 1 | 2 | 3 | 4, forceRecordFsrs = false) {
    const deck = deckRef.current;
    const card = deck.queue[deck.index];
    // One rating at a time: a double click or key repeat must not record a second review.
    if (!card?.flashcard_id || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setActionError("");
    const deckId = loadSeq.current;
    try {
      let nextQueue = deck.queue;
      if (!deck.cramMode || forceRecordFsrs) {
        await apiFetch("/api/fsrs/review", {
          method: "POST",
          body: JSON.stringify({ flashcard_id: card.flashcard_id, rating }),
        });
      } else if (rating === 1) {
        // Non-destructive Cram: the missed card comes back 3 cards later, also in a one-card deck.
        nextQueue = insertAhead(deck.queue, deck.index, card);
      }
      if (deckId !== loadSeq.current) return;
      if (nextQueue !== deck.queue) {
        setQueue(nextQueue);
        setRequeuedCount((c) => c + 1);
      }
      setReviewedCount((c) => c + 1);
      setFlipped(false);
      if (deck.index + 1 < nextQueue.length) {
        setIndex(deck.index + 1);
      } else if (!deck.cramMode) {
        await loadQueue();
      } else {
        setIndex(nextQueue.length);
      }
    } catch (err) {
      setActionError(`This rating was not recorded (${errorMessage(err, "request failed")}). The card is still open: rate it again.`);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  // "Never": the flashcard is hidden for good (server flag, schedule untouched) and leaves this deck at once.
  async function handleNever() {
    const deck = deckRef.current;
    const card = deck.queue[deck.index];
    if (!card?.flashcard_id || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setActionError("");
    const deckId = loadSeq.current;
    try {
      await apiFetch("/api/fsrs/flag", {
        method: "POST",
        body: JSON.stringify({ flashcard_id: card.flashcard_id, hidden: true }),
      });
      if (deckId !== loadSeq.current) return;
      const { deck: nextQueue, index: nextIndex } = removeFromDeck(deck.queue, deck.index);
      setQueue(nextQueue);
      setTotalAvailable((t) => Math.max(0, t - 1));
      setReviewedCount((c) => c + 1);
      setFlipped(false);
      setUndoNever({ card, index: deck.index, deckId });
      invalidateHidden();
      if (nextIndex < nextQueue.length) {
        setIndex(nextIndex);
      } else if (!deck.cramMode) {
        await loadQueue();
      } else {
        setIndex(nextQueue.length);
      }
    } catch (err) {
      setActionError(`"Never" was not saved (${errorMessage(err, "request failed")}). The card is still open: try again.`);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  // Undo of the last "Never": the flag is cleared and the card goes back where it sat.
  async function handleUndoNever() {
    const u = undoNever;
    if (!u?.card.flashcard_id || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setActionError("");
    try {
      await apiFetch("/api/fsrs/flag", {
        method: "POST",
        body: JSON.stringify({ flashcard_id: u.card.flashcard_id, hidden: false }),
      });
      setUndoNever(null);
      invalidateHidden();
      setReviewedCount((c) => Math.max(0, c - 1));
      if (u.deckId === loadSeq.current) {
        const d = deckRef.current;
        const back = restoreToDeck(d.queue, u.index, u.card);
        setQueue(back.deck);
        setIndex(back.index);
        setFlipped(false);
        setTotalAvailable((t) => t + 1);
      } else {
        // The deck was replaced since (filters changed, or it was refilled): ask the server again.
        setReloadNonce((n) => n + 1);
      }
    } catch (err) {
      setActionError(`Undo did not work (${errorMessage(err, "request failed")}). Use "Hidden cards" to restore it.`);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  // "Save for later review": a flag on this flashcard. It does not rate the card or move the deck.
  async function handleToggleSaved() {
    const deck = deckRef.current;
    const card = deck.queue[deck.index];
    if (!card?.flashcard_id || savingRef.current) return;
    savingRef.current = true;
    setSaving(true);
    setActionError("");
    const flashcardId = card.flashcard_id;
    const next = !card.saved;
    try {
      await apiFetch("/api/fsrs/flag", {
        method: "POST",
        body: JSON.stringify({ flashcard_id: flashcardId, saved: next }),
      });
      setQueue((q) => q.map((c) => (c.flashcard_id === flashcardId ? { ...c, saved: next } : c)));
    } catch (err) {
      setActionError(`This card was not ${next ? "saved" : "un-saved"} (${errorMessage(err, "request failed")}).`);
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  async function loadHidden() {
    setHiddenLoading(true);
    setHiddenError("");
    try {
      const res = await apiFetch<{ items: HiddenFlashcard[] }>("/api/fsrs/hidden");
      setHiddenItems(res.items);
    } catch (err) {
      setHiddenError(errorMessage(err, "The hidden cards could not be loaded."));
    } finally {
      setHiddenLoading(false);
    }
  }

  // The hidden list is out of date after a "Never" or an Undo: reload it now if it is open, else when it is opened.
  function invalidateHidden() {
    setHiddenItems(null);
    if (hiddenOpen) void loadHidden();
  }

  function toggleHiddenPanel() {
    const next = !hiddenOpen;
    setHiddenOpen(next);
    if (next && hiddenItems === null) void loadHidden();
  }

  async function restoreHidden(flashcardId: string) {
    setRestoringId(flashcardId);
    setHiddenError("");
    try {
      await apiFetch("/api/fsrs/flag", {
        method: "POST",
        body: JSON.stringify({ flashcard_id: flashcardId, hidden: false }),
      });
      setHiddenItems((items) => (items ? items.filter((i) => i.flashcard_id !== flashcardId) : items));
      setUndoNever((u) => (u?.card.flashcard_id === flashcardId ? null : u));
      // "Due & New" is the server's list, so the restored card is asked for again; a cram session stays as it is.
      if (!deckRef.current.cramMode) setReloadNonce((n) => n + 1);
    } catch (err) {
      setHiddenError(`The card was not restored (${errorMessage(err, "request failed")}).`);
    } finally {
      setRestoringId("");
    }
  }

  // Undo is offered for a few seconds after "Never", and not for a deck that is no longer on screen.
  useEffect(() => {
    if (!undoNever) return;
    const t = window.setTimeout(() => setUndoNever(null), UNDO_MS);
    return () => window.clearTimeout(t);
  }, [undoNever]);

  const keyState = useLatestRef({ hasCurrent: !!current, flipped, handleAction, handleNever, handleToggleSaved });

  useEffect(() => {
    if (!active) return;
    function onKey(e: KeyboardEvent) {
      if (hasModifierKey(e) || isTypingTarget(e.target) || visibleDialogCount() > 0) return;
      const s = keyState.current;
      if (!s.hasCurrent) return;
      if (e.code === "Space") {
        // Space on a focused button or link activates that control instead of flipping the card.
        if (e.target instanceof HTMLButtonElement || e.target instanceof HTMLAnchorElement) return;
        e.preventDefault();
        if (!e.repeat) setFlipped((v) => !v);
      } else if (s.flipped && ["1", "2", "3", "4"].includes(e.key)) {
        e.preventDefault();
        if (e.repeat) return;
        void s.handleAction(Number(e.key) as 1 | 2 | 3 | 4);
      } else if (s.flipped && e.key === "5") {
        e.preventDefault();
        if (e.repeat) return;
        void s.handleNever();
      } else if (e.key === "s" || e.key === "S") {
        e.preventDefault();
        if (e.repeat) return;
        void s.handleToggleSaved();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active]);

  function resetToDueQueue() {
    setTier(null);
    setVolume(null);
    setChapterId("");
    setQuery("");
    setExact(false);
    setStudySetId("");
    setFolderId("");
    setBookmarkedOnly(false);
    setSavedOnly(false);
    setCramMode(false);
  }

  function changeVolume(next: number | null) {
    setVolume(next);
    if (next && chapterId) {
      const ch = chapters.find((c) => c.chapter_id === chapterId);
      if (ch && ch.volume !== next) setChapterId("");
    }
  }

  const topicScope = hasTopicFilter(filters);
  const anyFilter = hasAnyFsrsFilter(filters) || cramMode;
  const visibleChapters = chapters.filter((c) => !volume || c.volume === volume);
  const previewCurrent = previewDetail && current?.card_id && previewDetail.card_id === current.card_id ? previewDetail : null;
  const previewFigures = previewCurrent ? previewCurrent.figures : [];
  const shownFigures = showAllFigures ? previewFigures : previewFigures.slice(0, PREVIEW_FIGURES);

  return (
    <div className="max-w-3xl mx-auto space-y-4 pb-10">
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-lg font-bold flex items-center gap-2">
              <Layers className="h-5 w-5 text-[var(--primary)]" /> FSRS Active Recall &amp; Topic Cram
            </h1>
            <p className="text-xs text-[var(--ink-muted)]">
              {cramMode
                ? "Non-destructive Cram Mode: drill every matching flashcard without altering real FSRS intervals. Space to flip · 1–4 to practice · 5 never show again · S save for later."
                : "Scheduled FSRS mode (auto-compressed to your FCPS exam date). Space to flip · 1–4 to rate · 5 never show again · S save for later."}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-0.5 text-xs font-semibold">
              <button
                type="button"
                aria-pressed={!cramMode}
                onClick={() => setCramMode(false)}
                className={`cursor-pointer rounded-lg px-2.5 py-1 transition ${
                  !cramMode ? "bg-[var(--primary)] text-white" : "text-[var(--ink-muted)]"
                }`}
              >
                Due &amp; New
              </button>
              <button
                type="button"
                aria-pressed={cramMode}
                onClick={() => setCramMode(true)}
                className={`cursor-pointer rounded-lg px-2.5 py-1 transition ${
                  cramMode ? "bg-[var(--amber)] text-white" : "text-[var(--ink-muted)]"
                }`}
              >
                Cram All
              </button>
            </div>
            <button
              type="button"
              aria-expanded={hiddenOpen}
              onClick={toggleHiddenPanel}
              className={`cursor-pointer inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-semibold ${
                hiddenOpen
                  ? "border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]"
                  : "border-[var(--border)] text-[var(--ink-muted)] hover:text-[var(--ink)]"
              }`}
            >
              <Ban className="h-3.5 w-3.5" /> Hidden cards{hiddenItems ? ` (${hiddenItems.length})` : ""}
            </button>
            <span className="font-mono-num text-xs rounded-xl bg-[var(--surface-2)] px-2.5 py-1.5">
              Done: {reviewedCount}
            </span>
          </div>
        </div>

        {/* Topic / Study Set / Folder / Volume / Chapter / Tier Filters */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2 text-xs pt-2 border-t border-[var(--border)] [&>*]:min-w-0">
          <div className="relative sm:col-span-2 flex items-center gap-1.5">
            <div className="relative flex-1 min-w-0">
              <Search className="h-3.5 w-3.5 text-[var(--ink-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                maxLength={SEARCH_QUERY_MAX}
                aria-label="FSRS topic or keyword"
                placeholder="Topic / keyword (e.g. HRCT, TB, PE)..."
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] pl-8 pr-3 py-1.5 text-xs outline-none focus:ring-2 focus:ring-[var(--primary)]"
              />
            </div>
            <button
              type="button"
              aria-pressed={exact}
              onClick={() => setExact((v) => !v)}
              className={`cursor-pointer rounded-xl border px-2.5 py-1.5 font-semibold ${
                exact
                  ? "border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]"
                  : "border-[var(--border)] text-[var(--ink-muted)]"
              }`}
            >
              Exact
            </button>
          </div>

          <select
            aria-label="Filter FSRS Study Set"
            value={studySetId}
            onChange={(e) => setStudySetId(e.target.value)}
            className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-semibold"
          >
            <option value="">All Study Sets</option>
            {studySetId && !studySets.some((s) => String(s.study_set_id) === studySetId) && (
              <option value={studySetId}>Set #{studySetId}</option>
            )}
            {studySets.map((s) => (
              <option key={s.study_set_id} value={s.study_set_id}>
                Set: {s.name} ({s.item_count})
              </option>
            ))}
          </select>

          <select
            aria-label="Filter FSRS Folder"
            value={folderId}
            onChange={(e) => setFolderId(e.target.value)}
            className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-semibold"
          >
            <option value="">All Notebook Folders</option>
            {folderId && !folders.some((f) => String(f.folder_id) === folderId) && <option value={folderId}>Folder #{folderId}</option>}
            {folders.map((f) => (
              <option key={f.folder_id} value={f.folder_id}>
                Folder: {f.name}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter FSRS Volume"
            value={volume || ""}
            onChange={(e) => changeVolume(e.target.value ? Number(e.target.value) : null)}
            className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-semibold"
          >
            <option value="">Vol 1 &amp; Vol 2</option>
            <option value="1">Vol 1 Only</option>
            <option value="2">Vol 2 Only</option>
          </select>

          <select
            aria-label="Filter FSRS Chapter"
            value={chapterId}
            onChange={(e) => setChapterId(e.target.value)}
            className="min-w-0 rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-semibold"
          >
            <option value="">All Chapters{volume ? ` (Vol ${volume})` : ""}</option>
            {chapterId && !visibleChapters.some((c) => c.chapter_id === chapterId) && <option value={chapterId}>{chapterId}</option>}
            {visibleChapters.map((c) => (
              <option key={c.chapter_id} value={c.chapter_id}>
                {c.chapter_id}: {c.title}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter FSRS Tier"
            value={tier || ""}
            onChange={(e) => setTier(e.target.value ? Number(e.target.value) : null)}
            className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-semibold"
          >
            <option value="">All Tiers</option>
            <option value="1">Tier 1 Core</option>
            <option value="2">Tier 2 Moderate</option>
            <option value="3">Tier 3 Low Yield</option>
          </select>

          <label className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 font-semibold">
            <input
              type="checkbox"
              checked={bookmarkedOnly}
              onChange={(e) => setBookmarkedOnly(e.target.checked)}
              className="accent-[var(--primary)]"
            />
            <span>Bookmarks Only</span>
          </label>

          <label className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 font-semibold">
            <input
              type="checkbox"
              checked={savedOnly}
              onChange={(e) => setSavedOnly(e.target.checked)}
              className="accent-[var(--primary)]"
            />
            <span>Saved for later only</span>
          </label>
        </div>

        {hiddenOpen && (
          <div className="rounded-xl border border-[var(--border)] bg-[var(--bg)] p-3 space-y-2 text-xs" role="region" aria-label="Hidden cards">
            <div className="flex items-center justify-between gap-2">
              <span className="font-bold">Hidden with &ldquo;Never&rdquo;: these flashcards are in no deck, not even Cram All.</span>
              <button
                type="button"
                onClick={() => void loadHidden()}
                disabled={hiddenLoading}
                className="cursor-pointer font-semibold text-[var(--primary)] hover:underline disabled:opacity-50"
              >
                Refresh
              </button>
            </div>
            {hiddenError && <ErrorNotice compact message={hiddenError} onRetry={() => void loadHidden()} />}
            {hiddenLoading && !hiddenItems ? (
              <p className="text-[var(--ink-muted)]" role="status">
                Loading hidden cards...
              </p>
            ) : hiddenItems && hiddenItems.length === 0 ? (
              <p className="text-[var(--ink-muted)]">Nothing is hidden. A card you rate &ldquo;Never&rdquo; will be listed here so you can restore it.</p>
            ) : (
              <ul className="max-h-60 overflow-y-auto divide-y divide-[var(--border)]">
                {(hiddenItems || []).map((h) => (
                  <li key={h.flashcard_id} className="flex items-start justify-between gap-3 py-2">
                    <div className="min-w-0">
                      <div className="font-semibold text-[var(--ink)] break-words">{h.front}</div>
                      <div className="text-[11px] text-[var(--ink-muted)] break-words">{h.topic_title}</div>
                    </div>
                    <button
                      type="button"
                      disabled={restoringId === h.flashcard_id}
                      onClick={() => void restoreHidden(h.flashcard_id)}
                      className="cursor-pointer shrink-0 inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2 py-1 font-semibold text-[var(--primary)] hover:bg-[var(--primary-soft)] disabled:opacity-50"
                    >
                      <Undo2 className="h-3 w-3" /> {restoringId === h.flashcard_id ? "Restoring..." : "Restore"}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {listsError && <ErrorNotice compact message={listsError} onRetry={() => void reloadLists()} />}

        {(anyFilter || (topicScope && poolMeta)) && !loading && !queueError && (
          <div className="text-[11px] text-[var(--ink-muted)] flex flex-wrap items-center justify-between gap-2" role="status">
            <span>
              {topicScope && poolMeta ? (
                <>
                  Scope: <strong>{poolMeta.total_items}</strong> matched study items = <strong>{poolMeta.synthesized_cards}</strong>{" "}
                  study cards
                  {poolMeta.raw_only_items > 0 && (
                    <>
                      {" "}
                      + <strong>{poolMeta.raw_only_items}</strong> verbatim-only sections (no flashcards yet)
                    </>
                  )}{" "}
                  · <strong>{totalAvailable}</strong> {cramMode ? "flashcards in this cram deck" : "flashcards due or new"}
                </>
              ) : (
                <>
                  Filtered scope · <strong>{totalAvailable}</strong> {cramMode ? "flashcards in this cram deck" : "flashcards due or new"}
                </>
              )}
            </span>
            <span className="flex flex-wrap items-center gap-3">
              {!cramMode && totalAvailable === 0 && (savedOnly || (topicScope && poolMeta && poolMeta.synthesized_cards > 0)) && (
                <button
                  type="button"
                  onClick={() => setCramMode(true)}
                  className="cursor-pointer py-1 font-semibold text-[var(--primary)] hover:underline"
                >
                  Switch to Cram All →
                </button>
              )}
              {anyFilter && (
                <button
                  type="button"
                  onClick={resetToDueQueue}
                  className="cursor-pointer py-1 font-semibold text-[var(--primary)] hover:underline"
                >
                  Clear filters: back to the due queue
                </button>
              )}
            </span>
          </div>
        )}
      </div>

      {actionError && <ErrorNotice message={actionError} />}

      {undoNever && (
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-4 py-2.5 text-xs"
          role="status"
        >
          <span>
            <strong>Hidden:</strong> this flashcard will not be shown again (find it under &ldquo;Hidden cards&rdquo;).
          </span>
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleUndoNever()}
            className="cursor-pointer inline-flex items-center gap-1 font-semibold text-[var(--primary)] hover:underline disabled:opacity-50"
          >
            <Undo2 className="h-3.5 w-3.5" /> Undo
          </button>
        </div>
      )}

      {loading ? (
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-10 text-center text-xs text-[var(--ink-muted)]" role="status">
          Loading flashcards...
        </div>
      ) : queueError ? (
        <ErrorNotice
          message={`The deck could not be loaded, so this is not an empty or finished queue: ${queueError}`}
          onRetry={() => void loadQueue()}
        />
      ) : !current ? (
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-10 text-center space-y-3">
          <Sparkles className="h-7 w-7 text-[var(--accent)] mx-auto" />
          <div className="text-base font-bold">
            {queue.length === 0 ? (cramMode ? "No Flashcards In This Scope" : "Queue Caught Up") : "Cram Session Complete"}
          </div>
          <p className="text-xs text-[var(--ink-muted)]">
            {queue.length === 0
              ? cramMode
                ? "No flashcard matches these filters. Verbatim-only sections have no flashcards until they are synthesized."
                : "No due or unseen flashcards match this filter right now. Try Cram All to drill ahead without affecting intervals."
              : `You drilled all ${queue.length} cards of this deck${requeuedCount > 0 ? `, including ${requeuedCount} re-queued misses` : ""}.`}
          </p>
          <div className="flex flex-wrap items-center justify-center gap-2">
            <button
              type="button"
              onClick={() => void loadQueue()}
              className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-4 py-2 text-xs font-semibold text-white"
            >
              <RotateCcw className="h-3.5 w-3.5" /> {cramMode ? "Restart Cram" : "Refresh Queue"}
            </button>
            {!cramMode && (
              <button
                type="button"
                onClick={() => setCramMode(true)}
                className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-4 py-2 text-xs font-semibold"
              >
                Switch to Cram All
              </button>
            )}
          </div>
        </div>
      ) : (
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 space-y-5 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className={`font-bold px-2 py-0.5 rounded border ${tierBadgeClass(Number(cramMode ? 2 : current.is_new ? 1 : 2))}`}>
                {cramMode ? "CRAM" : current.is_new ? "NEW" : "DUE"}
              </span>
              <span className="font-mono-num uppercase text-[var(--ink-muted)]">{current.card_type}</span>
              <span className="font-semibold text-[var(--primary)]">
                {current.chapter_id} · {current.topic_title}
              </span>
            </div>
            <span className="font-mono-num text-[var(--ink-muted)]" aria-live="polite">
              {index + 1} / {queue.length}
              {!cramMode && totalAvailable > queue.length ? ` in this batch · ${totalAvailable} due or new in scope` : ""}
            </span>
          </div>

          <div
            role="button"
            tabIndex={0}
            aria-label={flipped ? "Flashcard, answer shown. Activate to hide the answer." : "Flashcard. Activate to reveal the answer."}
            onClick={() => setFlipped((v) => !v)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                setFlipped((v) => !v);
              }
            }}
            className="cursor-pointer rounded-2xl border border-[var(--border)] bg-[var(--surface-2)] p-6 min-h-[190px] flex flex-col justify-center text-center space-y-4 transition hover:border-[var(--primary)]"
          >
            <p className="text-base sm:text-lg font-bold text-[var(--ink)]">{current.front}</p>
            {flipped ? (
              <div className="border-t border-[var(--border)] pt-4 text-sm sm:text-base font-medium text-[var(--accent)] leading-relaxed">
                {current.back}
              </div>
            ) : (
              <p className="text-xs text-[var(--ink-muted)]">Click card or press Space to reveal answer</p>
            )}
          </div>

          {flipped && (
            <div className="space-y-2.5">
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
                {(
                  [
                    [1, cramMode ? "Repeat Soon" : "Again", "again", "bg-red-600"],
                    [2, "Hard", "hard", "bg-amber-600"],
                    [3, "Good", "good", "bg-emerald-600"],
                    [4, "Easy", "easy", "bg-blue-600"],
                  ] as const
                ).map(([rating, label, key, color]) => (
                  <button
                    key={rating}
                    type="button"
                    disabled={busy}
                    onClick={() => void handleAction(rating)}
                    className={`cursor-pointer rounded-xl ${color} text-white px-3 py-2.5 text-center hover:opacity-95 transition disabled:opacity-50`}
                  >
                    <div className="text-xs font-bold">
                      {label} [{rating}]
                    </div>
                    <div className="font-mono-num text-[11px] opacity-90">
                      {cramMode
                        ? rating === 1
                          ? "+3 cards"
                          : "practice"
                        : current.interval_previews
                          ? formatIntervalDays(current.interval_previews[key])
                          : ""}
                    </div>
                  </button>
                ))}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleNever()}
                  title="Never show this flashcard again: not relevant, or already second nature. You can restore it from Hidden cards."
                  className="cursor-pointer col-span-2 sm:col-span-1 rounded-xl bg-slate-700 text-white px-3 py-2.5 text-center hover:opacity-95 transition disabled:opacity-50"
                >
                  <div className="text-xs font-bold">Never [5]</div>
                  <div className="font-mono-num text-[11px] opacity-90">hide forever</div>
                </button>
              </div>
              {busy && (
                <p className="text-center text-[11px] text-[var(--ink-muted)]" role="status">
                  Saving your rating...
                </p>
              )}
              {cramMode && (
                <div className="text-center">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleAction(3, true)}
                    className="cursor-pointer text-[11px] font-semibold text-[var(--ink-muted)] hover:text-[var(--primary)] hover:underline disabled:opacity-50"
                  >
                    Commit &ldquo;Good&rdquo; to real FSRS schedule instead
                  </button>
                </div>
              )}
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-[var(--border)]">
            {current.card_id ? (
              <button
                type="button"
                aria-expanded={previewOpen}
                onClick={toggleParentPreview}
                className="cursor-pointer inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--ink-muted)] hover:text-[var(--ink)]"
              >
                {previewOpen ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                <span>{previewOpen ? "Hide Card Findings & Figures" : "Preview Card Findings & Figures"}</span>
              </button>
            ) : (
              <span />
            )}
            <button
              type="button"
              aria-pressed={!!current.saved}
              disabled={saving}
              onClick={() => void handleToggleSaved()}
              title="Save this flashcard for later review. Use the 'Saved for later only' filter to study just your saved cards."
              className={`cursor-pointer inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-semibold disabled:opacity-50 ${
                current.saved
                  ? "border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]"
                  : "border-[var(--border)] text-[var(--ink-muted)] hover:text-[var(--ink)]"
              }`}
            >
              {current.saved ? <BookmarkCheck className="h-3.5 w-3.5" /> : <Bookmark className="h-3.5 w-3.5" />}
              <span>{current.saved ? "Saved for later" : "Save for later"} [S]</span>
            </button>
            {current.card_id ? (
              <button
                type="button"
                onClick={() => onOpenCard(current.card_id!)}
                className="cursor-pointer inline-flex items-center gap-1 text-xs font-semibold text-[var(--primary)] hover:underline"
              >
                <BookOpen className="h-3.5 w-3.5" /> Open Full Study Card →
              </button>
            ) : (
              <span />
            )}
          </div>

          {previewOpen && previewLoading && (
            <p className="text-xs text-[var(--ink-muted)]" role="status">
              Loading the parent card...
            </p>
          )}
          {previewOpen && previewError && (
            <ErrorNotice compact message={previewError} onRetry={() => current.card_id && void loadPreview(current.card_id)} />
          )}

          {previewOpen && previewCurrent && (
            <div className="rounded-xl border border-[var(--border)] bg-[var(--bg)] p-4 space-y-3 text-xs">
              {previewCurrent.is_raw_fallback ? (
                <div className="space-y-2">
                  <div className="font-bold uppercase text-[10px] text-cyan-700 dark:text-cyan-300">
                    Verbatim Sutton source (this section has no synthesized card yet)
                  </div>
                  {(previewCurrent.raw_chunks || []).length === 0 ? (
                    <p className="text-[var(--ink-muted)]">No verbatim prose is attached to this section.</p>
                  ) : (
                    <div className="max-h-72 overflow-y-auto space-y-3 pr-1">
                      {(previewCurrent.raw_chunks || []).map((chk) => (
                        <div key={chk.chunk_id} className="space-y-1.5">
                          <div className="font-semibold text-[var(--primary)]">{chk.heading_path.join(" / ")}</div>
                          {chk.paragraphs.map((p, i) => (
                            <p key={i} className="leading-relaxed text-[var(--ink)]">
                              {p.text}
                            </p>
                          ))}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ) : (
                <>
                  <div>
                    <span className="font-bold uppercase text-[10px] text-[var(--primary)]">Modality: </span>
                    <span className="font-semibold">{previewCurrent.card.modality_of_choice}</span>
                  </div>
                  <p className="text-[var(--ink)]">{previewCurrent.card.core_pattern}</p>
                  {previewCurrent.card.key_imaging_findings.length > 0 && (
                    <ul className="list-disc pl-4 space-y-1 text-[var(--ink-muted)]">
                      {previewCurrent.card.key_imaging_findings.map((f, i) => (
                        <li key={i}>{f}</li>
                      ))}
                    </ul>
                  )}
                </>
              )}
              {previewFigures.length > 0 && (
                <div className="space-y-2 pt-1">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ink-muted)]">
                    <span role="status">
                      Showing {shownFigures.length} of {previewFigures.length} figures
                    </span>
                    {previewFigures.length > PREVIEW_FIGURES && (
                      <button
                        type="button"
                        aria-expanded={showAllFigures}
                        onClick={() => setShowAllFigures((v) => !v)}
                        className="cursor-pointer font-semibold text-[var(--primary)] hover:underline"
                      >
                        {showAllFigures ? `Show first ${PREVIEW_FIGURES}` : `Show all ${previewFigures.length}`}
                      </button>
                    )}
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                    {shownFigures.map((fig) => (
                      <div key={fig.figure_id} className="rounded-lg border border-[var(--border)] p-1.5 bg-slate-950">
                        <img src={`/media/${fig.media_rel}`} alt={fig.label} loading="lazy" className="w-full h-24 object-contain" />
                        <div className="text-[10px] text-slate-300 mt-1 truncate">{fig.label}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
});
