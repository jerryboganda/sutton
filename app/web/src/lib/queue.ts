import type { CardSearch, ProgressFlags, TopicQueueItem, TopicQueueState } from "./types";

/** Pure topic-queue state transitions and session persistence (type-only imports: testable with node). */

export const QUEUE_STORAGE_KEY = "sutton.topicQueue.v1";

/** "V1_Ch18_P009" -> "V1_Ch18". Compare chapter ids exactly; a prefix test would confuse V1_Ch1 with V1_Ch10. */
export function chapterIdOf(cardId: string): string {
  const i = cardId.lastIndexOf("_P");
  return i > 0 ? cardId.slice(0, i) : cardId;
}

/** A chapter was chosen for browsing while `selected` was the open card. */
export interface FirstCardIntent {
  chapterId: string;
  selected: string | null;
}

/**
 * Whether a chapter list that just arrived should open its first card: only for the chapter that was chosen,
 * only if no other card was opened since, and never under a running queue.
 */
export function wantsFirstCard(
  intent: FirstCardIntent | null,
  chapterId: string,
  selectedNow: string | null,
  queueActive: boolean,
  cardCount: number
): boolean {
  return !!intent && intent.chapterId === chapterId && intent.selected === selectedNow && !queueActive && cardCount > 0;
}

/** Matched through the verbatim source prose and not through the synthesized card text. */
export function isSourceOnlyMatch(item: { match_sources?: string[] }): boolean {
  const sources = item.match_sources || [];
  return sources.includes("source_prose") && !sources.includes("card");
}

/** Why an item is in front of the user together with a search. */
export type TermOrigin = "search" | "sibling" | "entity" | "unknown";

/**
 * How an item came to be shown with a search, from the match sources it carries. When the search is printed
 * nowhere in it and the server names nothing it matched, a sibling of a matched chapter and a card of a linked
 * Correlator entity are said to be in the queue for that reason. A search match ("search") and an item of a
 * saved set, which carries no such information ("unknown"), get no further explanation.
 */
export function termOrigin(matchSources: readonly string[] | null | undefined, openedFromHit: boolean): TermOrigin {
  const sources = matchSources || [];
  if (sources.some((s) => s !== "related_chapter" && s !== "correlator_entity")) return "search";
  if (sources.includes("related_chapter")) return "sibling";
  if (sources.includes("correlator_entity")) return "entity";
  return openedFromHit ? "search" : "unknown";
}

export type MatchIntentStep = "idle" | "void" | "wait" | "show";

/**
 * What to do with a pending "show the match" request. It waits while its card is loading or has failed to load
 * (so a Retry of that card still honours it), and while `marksPending`: the marks it scrolls to are not on
 * screen yet. It is void as soon as another card is selected, so it can never fire on a later visit.
 */
export function matchIntentStep(
  intent: { cardId: string; nonce: number } | null,
  handledNonce: number,
  selectedCardId: string | null,
  shownCardId: string | null,
  marksPending = false
): MatchIntentStep {
  if (!intent || intent.nonce === handledNonce) return "idle";
  if (selectedCardId !== intent.cardId) return "void";
  return shownCardId === intent.cardId && !marksPending ? "show" : "wait";
}

/**
 * The search the open card is shown with, or null when none is known (a card from the chapter list, a queue
 * without a query). A card opened from a hit keeps its own search even when it also belongs to the queue: a
 * looser mention is asked for with `loose`, which the queue's search never is. A query longer than the search
 * accepts (`maxQueryLength`) was never a search and is not one here either.
 */
export function resolveCardSearch(
  cardId: string | null,
  context: ({ cardId: string } & CardSearch) | null,
  queue: TopicQueueState | null,
  inQueue: boolean,
  maxQueryLength = Number.POSITIVE_INFINITY
): { search: CardSearch | null; fromQueue: boolean } {
  const usable = (raw: string | undefined) => {
    const query = (raw || "").trim();
    return query.length <= maxQueryLength ? query : "";
  };
  if (cardId && context && context.cardId === cardId) {
    const query = usable(context.query);
    if (query) return { search: { query, exact: context.exact, loose: context.loose }, fromQueue: false };
  }
  if (cardId && queue && inQueue) {
    const query = usable(queue.query);
    if (query) return { search: { query, exact: !!queue.exact, loose: false }, fromQueue: true };
  }
  return { search: null, fromQueue: false };
}

export function queueSignature(queue: TopicQueueState): string {
  return `${queue.studySetId ?? ""}|${queue.query ?? ""}|${queue.title}`;
}

export function queueMasteredCount(queue: TopicQueueState): number {
  let n = 0;
  for (const it of queue.items) if (it.mastered) n += 1;
  return n;
}

/**
 * Items for a queue that is about to start: the flags the server sent with the list, corrected by every change
 * made since that list was fetched. Returns the same array when nothing differs.
 */
export function withProgressOverrides(items: TopicQueueItem[], overrides: Record<string, ProgressFlags>): TopicQueueItem[] {
  let changed = false;
  const next = items.map((it) => {
    const o = overrides[it.card_id];
    if (!o || (!!it.mastered === o.mastered && !!it.bookmarked === o.bookmarked)) return it;
    changed = true;
    return { ...it, mastered: o.mastered, bookmarked: o.bookmarked };
  });
  return changed ? next : items;
}

/** How many replaced queues stay resumable. */
export const EARLIER_QUEUE_MAX = 5;

/** A queue whose position would be lost if it were dropped. */
export function hasQueueProgress(queue: TopicQueueState): boolean {
  return queue.index > 0;
}

/**
 * Put a replaced queue on top of the earlier queues (most recent first). An older entry of the same queue is
 * replaced. Over the limit the oldest queue without progress goes, else the oldest one; it is returned as
 * `dropped` so the caller can say so.
 */
export function pushEarlierQueue(
  stack: readonly TopicQueueState[],
  queue: TopicQueueState,
  max: number = EARLIER_QUEUE_MAX
): { stack: TopicQueueState[]; dropped: TopicQueueState | null } {
  const sig = queueSignature(queue);
  const next = [queue, ...stack.filter((q) => queueSignature(q) !== sig)];
  if (next.length <= max) return { stack: next, dropped: null };
  let victim = next.length - 1;
  for (let i = next.length - 1; i >= 1; i -= 1) {
    if (!hasQueueProgress(next[i])) {
      victim = i;
      break;
    }
  }
  const dropped = next[victim];
  next.splice(victim, 1);
  return { stack: next, dropped };
}

/**
 * A card was opened from outside the queue controls.
 * Member of a running queue: jump to it. Not a member: pause the queue, position intact.
 */
export function resolveCardOpen(queue: TopicQueueState | null, cardId: string): TopicQueueState | null {
  if (!queue || queue.paused) return queue;
  const idx = queue.items.findIndex((x) => x.card_id === cardId);
  if (idx === -1) return { ...queue, paused: true };
  return idx === queue.index ? queue : { ...queue, index: idx };
}

export function stepQueueState(queue: TopicQueueState | null, delta: number): TopicQueueState | null {
  if (!queue || queue.paused) return null;
  const next = queue.index + delta;
  if (next < 0 || next >= queue.items.length) return null;
  return { ...queue, index: next };
}

/** Update one item's progress flags without touching the position. Returns the same object when nothing changes. */
export function patchQueueItem<Q extends TopicQueueState | null>(queue: Q, cardId: string, patch: Partial<ProgressFlags>): Q {
  if (!queue) return queue;
  let changed = false;
  const items = queue.items.map((it) => {
    if (it.card_id !== cardId) return it;
    const mastered = patch.mastered ?? it.mastered;
    const bookmarked = patch.bookmarked ?? it.bookmarked;
    if (mastered === it.mastered && bookmarked === it.bookmarked) return it;
    changed = true;
    return { ...it, mastered, bookmarked };
  });
  return changed ? ({ ...queue, items } as Q) : queue;
}

export interface StoredSession {
  userId: number;
  selectedCardId: string | null;
  queue: TopicQueueState | null;
  /** Replaced queues that can still be resumed, most recent first. */
  previousQueues: TopicQueueState[];
}

function compactItem(it: TopicQueueItem): TopicQueueItem {
  const out: TopicQueueItem = {
    card_id: it.card_id,
    chapter_id: it.chapter_id,
    volume: it.volume,
    tier: it.tier,
    topic_title: it.topic_title,
  };
  if (it.is_raw_fallback) out.is_raw_fallback = true;
  if (it.mastered) out.mastered = true;
  if (it.bookmarked) out.bookmarked = true;
  if (it.match_sources && it.match_sources.length > 0) out.match_sources = it.match_sources;
  return out;
}

function compactQueue(queue: TopicQueueState | null): TopicQueueState | null {
  if (!queue) return null;
  return { ...queue, items: queue.items.map(compactItem) };
}

/** Snippets and chapter titles are dropped: the reader does not need them and large queues must fit in sessionStorage. */
export function serializeSession(session: StoredSession): string {
  return JSON.stringify({
    userId: session.userId,
    selectedCardId: session.selectedCardId,
    queue: compactQueue(session.queue),
    previousQueues: session.previousQueues.map(compactQueue),
  });
}

function sanitizeItem(raw: unknown): TopicQueueItem | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  if (typeof r.card_id !== "string" || !r.card_id) return null;
  if (typeof r.topic_title !== "string") return null;
  const item: TopicQueueItem = {
    card_id: r.card_id,
    chapter_id: typeof r.chapter_id === "string" && r.chapter_id ? r.chapter_id : chapterIdOf(r.card_id),
    volume: typeof r.volume === "number" ? r.volume : 0,
    tier: typeof r.tier === "number" ? r.tier : 0,
    topic_title: r.topic_title,
  };
  if (r.is_raw_fallback === true) item.is_raw_fallback = true;
  if (r.mastered === true) item.mastered = true;
  if (r.bookmarked === true) item.bookmarked = true;
  if (Array.isArray(r.match_sources)) item.match_sources = r.match_sources.filter((x): x is string => typeof x === "string");
  return item;
}

function sanitizeQueue(raw: unknown): TopicQueueState | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  if (typeof r.title !== "string" || !Array.isArray(r.items)) return null;
  const items: TopicQueueItem[] = [];
  for (const entry of r.items) {
    const item = sanitizeItem(entry);
    if (!item) return null;
    items.push(item);
  }
  if (items.length === 0) return null;
  const rawIndex = typeof r.index === "number" && Number.isInteger(r.index) ? r.index : 0;
  const queue: TopicQueueState = {
    title: r.title,
    items,
    index: rawIndex >= 0 && rawIndex < items.length ? rawIndex : 0,
  };
  if (typeof r.query === "string" && r.query) queue.query = r.query;
  if (r.exact === true) queue.exact = true;
  if (typeof r.studySetId === "number") queue.studySetId = r.studySetId;
  if (r.paused === true) queue.paused = true;
  return queue;
}

/** Returns null for anything that is not a well-formed session of this user. */
export function parseStoredSession(raw: string | null | undefined, userId: number): StoredSession | null {
  if (!raw) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object") return null;
  const r = parsed as Record<string, unknown>;
  if (r.userId !== userId) return null;
  // Snapshots written before the stack existed hold a single `previousQueue`.
  const storedEarlier: unknown[] = Array.isArray(r.previousQueues) ? r.previousQueues : r.previousQueue ? [r.previousQueue] : [];
  const previousQueues: TopicQueueState[] = [];
  for (const entry of storedEarlier) {
    const queue = sanitizeQueue(entry);
    if (queue && previousQueues.length < EARLIER_QUEUE_MAX) previousQueues.push(queue);
  }
  return {
    userId,
    selectedCardId: typeof r.selectedCardId === "string" && r.selectedCardId ? r.selectedCardId : null,
    queue: sanitizeQueue(r.queue),
    previousQueues,
  };
}
