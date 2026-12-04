"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, CheckCircle2, ChevronLeft, ChevronRight, Filter, ListOrdered, Play, Sparkles, X } from "lucide-react";
import { apiFetch, errorMessage, isAbortError, SEARCH_QUERY_MAX, tierBadgeClass } from "@/lib/api";
import {
  cardTermsState,
  countSourceTerms,
  loadedMarks,
  summarizeCardTerms,
  type CardTermsState,
  type LoadedMarks,
  type TermBlock,
} from "@/lib/highlights";
import { hasModifierKey, isTypingTarget, useLatestRef, visibleDialogCount } from "@/lib/hooks";
import {
  chapterIdOf,
  EARLIER_QUEUE_MAX,
  isSourceOnlyMatch,
  matchIntentStep,
  queueMasteredCount,
  queueSignature,
  resolveCardSearch,
  termOrigin,
  wantsFirstCard,
  type FirstCardIntent,
  type TermOrigin,
} from "@/lib/queue";
import { termMarksPath } from "@/lib/requests";
import type {
  CardDetailResponse,
  CardSearch,
  CardSourcesResponse,
  ChapterSummary,
  ProgressFlags,
  ProvenanceBullet,
  SourceChunk,
  TermMarksResponse,
  TopicQueueState,
  UserHighlight,
} from "@/lib/types";
import { ErrorNotice } from "../ErrorNotice";
import { StrictCardView } from "../StrictCardView";
import { SourceDrawer } from "../SourceDrawer";
import { NO_SOURCE_TERMS, type SourceTermState } from "../TermSummaryLine";

interface ChapterCardPreview {
  card_id: string;
  chapter_id: string;
  tier: number;
  topic_title: string;
  core_pattern: string;
  word_count_study: number;
  word_count_source: number;
  dedup_role: string;
  has_tables: boolean;
  has_figures: boolean;
  has_flowcharts: boolean;
  mastered: boolean;
  bookmarked: boolean;
  is_raw_fallback?: boolean;
}

/** The search a single card was opened with, from a hit or a looser mention (outside or inside a queue). */
export interface ReaderCardContext extends CardSearch {
  cardId: string;
}

export interface ReaderIntent {
  cardId: string;
  nonce: number;
}

export interface ChapterRequest {
  chapterId: string;
  nonce: number;
}

/** Everything about the search that the card on screen is shown with. */
interface ShownTerms {
  cardId: string;
  terms: CardTermsState | null;
  source: SourceTermState;
  origin: TermOrigin;
}

const NO_CHUNKS: SourceChunk[] = [];
const NO_BULLETS: ProvenanceBullet[] = [];
const NO_HIGHLIGHTS: UserHighlight[] = [];
const NO_BLOCKS: TermBlock[] = [];

/** Second step of ending a queue, shown in both the active and the paused banner. Focus starts on the safe choice. */
function EndQueueConfirm({ onEnd, onKeep }: { onEnd: () => void; onKeep: () => void }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-lg border border-red-500/40 bg-[var(--surface)] pl-2 pr-1 py-0.5 text-xs" role="alert">
      <span className="font-semibold">End this queue?</span>
      <button type="button" onClick={onEnd} className="cursor-pointer rounded-md px-2 py-1 font-bold text-[var(--danger)] hover:underline">
        End
      </button>
      <button type="button" autoFocus onClick={onKeep} className="cursor-pointer rounded-md px-2 py-1 font-semibold hover:underline">
        Keep
      </button>
    </span>
  );
}

export const ReaderWorkspace = React.memo(function ReaderWorkspace({
  active,
  selectedCardId,
  onNavigate,
  dedupDefault,
  topicQueue,
  previousQueues,
  queueNotice,
  onDismissQueueNotice,
  cardContext,
  matchIntent,
  chapterRequest,
  onQueueStep,
  onQueueJump,
  onQueuePause,
  onQueueResume,
  onQueueEnd,
  onResumePreviousQueue,
  onDismissPreviousQueue,
  onProgress,
}: {
  /** False while another tab is shown: the reader stays mounted but must not react to global keys. */
  active: boolean;
  selectedCardId: string | null;
  /** Open a card by id: jumps inside a running queue when it is a member, otherwise pauses the queue. */
  onNavigate: (cardId: string) => void;
  dedupDefault: boolean;
  topicQueue: TopicQueueState | null;
  /** Queues that were replaced by a later one, most recent first; each is still resumable. */
  previousQueues: TopicQueueState[];
  /** Said once when an earlier queue with progress had to be removed. */
  queueNotice: string;
  onDismissQueueNotice: () => void;
  /** The search of a single card opened from a hit or a looser mention; it wins over the queue's for that card. */
  cardContext: ReaderCardContext | null;
  /** One-shot request to show the matching passage of a card as soon as it is loaded. */
  matchIntent: ReaderIntent | null;
  chapterRequest: ChapterRequest | null;
  onQueueStep: (delta: 1 | -1) => void;
  onQueueJump: (index: number) => void;
  onQueuePause: () => void;
  onQueueResume: () => void;
  onQueueEnd: () => void;
  /** The argument is the queue's signature (queueSignature). */
  onResumePreviousQueue: (signature: string) => void;
  onDismissPreviousQueue: (signature: string) => void;
  /** userChange = the user toggled it here; false = flags observed while loading the card. */
  onProgress: (cardId: string, flags: ProgressFlags, userChange: boolean) => void;
}) {
  const [chapters, setChapters] = useState<ChapterSummary[]>([]);
  const [chaptersError, setChaptersError] = useState("");
  const [chaptersNonce, setChaptersNonce] = useState(0);
  const [tierFilter, setTierFilter] = useState<number | null>(null);
  // Start on the chapter of the card being opened; a fixed default chapter would race with (and override) that card.
  const [activeChapterId, setActiveChapterId] = useState<string>(() => (selectedCardId ? chapterIdOf(selectedCardId) : ""));
  const [chapterCards, setChapterCards] = useState<ChapterCardPreview[]>([]);
  const [chapterCardsFor, setChapterCardsFor] = useState("");
  const [chapterError, setChapterError] = useState("");
  const [chapterNonce, setChapterNonce] = useState(0);
  const [dedup, setDedup] = useState<boolean>(dedupDefault);
  // Cards in the open Ch 91–92 chapter that the toggle can hide; 0 means it has nothing to do there.
  const [dedupRedundant, setDedupRedundant] = useState<number | null>(null);

  const [detail, setDetail] = useState<CardDetailResponse | null>(null);
  // Bumped whenever a freshly fetched copy of a card is put on screen, so the card view can take over its lists.
  const [detailVersion, setDetailVersion] = useState(0);
  const [detailError, setDetailError] = useState("");
  const [detailNonce, setDetailNonce] = useState(0);
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [refreshError, setRefreshError] = useState("");
  const [actionError, setActionError] = useState("");

  const [sourceOpen, setSourceOpen] = useState(false);
  const [notesOpen, setNotesOpen] = useState(false);
  const [sources, setSources] = useState<CardSourcesResponse | null>(null);
  // The failure belongs to one card: it must not be shown for the card opened next.
  const [sourcesError, setSourcesError] = useState<{ cardId: string; message: string } | null>(null);
  const [sourcesNonce, setSourcesNonce] = useState(0);
  // Where the search is printed in the open card: the server's answer for one card and one search.
  const [termMarks, setTermMarks] = useState<LoadedMarks | null>(null);
  // The failure belongs to one request: it is not shown for another card or search.
  const [termMarksError, setTermMarksError] = useState<{ path: string; message: string } | null>(null);
  const [termMarksNonce, setTermMarksNonce] = useState(0);
  const [liveHighlights, setLiveHighlights] = useState<{ cardId: string; highlights: UserHighlight[] } | null>(null);
  const [focusMatchNonce, setFocusMatchNonce] = useState(0);
  // Bumped by the Source Drawer's "show it in the item": the card scrolls to its own first mark.
  const [showTermsNonce, setShowTermsNonce] = useState(0);
  const [confirmEnd, setConfirmEnd] = useState(false);

  const queueListRef = useRef<HTMLDivElement>(null);
  const cardWrapRef = useRef<HTMLDivElement>(null);
  const endButtonRef = useRef<HTMLButtonElement>(null);
  const handledIntent = useRef(0);
  const handledChapterRequest = useRef(0);
  // Card and attempt of the source request in flight, so one card's source text is asked for once.
  const sourcesRequest = useRef("");
  // The profile preference applies until the box is toggled by hand in this session.
  const dedupTouched = useRef(false);
  // Card whose request is in flight, so returning to the reader does not start a second one for it.
  const fetchingRef = useRef<string | null>(null);
  // Counts changes made to the open card here (progress, highlights, notes, folders, sets). A refreshed copy that
  // was requested before such a change is older than what is on screen and is not applied.
  const localEdits = useRef(0);
  const wasActive = useRef(active);
  // Header Prev / Next that started a navigation: the same button gets focus back once the new card is shown.
  const headerFocus = useRef<{ label: string; cardId: string } | null>(null);

  const queue = topicQueue && topicQueue.items.length > 0 ? topicQueue : null;
  const queueActive = !!queue && !queue.paused;
  const queueItem = queue ? queue.items[queue.index] : undefined;
  const queuePrevId = queueActive && queue.index > 0 ? queue.items[queue.index - 1].card_id : null;
  const queueNextId = queueActive && queue.index < queue.items.length - 1 ? queue.items[queue.index + 1].card_id : null;
  const queueMastered = useMemo(() => (queue ? queueMasteredCount(queue) : 0), [queue]);
  const queueIds = useMemo(() => new Set(queue ? queue.items.map((it) => it.card_id) : []), [queue?.items]);

  // The card on screen is only interactive when it is the selected card (never the previous one under a new position).
  const detailCurrent = detail && detail.card_id === selectedCardId ? detail : null;
  const detailStale = !!detail && !detailCurrent;

  // The search the open card is shown with. Where it is printed is asked of the server for this card and this
  // search: the marks on the card and in the Source Drawer are the search's own matches, from one matcher.
  const selectedInQueue = !!queue && !!selectedCardId && queueIds.has(selectedCardId);
  const resolvedSearch = resolveCardSearch(selectedCardId, cardContext, queue, selectedInQueue, SEARCH_QUERY_MAX);
  const cardSearch = resolvedSearch.search;
  // The path names the card, the query, exact and loose. Marks and failures are kept under the path they were
  // asked with and count only while it is the path of the open card: never for another card or search.
  // No search known: null, so nothing is marked and no summary line is shown, as for a card from the chapter list.
  const marksPath = selectedCardId && cardSearch ? termMarksPath(selectedCardId, cardSearch) : "";
  const searchIsLoose = !!cardSearch && cardSearch.loose;
  const cardTerms = useMemo(
    () => cardTermsState(marksPath, termMarks, termMarksError, searchIsLoose),
    [marksPath, termMarks, termMarksError, searchIsLoose]
  );
  const termMatcher = cardTerms ? cardTerms.matcher : null;
  // A verbatim packet scrolls to its first mark: a "show the match" request for it waits until they are loaded.
  const marksPending = !!cardTerms && cardTerms.status !== "ready";
  // A synthesized card whose search is marked somewhere: its verbatim source is read as well (with the drawer
  // closed), so the card can say how often the search is printed there. A verbatim packet shows its source
  // itself, and a search that is marked nowhere at all needs no reading.
  const wantSourceTerms = !!termMatcher && termMatcher.size > 0 && !!detailCurrent && !detailCurrent.is_raw_fallback;

  const selectedRef = useLatestRef(selectedCardId);
  const queueActiveRef = useLatestRef(queueActive);
  const activeChapterRef = useLatestRef(activeChapterId);
  const sourcesRef = useLatestRef(sources);
  const detailRef = useLatestRef(detail);
  const termMarksRef = useLatestRef(termMarks);
  // Set only when a chapter itself was chosen (chapter picker, "Browse chapter", cold start): its first card opens
  // once the list arrives, provided no other card was opened in the meantime. Inferring it from "the selected card
  // is in another chapter" let a late chapter list replace a card that had just been opened.
  const firstCardFor = useRef<FirstCardIntent | null>(null);
  const syncedCardRef = useRef(selectedCardId);

  function chooseChapter(chapterId: string) {
    if (chapterId !== activeChapterRef.current) firstCardFor.current = { chapterId, selected: selectedRef.current };
    setActiveChapterId(chapterId);
  }

  useEffect(() => {
    let cancelled = false;
    setChaptersError("");
    apiFetch<{ chapters: ChapterSummary[] }>("/api/chapters")
      .then((res) => {
        if (cancelled) return;
        setChapters(res.chapters);
        if (!selectedRef.current && !activeChapterRef.current) {
          const firstReady = res.chapters.find((c) => (c.packet_count || c.card_count) > 0) || res.chapters[0];
          if (firstReady) chooseChapter(firstReady.chapter_id);
        }
      })
      .catch((err) => {
        if (!cancelled) setChaptersError(errorMessage(err, "The chapter list could not be loaded."));
      });
    return () => {
      cancelled = true;
    };
  }, [chaptersNonce]);

  // A hit without a parent card asks for its chapter to be opened.
  useEffect(() => {
    if (!chapterRequest || chapterRequest.nonce === handledChapterRequest.current) return;
    handledChapterRequest.current = chapterRequest.nonce;
    chooseChapter(chapterRequest.chapterId);
  }, [chapterRequest]);

  // The reader stays mounted, so a preference changed in the profile has to be picked up while it is open.
  useEffect(() => {
    if (!dedupTouched.current) setDedup(dedupDefault);
  }, [dedupDefault]);

  useEffect(() => {
    if (!activeChapterId) return;
    let cancelled = false;
    setChapterError("");
    apiFetch<{ cards: ChapterCardPreview[]; dedup_redundant_total?: number }>(
      `/api/chapters/${encodeURIComponent(activeChapterId)}?dedup=${dedup}`,
    )
      .then((res) => {
        if (cancelled) return;
        setChapterCards(res.cards);
        setDedupRedundant(res.dedup_redundant_total ?? 0);
        setChapterCardsFor(activeChapterId);
        const intent = firstCardFor.current;
        if (intent && intent.chapterId === activeChapterId) firstCardFor.current = null;
        if (wantsFirstCard(intent, activeChapterId, selectedRef.current, queueActiveRef.current, res.cards.length)) {
          onNavigate(res.cards[0].card_id);
        }
      })
      .catch((err) => {
        if (cancelled) return;
        setChapterCards([]);
        setChapterCardsFor(activeChapterId);
        setChapterError(errorMessage(err, "This chapter could not be loaded."));
      });
    return () => {
      cancelled = true;
    };
  }, [activeChapterId, dedup, chapterNonce]);

  useEffect(() => {
    setActionError("");
    setRefreshError("");
    if (!selectedCardId) {
      syncedCardRef.current = selectedCardId;
      setDetail(null);
      setDetailError("");
      return;
    }
    // A newly opened card decides the chapter; a retry of the same card leaves a chapter chosen since then alone.
    if (selectedCardId !== syncedCardRef.current) {
      syncedCardRef.current = selectedCardId;
      firstCardFor.current = null;
      const chapterId = chapterIdOf(selectedCardId);
      if (chapterId) setActiveChapterId(chapterId);
    }
    let cancelled = false;
    // The same card is already on screen (the reader was shown again): it stays visible while a fresh copy loads.
    const refreshing = detailRef.current?.card_id === selectedCardId;
    const editsAtStart = localEdits.current;
    fetchingRef.current = selectedCardId;
    setDetailError("");
    apiFetch<CardDetailResponse>(`/api/cards/${encodeURIComponent(selectedCardId)}`)
      .then((d) => {
        // A superseded response (fast J / K) must never replace the card of the current position.
        if (cancelled) return;
        fetchingRef.current = null;
        // A copy requested before a change made here would put the older state back on screen.
        if (refreshing && localEdits.current !== editsAtStart) return;
        setDetail(d);
        setDetailVersion((v) => v + 1);
        onProgress(d.card_id, { mastered: !!d.progress.mastered, bookmarked: !!d.progress.bookmarked }, false);
        apiFetch(`/api/cards/${encodeURIComponent(selectedCardId)}/progress`, {
          method: "POST",
          body: JSON.stringify({ mark_viewed: true }),
        }).catch(() => {});
      })
      .catch((err) => {
        if (cancelled) return;
        fetchingRef.current = null;
        if (refreshing) {
          setRefreshError(errorMessage(err, "request failed"));
          return;
        }
        // A pending "show the match" for this card stays pending: Retry is the same opening of the same card.
        // It is dropped when another card is selected (see the effect below).
        setDetail(null);
        setDetailError(errorMessage(err, "This card could not be loaded."));
      });
    return () => {
      cancelled = true;
      if (fetchingRef.current === selectedCardId) fetchingRef.current = null;
    };
  }, [selectedCardId, detailNonce, refreshNonce]);

  // Back on the reader with the same card: its highlights, notes, folders or set membership may have been changed
  // in another view. Declared after the card loader, so a card that was just opened is already being fetched.
  useEffect(() => {
    const was = wasActive.current;
    wasActive.current = active;
    if (active && !was && selectedCardId && fetchingRef.current !== selectedCardId) setRefreshNonce((n) => n + 1);
  }, [active]);

  // Source text follows the selected card, so the drawer reloads when J / K changes the card while it is open.
  // It is also read, with the drawer closed, for a synthesized card whose search is marked somewhere. A request
  // is identified by card and attempt: opening the drawer while that request is running does not start a second
  // one, and an answer for a card that is no longer selected is ignored.
  useEffect(() => {
    if (!selectedCardId || (!sourceOpen && !wantSourceTerms)) return;
    if (sourcesRef.current && sourcesRef.current.card_id === selectedCardId) return;
    const request = `${selectedCardId}#${sourcesNonce}`;
    if (sourcesRequest.current === request) return;
    sourcesRequest.current = request;
    setSources(null);
    setSourcesError(null);
    apiFetch<CardSourcesResponse>(`/api/cards/${encodeURIComponent(selectedCardId)}/sources`)
      .then((s) => {
        if (sourcesRequest.current !== request) return;
        sourcesRequest.current = "";
        setSources({ ...s, card_id: selectedCardId });
      })
      .catch((err) => {
        if (sourcesRequest.current !== request) return;
        sourcesRequest.current = "";
        setSourcesError({ cardId: selectedCardId, message: errorMessage(err, "request failed") });
      });
  }, [sourceOpen, wantSourceTerms, selectedCardId, sourcesNonce]);

  // Where the search is printed in the open card, asked once per card and search. A request for a card or search
  // that is no longer the open one is aborted and its answer ignored. Coming back to the reader keeps the marks:
  // they depend on the book and the query only.
  useEffect(() => {
    if (!marksPath || termMarksRef.current?.path === marksPath) return;
    const controller = new AbortController();
    setTermMarksError(null);
    apiFetch<TermMarksResponse>(marksPath, { signal: controller.signal })
      .then((res) => {
        if (controller.signal.aborted) return;
        setTermMarks(loadedMarks(marksPath, res));
      })
      .catch((err) => {
        if (controller.signal.aborted || isAbortError(err)) return;
        setTermMarksError({ path: marksPath, message: errorMessage(err, "request failed") });
      });
    return () => controller.abort();
  }, [marksPath, termMarksNonce]);

  // "Show me the match": synthesized cards open the Source Drawer, verbatim packets scroll to the first match.
  // The request belongs to one opening of one card: it waits while that card loads (also through a Retry after
  // a failed load) and is void once another card is selected. A verbatim packet also waits for its marks, which
  // arrive on their own; the drawer of a synthesized card shows them as soon as they are there.
  useEffect(() => {
    const shown = detailCurrent ? detailCurrent.card_id : null;
    const awaitingMarks = !!detailCurrent?.is_raw_fallback && marksPending;
    const step = matchIntentStep(matchIntent, handledIntent.current, selectedCardId, shown, awaitingMarks);
    if (!matchIntent || step === "idle" || step === "wait") return;
    handledIntent.current = matchIntent.nonce;
    if (step === "void" || !detailCurrent) return;
    if (detailCurrent.is_raw_fallback) setFocusMatchNonce((n) => n + 1);
    else setSourceOpen(true);
  }, [matchIntent, detailCurrent, selectedCardId, marksPending]);

  useEffect(() => {
    setConfirmEnd(false);
  }, [queue?.title, queueActive]);

  // "Keep" removes the confirmation it is part of: focus goes back to the End button instead of being dropped.
  const hadConfirmEnd = useRef(false);
  useEffect(() => {
    const had = hadConfirmEnd.current;
    hadConfirmEnd.current = confirmEnd;
    if (had && !confirmEnd && (!document.activeElement || document.activeElement === document.body)) {
      endButtonRef.current?.focus();
    }
  }, [confirmEnd]);

  // The card on screen is inert while the next one loads, which takes focus away from its header buttons. Once
  // the requested card is shown, the same Prev / Next button (or the other one at an end) has focus again.
  useEffect(() => {
    const pending = headerFocus.current;
    if (!pending || !detailCurrent) return;
    headerFocus.current = null;
    if (detailCurrent.card_id !== pending.cardId) return;
    const now = document.activeElement;
    // Focus is kept when the user has moved it somewhere else meanwhile; a button that is now disabled cannot hold it.
    const lost = !now || now === document.body || (now instanceof HTMLButtonElement && now.disabled);
    if (!lost) return;
    const wrap = cardWrapRef.current;
    const same = wrap?.querySelector<HTMLButtonElement>(`button[aria-label="${pending.label}"]:not(:disabled)`);
    const either = wrap?.querySelector<HTMLButtonElement>(
      'button[aria-label="Previous topic"]:not(:disabled), button[aria-label="Next topic"]:not(:disabled)'
    );
    (same || either)?.focus({ preventScroll: true });
  }, [detailCurrent?.card_id]);

  function navigateFromCard(cardId: string) {
    const el = document.activeElement;
    const label = el instanceof HTMLElement && cardWrapRef.current?.contains(el) ? el.getAttribute("aria-label") : null;
    headerFocus.current = label === "Previous topic" || label === "Next topic" ? { label, cardId } : null;
    onNavigate(cardId);
  }

  // Keep the current queue item visible in its list without moving the page.
  useEffect(() => {
    if (!queueActive) return;
    const list = queueListRef.current;
    const el = list?.querySelector<HTMLElement>('[data-queue-current="true"]');
    if (!list || !el) return;
    const top = el.offsetTop;
    const bottom = top + el.offsetHeight;
    if (top < list.scrollTop) list.scrollTop = top;
    else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight;
  }, [queueActive, queue?.index]);

  const keyState = useLatestRef({
    detail: detailCurrent,
    selectedCardId,
    queueActive,
    queuePrevId,
    queueNextId,
    notesOpen,
    onQueueStep,
    onNavigate,
  });

  useEffect(() => {
    if (!active) return;
    function onKey(e: KeyboardEvent) {
      // Ctrl/Cmd/Alt combinations belong to the browser and the global search shortcut.
      if (hasModifierKey(e) || isTypingTarget(e.target)) return;
      const s = keyState.current;
      const key = e.key.toLowerCase();
      const dialogs = visibleDialogCount();
      if (dialogs > 0) {
        // Overlays own the keyboard: every dialog handles its own Escape and Tab, the Source Drawer its J / K / S,
        // and J / K must never change the card underneath a notes drawer, lightbox or the search modal.
        if (dialogs === 1 && s.notesOpen && key === "n") {
          e.preventDefault();
          setNotesOpen(false);
        }
        return;
      }
      if (key === "s" && s.selectedCardId) {
        e.preventDefault();
        setSourceOpen(true);
      } else if (key === "n" && s.detail) {
        e.preventDefault();
        setNotesOpen(true);
      } else if (key === "j") {
        if (s.queueActive) {
          if (s.queueNextId) {
            e.preventDefault();
            s.onQueueStep(1);
          }
        } else if (s.detail?.next_card_id) {
          e.preventDefault();
          s.onNavigate(s.detail.next_card_id);
        }
      } else if (key === "k") {
        if (s.queueActive) {
          if (s.queuePrevId) {
            e.preventDefault();
            s.onQueueStep(-1);
          }
        } else if (s.detail?.prev_card_id) {
          e.preventDefault();
          s.onNavigate(s.detail.prev_card_id);
        }
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active]);

  async function handleProgress(patch: { mastered?: boolean; bookmarked?: boolean; personal_note?: string }): Promise<boolean> {
    const cardId = detailCurrent?.card_id;
    if (!cardId) return false;
    setActionError("");
    localEdits.current += 1;
    try {
      const upd = await apiFetch<{ mastered: boolean; bookmarked: boolean; personal_note: string }>(
        `/api/cards/${encodeURIComponent(cardId)}/progress`,
        { method: "POST", body: JSON.stringify(patch) }
      );
      // The user may have moved on while this was saving: patch by id, never write back a captured card or queue.
      setDetail((cur) =>
        cur && cur.card_id === cardId
          ? {
              ...cur,
              progress: {
                ...cur.progress,
                mastered: upd.mastered ? 1 : 0,
                bookmarked: upd.bookmarked ? 1 : 0,
                personal_note: upd.personal_note,
              },
            }
          : cur
      );
      setChapterCards((prev) =>
        prev.map((c) => (c.card_id === cardId ? { ...c, mastered: upd.mastered, bookmarked: upd.bookmarked } : c))
      );
      onProgress(cardId, { mastered: upd.mastered, bookmarked: upd.bookmarked }, true);
      return true;
    } catch (err) {
      setActionError(`Your change to ${cardId} was not saved: ${errorMessage(err, "request failed")}`);
      return false;
    }
  }

  const filteredChapters = useMemo(() => {
    const list = chapters.filter((c) => (tierFilter ? c.tier === tierFilter : true));
    // The open chapter always stays selectable, even when the tier filter would hide it.
    const current = chapters.find((c) => c.chapter_id === activeChapterId);
    return current && !list.includes(current) ? [current, ...list] : list;
  }, [chapters, tierFilter, activeChapterId]);

  const effectiveDetail = detail && queueActive ? { ...detail, prev_card_id: queuePrevId, next_card_id: queueNextId } : detail;

  const sourceOnlyItem = queueActive && !!queueItem && isSourceOnlyMatch(queueItem) && !queueItem.is_raw_fallback;

  const chapterListReady = chapterCardsFor === activeChapterId;
  const sourcesCurrent = sources && sources.card_id === selectedCardId ? sources : null;
  const sourcesErrorNow = sourcesError && sourcesError.cardId === selectedCardId ? sourcesError.message : "";
  // The selected card as a member of the queue: its title for the drawer, its match sources for the card.
  const selectedQueueItem = useMemo(
    () => (selectedInQueue && queue ? queue.items.find((it) => it.card_id === selectedCardId) : undefined),
    [selectedInQueue, queue?.items, selectedCardId]
  );
  // The cited claims the Source Drawer lists; the same list is counted for "Verbatim source (n)".
  const drawerBullets = sourcesCurrent?.bullets_with_provenance || detailCurrent?.card.bullets_with_provenance || NO_BULLETS;
  // The number of marks the Source Drawer shows: in its cited claims, headings and paragraphs.
  const sourceHitCount = useMemo(
    () => (sourcesCurrent && termMatcher ? countSourceTerms(sourcesCurrent.chunks, drawerBullets, termMatcher) : 0),
    [sourcesCurrent, drawerBullets, termMatcher]
  );
  const sourceTerms = useMemo<SourceTermState>(() => {
    if (!wantSourceTerms) return NO_SOURCE_TERMS;
    if (sourcesCurrent) return { status: "ready", count: sourceHitCount, error: "" };
    if (sourcesErrorNow) return { status: "error", count: 0, error: sourcesErrorNow };
    return { status: "loading", count: 0, error: "" };
  }, [wantSourceTerms, sourcesCurrent, sourceHitCount, sourcesErrorNow]);
  // Where the item itself prints the search, for the drawer to name when its source blocks do not print it.
  // The text of a verbatim packet is left out: it is the text the drawer shows.
  const cardTermBlocks = useMemo(
    () => (detailCurrent && termMatcher ? summarizeCardTerms(detailCurrent, termMatcher).blocks.filter((b) => b.key !== "prose") : NO_BLOCKS),
    [detailCurrent, termMatcher]
  );
  // A search of the card's own (a hit or a looser mention) means it was opened from a search result.
  const matchOrigin = termOrigin(
    resolvedSearch.fromQueue ? selectedQueueItem?.match_sources : undefined,
    !!cardSearch && !resolvedSearch.fromQueue
  );
  // What the card on screen is shown with. While the next card loads, the one still on screen keeps its own
  // marks and summary line; they belong to that card and are never handed to another.
  const shownTerms = useRef<ShownTerms | null>(null);
  useEffect(() => {
    if (detailCurrent) shownTerms.current = { cardId: detailCurrent.card_id, terms: cardTerms, source: sourceTerms, origin: matchOrigin };
  });
  const keptTerms = !detailCurrent && detail && shownTerms.current?.cardId === detail.card_id ? shownTerms.current : null;
  const viewTerms = detailCurrent ? cardTerms : keptTerms ? keptTerms.terms : null;
  const viewSourceTerms = detailCurrent ? sourceTerms : keptTerms ? keptTerms.source : NO_SOURCE_TERMS;
  const viewOrigin = detailCurrent ? matchOrigin : keptTerms ? keptTerms.origin : "unknown";
  const retryTermMarks = () => setTermMarksNonce((n) => n + 1);
  const drawerTitle = detailCurrent?.card.topic_title || selectedQueueItem?.topic_title || "";
  const drawerPrev = queueActive
    ? queuePrevId
      ? () => onQueueStep(-1)
      : null
    : detailCurrent?.prev_card_id
      ? () => onNavigate(detailCurrent.prev_card_id as string)
      : null;
  const drawerNext = queueActive
    ? queueNextId
      ? () => onQueueStep(1)
      : null
    : detailCurrent?.next_card_id
      ? () => onNavigate(detailCurrent.next_card_id as string)
      : null;

  return (
    <div className="space-y-3">
      {/* Active Cross-Volume Topic Queue Banner */}
      {queue && queueActive && (
        <div
          role="region"
          aria-label="Topic queue"
          className="rounded-2xl border border-[var(--primary)]/40 bg-[var(--primary-soft)] px-4 py-2.5 flex flex-wrap items-center justify-between gap-2.5"
        >
          <div className="flex flex-wrap items-center gap-2 text-xs min-w-0">
            <ListOrdered className="h-4 w-4 text-[var(--primary)] shrink-0" />
            <span className="font-bold text-[var(--primary)] break-words min-w-0">Topic Queue: {queue.title}</span>
            <span
              className="font-mono-num rounded-full bg-[var(--surface)] border border-[var(--border)] px-2.5 py-0.5 text-[11px] font-bold"
              aria-live="polite"
            >
              {queue.index + 1} / {queue.items.length}
            </span>
            <span className="inline-flex items-center gap-1 rounded-full bg-[var(--surface)] border border-[var(--border)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--accent)]">
              <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
              <span className="font-mono-num">
                {queueMastered} / {queue.items.length}
              </span>{" "}
              mastered
            </span>
            {sourceOnlyItem && (
              <button
                type="button"
                onClick={() => setSourceOpen(true)}
                title="This item matched in its verbatim source, not in the card summary. Open the matching passage."
                className="cursor-pointer inline-flex items-center gap-1 rounded-full border border-cyan-500/40 bg-cyan-500/10 px-2.5 py-0.5 text-[11px] font-bold text-cyan-700 dark:text-cyan-300 hover:underline"
              >
                <BookOpen className="h-3 w-3" aria-hidden="true" /> Matched in Verbatim Source: show passage
              </button>
            )}
            <span className="text-[11px] text-[var(--ink-muted)] hidden sm:inline">
              (J / K steps across Vol 1 &amp; Vol 2 matches)
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              disabled={!queuePrevId}
              onClick={() => onQueueStep(-1)}
              className="cursor-pointer inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs font-semibold disabled:opacity-40"
            >
              <ChevronLeft className="h-3.5 w-3.5" /> Prev
            </button>
            <button
              type="button"
              disabled={!queueNextId}
              onClick={() => onQueueStep(1)}
              className="cursor-pointer inline-flex items-center gap-1 rounded-lg bg-[var(--primary)] px-2.5 py-1 text-xs font-semibold text-white disabled:opacity-40"
            >
              Next <ChevronRight className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={onQueuePause}
              title="Browse chapters; the queue keeps its position and can be resumed"
              className="cursor-pointer inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-xs font-semibold text-[var(--ink-muted)] hover:text-[var(--ink)]"
            >
              Pause
            </button>
            {confirmEnd ? (
              <EndQueueConfirm onEnd={onQueueEnd} onKeep={() => setConfirmEnd(false)} />
            ) : (
              <button
                ref={endButtonRef}
                type="button"
                onClick={() => setConfirmEnd(true)}
                title="End the topic queue"
                className="cursor-pointer inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-xs font-semibold text-[var(--ink-muted)] hover:text-[var(--ink)]"
              >
                <X className="h-3.5 w-3.5" /> End
              </button>
            )}
          </div>
        </div>
      )}

      {/* Paused queue: never discarded, always one click away */}
      {queue && !queueActive && (
        <div
          role="region"
          aria-label="Paused topic queue"
          className="rounded-2xl border border-amber-500/40 bg-[var(--amber-soft)] px-4 py-2.5 flex flex-wrap items-center justify-between gap-2.5"
        >
          <div className="flex flex-wrap items-center gap-2 text-xs min-w-0">
            <ListOrdered className="h-4 w-4 text-[var(--amber)] shrink-0" />
            <span className="font-bold text-[var(--ink)] break-words min-w-0">Queue paused: {queue.title}</span>
            <span className="text-[11px] text-[var(--ink-muted)]">
              position kept · {queueMastered} / {queue.items.length} mastered
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={onQueueResume}
              className="cursor-pointer inline-flex items-center gap-1 rounded-lg bg-[var(--primary)] px-2.5 py-1 text-xs font-semibold text-white"
            >
              <Play className="h-3.5 w-3.5" /> Return to queue ({queue.index + 1}/{queue.items.length})
            </button>
            {confirmEnd ? (
              <EndQueueConfirm onEnd={onQueueEnd} onKeep={() => setConfirmEnd(false)} />
            ) : (
              <button
                ref={endButtonRef}
                type="button"
                onClick={() => setConfirmEnd(true)}
                className="cursor-pointer inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-xs font-semibold text-[var(--ink-muted)] hover:text-[var(--ink)]"
              >
                <X className="h-3.5 w-3.5" /> End queue
              </button>
            )}
          </div>
        </div>
      )}

      {/* Earlier queues: every queue replaced by a later one stays resumable, up to the stated limit */}
      {previousQueues.length > 0 && (
        <div
          role="region"
          aria-label="Earlier queues"
          className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] px-4 py-2 space-y-1.5 text-xs"
        >
          {previousQueues.length > 1 && (
            <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
              Earlier queues kept ({previousQueues.length})
              {previousQueues.length >= EARLIER_QUEUE_MAX && (
                <span className="normal-case tracking-normal font-semibold">
                  {" "}
                  · the limit: starting another queue removes the oldest one that has no progress first
                </span>
              )}
            </div>
          )}
          <ul className="space-y-1.5">
            {previousQueues.map((q) => {
              const signature = queueSignature(q);
              return (
                <li key={signature} className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-[var(--ink-muted)] min-w-0 break-words">
                    {previousQueues.length === 1 ? "Earlier queue kept: " : ""}
                    <strong className="text-[var(--ink)]">{q.title}</strong> at{" "}
                    <span className="font-mono-num">
                      {q.index + 1}/{q.items.length}
                    </span>{" "}
                    · <span className="font-mono-num">{queueMasteredCount(q)}</span> mastered
                  </span>
                  <span className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => onResumePreviousQueue(signature)}
                      aria-label={`Resume it: ${q.title}`}
                      className="cursor-pointer rounded-lg border border-[var(--primary)] bg-[var(--surface)] px-2.5 py-1 font-semibold text-[var(--primary)]"
                    >
                      Resume it
                    </button>
                    <button
                      type="button"
                      onClick={() => onDismissPreviousQueue(signature)}
                      aria-label={`Discard earlier queue ${q.title}`}
                      className="cursor-pointer rounded-lg border border-[var(--border)] px-2 py-1 font-semibold text-[var(--ink-muted)] hover:text-[var(--ink)]"
                    >
                      Discard
                    </button>
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {queueNotice && (
        <div
          role="alert"
          className="rounded-2xl border border-amber-500/40 bg-[var(--amber-soft)] px-4 py-2 flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--ink)]"
        >
          <span className="min-w-0 break-words">{queueNotice}</span>
          <button
            type="button"
            onClick={onDismissQueueNotice}
            className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 font-semibold"
          >
            Dismiss
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-[310px_1fr] gap-4 items-start">
        {/* Left Pane: Topic Queue OR Chapter + Topic Selector */}
        <div className="min-w-0 rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-3.5 space-y-3 xl:sticky xl:top-3">
          {queue && queueActive ? (
            <>
              <div className="flex items-center justify-between gap-2">
                <div className="text-xs font-bold uppercase tracking-wider text-[var(--primary)] flex items-center gap-1.5">
                  <ListOrdered className="h-3.5 w-3.5" /> Queue ({queue.items.length})
                </div>
                <button
                  type="button"
                  onClick={onQueuePause}
                  title="The queue keeps its position and can be resumed"
                  className="cursor-pointer py-1 text-[11px] font-semibold text-[var(--ink-muted)] hover:underline"
                >
                  Browse Chapters
                </button>
              </div>
              <div ref={queueListRef} className="relative max-h-[42vh] xl:max-h-[68vh] overflow-y-auto space-y-1.5 pr-1">
                {queue.items.map((it, idx) => {
                  const current = idx === queue.index;
                  return (
                    <button
                      key={`${it.card_id}-${idx}`}
                      type="button"
                      data-queue-current={current ? "true" : undefined}
                      aria-current={current ? "true" : undefined}
                      onClick={() => onQueueJump(idx)}
                      className={`cursor-pointer w-full text-left rounded-xl border p-2.5 transition ${
                        current
                          ? "border-[var(--primary)] bg-[var(--primary-soft)]"
                          : "border-transparent hover:border-[var(--border)] hover:bg-[var(--surface-2)]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold line-clamp-1">
                          {idx + 1}. {it.topic_title}
                        </span>
                        {it.mastered && (
                          <span className="shrink-0" title="Mastered">
                            <CheckCircle2 className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                            <span className="sr-only">Mastered</span>
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-1.5 mt-1 text-[10px] text-[var(--ink-muted)] font-mono-num">
                        <span className={`px-1 rounded border ${tierBadgeClass(it.tier)}`}>T{it.tier}</span>
                        <span>
                          V{it.volume} · {it.chapter_id}
                        </span>
                        {it.is_raw_fallback && <span className="text-cyan-600 dark:text-cyan-400">· Raw</span>}
                        {!it.is_raw_fallback && isSourceOnlyMatch(it) && (
                          <span className="text-cyan-600 dark:text-cyan-400">· In source</span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            </>
          ) : (
            <>
              <div className="flex items-center justify-between gap-2">
                <div className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)] flex items-center gap-1.5">
                  <BookOpen className="h-3.5 w-3.5 text-[var(--primary)]" /> Sutton Chapters
                </div>
                <div className="flex items-center gap-1 text-[11px]">
                  {[null, 1, 2, 3].map((t) => (
                    <button
                      key={String(t)}
                      type="button"
                      aria-pressed={tierFilter === t}
                      onClick={() => setTierFilter(t)}
                      className={`cursor-pointer rounded-lg px-2 py-0.5 font-semibold border transition ${
                        tierFilter === t
                          ? "bg-[var(--primary)] text-white border-[var(--primary)]"
                          : "border-[var(--border)] text-[var(--ink-muted)] hover:text-[var(--ink)]"
                      }`}
                    >
                      {t ? `T${t}` : "All"}
                    </button>
                  ))}
                </div>
              </div>

              {chaptersError ? (
                <ErrorNotice compact message={chaptersError} onRetry={() => setChaptersNonce((n) => n + 1)} />
              ) : (
                <select
                  aria-label="Select Sutton Chapter"
                  value={activeChapterId}
                  onChange={(e) => chooseChapter(e.target.value)}
                  className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-xs font-semibold outline-none focus:ring-2 focus:ring-[var(--primary)]"
                >
                  {!activeChapterId && <option value="">Loading chapters...</option>}
                  {filteredChapters.map((c) => {
                    const totalPkts = c.packet_count || c.card_count;
                    const rawCount = Math.max(0, totalPkts - c.card_count);
                    const countLabel =
                      c.card_count > 0 && rawCount > 0
                        ? `${c.card_count} cards + ${rawCount} raw`
                        : c.card_count > 0
                          ? `${c.card_count} cards`
                          : `${totalPkts} verbatim`;
                    return (
                      <option key={c.chapter_id} value={c.chapter_id}>
                        {c.chapter_id}: {c.title} ({countLabel})
                      </option>
                    );
                  })}
                </select>
              )}

              {(activeChapterId === "V2_Ch91" || activeChapterId === "V2_Ch92") && (
                <div>
                  <label
                    className={`flex items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs ${
                      dedupRedundant === 0 ? "opacity-60" : "cursor-pointer"
                    }`}
                  >
                    <span className="flex items-center gap-1.5 font-medium">
                      <Filter className="h-3.5 w-3.5 text-[var(--primary)]" /> Deduplicate vs Vol 1
                    </span>
                    <input
                      type="checkbox"
                      checked={dedup}
                      disabled={dedupRedundant === 0}
                      onChange={(e) => {
                        dedupTouched.current = true;
                        setDedup(e.target.checked);
                      }}
                      className="accent-[var(--primary)]"
                    />
                  </label>
                  {dedupRedundant !== null && (
                    <p className="mt-1 px-1 text-[11px] text-[var(--ink-muted)]" role="status">
                      {dedupRedundant === 0
                        ? "Nothing to hide here: every card in this chapter adds emergency content beyond Vol 1."
                        : dedup
                          ? `Hiding ${dedupRedundant} overview card${dedupRedundant === 1 ? "" : "s"} that repeat Vol 1.`
                          : `${dedupRedundant} overview card${dedupRedundant === 1 ? "" : "s"} that repeat Vol 1 are shown.`}
                    </p>
                  )}
                </div>
              )}

              <div className="max-h-[42vh] xl:max-h-[65vh] overflow-y-auto space-y-1.5 pr-1">
                {chapterError ? (
                  <ErrorNotice compact message={chapterError} onRetry={() => setChapterNonce((n) => n + 1)} />
                ) : !chapterListReady ? (
                  <div className="rounded-xl border border-dashed border-[var(--border)] p-4 text-center text-xs text-[var(--ink-muted)]" role="status">
                    {activeChapterId ? `Loading ${activeChapterId}...` : "Loading chapters..."}
                  </div>
                ) : chapterCards.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-[var(--border)] p-4 text-center text-xs text-[var(--ink-muted)]">
                    No packets found for this chapter.
                  </div>
                ) : (
                  chapterCards.map((c) => {
                    const current = selectedCardId === c.card_id;
                    return (
                      <button
                        key={c.card_id}
                        type="button"
                        aria-current={current ? "true" : undefined}
                        onClick={() => onNavigate(c.card_id)}
                        className={`cursor-pointer w-full text-left rounded-xl border p-2.5 transition ${
                          current
                            ? "border-[var(--primary)] bg-[var(--primary-soft)]"
                            : "border-transparent hover:border-[var(--border)] hover:bg-[var(--surface-2)]"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold line-clamp-1">{c.topic_title}</span>
                          {c.mastered && (
                            <span className="shrink-0" title="Mastered">
                              <CheckCircle2 className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                              <span className="sr-only">Mastered</span>
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-1.5 mt-1 text-[10px] text-[var(--ink-muted)] font-mono-num">
                          <span className={`px-1 rounded border ${tierBadgeClass(c.tier)}`}>T{c.tier}</span>
                          <span>{c.word_count_study}w</span>
                          {c.is_raw_fallback && <span className="text-cyan-600 dark:text-cyan-400">· Verbatim</span>}
                          {c.has_tables && <span>· Table</span>}
                          {c.has_figures && <span>· Fig</span>}
                          {c.has_flowcharts && <span>· Flow</span>}
                        </div>
                      </button>
                    );
                  })
                )}
              </div>
            </>
          )}
        </div>

        {/* Main Reader Pane */}
        <div className="min-w-0 space-y-3">
          {refreshError && (
            <ErrorNotice
              compact
              message={`This card could not be refreshed, so recent changes made elsewhere may be missing: ${refreshError}`}
              onRetry={() => setRefreshNonce((n) => n + 1)}
            />
          )}
          {detailError ? (
            <ErrorNotice
              message={`${selectedCardId || "This card"} could not be loaded: ${detailError}`}
              onRetry={() => setDetailNonce((n) => n + 1)}
            />
          ) : effectiveDetail ? (
            <div
              ref={cardWrapRef}
              inert={detailStale}
              aria-busy={detailStale}
              className={detailStale ? "opacity-50 transition-opacity" : undefined}
            >
              {detailStale && (
                <p className="sr-only" role="status">
                  Loading {selectedCardId}...
                </p>
              )}
              <StrictCardView
                detail={effectiveDetail}
                detailVersion={detailVersion}
                actionError={actionError}
                onLocalEdit={() => {
                  localEdits.current += 1;
                }}
                onOpenSources={() => setSourceOpen(true)}
                onNavigateCard={navigateFromCard}
                onToggleProgress={handleProgress}
                notesOpen={notesOpen}
                onNotesOpenChange={setNotesOpen}
                terms={viewTerms}
                onRetryTerms={retryTermMarks}
                focusMatchNonce={focusMatchNonce}
                sourceTerms={viewSourceTerms}
                onRetrySourceTerms={() => setSourcesNonce((n) => n + 1)}
                matchOrigin={viewOrigin}
                showTermsNonce={showTermsNonce}
                onHighlightsChanged={(cardId, highlights) => setLiveHighlights({ cardId, highlights })}
              />
            </div>
          ) : selectedCardId ? (
            <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-10 text-center text-xs text-[var(--ink-muted)]" role="status">
              Loading {selectedCardId}...
            </div>
          ) : (
            <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-10 text-center space-y-2">
              <Sparkles className="h-6 w-6 text-[var(--primary)] mx-auto" />
              <div className="text-sm font-bold">Select a Verified Sutton Card</div>
              <p className="text-xs text-[var(--ink-muted)]">
                Keyboard shortcuts: <kbd className="px-1.5 py-0.5 rounded bg-[var(--surface-2)] font-mono-num">J</kbd> /{" "}
                <kbd className="px-1.5 py-0.5 rounded bg-[var(--surface-2)] font-mono-num">K</kbd> next/prev topic ·{" "}
                <kbd className="px-1.5 py-0.5 rounded bg-[var(--surface-2)] font-mono-num">S</kbd> open source ·{" "}
                <kbd className="px-1.5 py-0.5 rounded bg-[var(--surface-2)] font-mono-num">N</kbd> notes &amp; highlights
              </p>
            </div>
          )}
        </div>

        <SourceDrawer
          open={sourceOpen}
          onClose={() => setSourceOpen(false)}
          cardId={selectedCardId}
          cardTitle={drawerTitle}
          loading={sourceOpen && !sourcesCurrent && !sourcesErrorNow}
          error={sourcesErrorNow}
          onRetry={() => setSourcesNonce((n) => n + 1)}
          chunks={sourcesCurrent?.chunks || NO_CHUNKS}
          provenanceBullets={drawerBullets}
          terms={cardTerms}
          onRetryTerms={retryTermMarks}
          cardTermBlocks={cardTermBlocks}
          onShowInCard={() => {
            setSourceOpen(false);
            setShowTermsNonce((n) => n + 1);
          }}
          userHighlights={
            liveHighlights && liveHighlights.cardId === selectedCardId
              ? liveHighlights.highlights
              : detailCurrent?.highlights || NO_HIGHLIGHTS
          }
          position={queueActive ? { index: queue.index, total: queue.items.length } : null}
          onPrev={drawerPrev}
          onNext={drawerNext}
        />
      </div>
    </div>
  );
});
