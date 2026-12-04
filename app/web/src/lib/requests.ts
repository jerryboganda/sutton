/** Pure request builders shared by the views (type-only imports, so they can be unit-tested directly with node). */

import type { CardSearch } from "./types";

export interface SearchFilters {
  query: string;
  exact: boolean;
  /** "" = both volumes, otherwise "1" | "2". */
  volume: string;
  /** "" = all tiers, otherwise "1" | "2" | "3". */
  tier: string;
  chapterId: string;
  sort: "relevance" | "book_order";
}

export interface SearchPaging {
  scope?: string;
  offset?: number;
  /** 0 = everything from the offset. */
  limit?: number;
}

export function searchSignature(f: SearchFilters): string {
  return JSON.stringify([f.query.trim(), f.exact, f.volume, f.tier, f.chapterId, f.sort]);
}

export function buildSearchParams(f: SearchFilters, paging: SearchPaging = {}): URLSearchParams {
  const p = new URLSearchParams({ q: f.query.trim(), exact: String(f.exact), sort: f.sort });
  if (f.volume) p.set("volume", f.volume);
  if (f.tier) p.set("tier", f.tier);
  if (f.chapterId) p.set("chapter_id", f.chapterId);
  if (paging.scope) p.set("scope", paging.scope);
  if (paging.limit !== undefined) p.set("limit", String(paging.limit));
  if (paging.offset !== undefined) p.set("offset", String(paging.offset));
  return p;
}

/**
 * GET /api/cards/{id}/term-marks: where one search is printed in one study item. All three parameters are always
 * explicit, so the path also identifies the request: an answer is only used for the path it was asked with.
 */
export function termMarksPath(cardId: string, search: CardSearch): string {
  const p = new URLSearchParams({ q: search.query.trim(), exact: String(search.exact), loose: String(search.loose) });
  return `/api/cards/${encodeURIComponent(cardId)}/term-marks?${p.toString()}`;
}

export interface DossierScope {
  q?: string;
  exact?: boolean;
  studySetId?: number;
  volume?: string;
  tier?: string;
  chapterId?: string;
}

export function buildDossierUrl(scope: DossierScope, format: "md" | "html"): string {
  const p = new URLSearchParams();
  if (scope.studySetId !== undefined) p.set("study_set_id", String(scope.studySetId));
  if (scope.q && scope.q.trim()) p.set("q", scope.q.trim());
  if (scope.exact) p.set("exact", "true");
  if (scope.volume) p.set("volume", scope.volume);
  if (scope.tier) p.set("tier", scope.tier);
  if (scope.chapterId) p.set("chapter_id", scope.chapterId);
  p.set("format", format);
  return `/api/topic-dossier/export?${p.toString()}`;
}

export interface RevisionFilters {
  tier: number | null;
  volume: number | null;
  chapterId: string;
  query: string;
  exact: boolean;
  studySetId: string;
  folderId: string;
  bookmarkedOnly: boolean;
}

/** Topic filters are the ones the server resolves into a matched study-item pool (pool_meta). */
export function hasTopicFilter(f: RevisionFilters): boolean {
  return !!(f.query.trim() || f.studySetId || f.folderId || f.bookmarkedOnly);
}

export function hasAnyRevisionFilter(f: RevisionFilters): boolean {
  return hasTopicFilter(f) || !!(f.chapterId || f.volume || f.tier);
}

/** The FSRS deck's filters: the shared revision filters plus "only the flashcards I saved for later". */
export interface FsrsFilters extends RevisionFilters {
  savedOnly: boolean;
}

export function hasAnyFsrsFilter(f: FsrsFilters): boolean {
  return hasAnyRevisionFilter(f) || !!f.savedOnly;
}

export function buildFsrsParams(f: FsrsFilters, limit: number): URLSearchParams {
  const p = new URLSearchParams({ limit: String(limit) });
  if (f.savedOnly) p.set("saved_only", "true");
  if (f.tier) p.set("tier", String(f.tier));
  if (f.volume) p.set("volume", String(f.volume));
  if (f.chapterId) p.set("chapter_id", f.chapterId);
  if (f.query.trim()) p.set("q", f.query.trim());
  if (f.exact) p.set("exact", "true");
  if (f.studySetId) p.set("study_set_id", f.studySetId);
  if (f.folderId) p.set("folder_id", f.folderId);
  if (f.bookmarkedOnly) p.set("bookmarked_only", "true");
  return p;
}

/** One key per FSRS deck: its filters and its mode. While the key is the same, it is the same deck. */
export function fsrsScopeKey(f: FsrsFilters, cram: boolean): string {
  return JSON.stringify([f.tier || null, f.volume || null, f.chapterId, f.query.trim(), f.exact, f.studySetId, f.folderId, f.bookmarkedOnly, !!f.savedOnly, cram]);
}

/** Where a flashcard lands after "Never": the deck without it, and where the card sat (for Undo). */
export function removeFromDeck<T>(deck: readonly T[], index: number): { deck: T[]; index: number } {
  const next = deck.filter((_, i) => i !== index);
  return { deck: next, index: Math.min(index, next.length) };
}

/** Puts a flashcard back where it was (clamped to the deck), as Undo of "Never" does. */
export function restoreToDeck<T>(deck: readonly T[], index: number, card: T): { deck: T[]; index: number } {
  const at = Math.max(0, Math.min(index, deck.length));
  return { deck: [...deck.slice(0, at), card, ...deck.slice(at)], index: at };
}

/**
 * Whether the FSRS deck is asked for again when its tab is shown again. "Due & New" always shows the server's
 * current due list. A cram session is the user's own work (position, re-queued misses, summary): it is loaded
 * again only when it holds no card. A change of scope reloads by itself, through the scope key.
 */
export function reloadsFsrsOnRevisit(s: { cramMode: boolean; deckSize: number; loading: boolean }): boolean {
  return !s.loading && (!s.cramMode || s.deckSize === 0);
}

export interface ToacsFilters extends RevisionFilters {
  imagesOnly: boolean;
}

export interface ToacsNextBody {
  images_only: boolean;
  exclude_ids: string[];
  tier?: number;
  volume?: number;
  chapter_id?: string;
  q?: string;
  exact?: boolean;
  study_set_id?: number;
  folder_id?: number;
  bookmarked_only?: boolean;
  exclude_card_id?: string;
}

/**
 * Body for POST /api/toacs/next.
 * images_only is always explicit so the server never guesses; on a coverage reset neither the seen list
 * nor the previous case is sent, otherwise the counter would start at 2.
 */
export function buildToacsNextBody(
  f: ToacsFilters,
  coverage: { seenIds: string[]; currentCardId: string | null; reset: boolean }
): ToacsNextBody {
  const body: ToacsNextBody = {
    images_only: f.imagesOnly,
    exclude_ids: coverage.reset ? [] : [...coverage.seenIds],
  };
  if (f.tier) body.tier = f.tier;
  if (f.volume) body.volume = f.volume;
  if (f.chapterId) body.chapter_id = f.chapterId;
  if (f.query.trim()) {
    body.q = f.query.trim();
    body.exact = f.exact;
  }
  if (f.studySetId) body.study_set_id = Number(f.studySetId);
  if (f.folderId) body.folder_id = Number(f.folderId);
  if (f.bookmarkedOnly) body.bookmarked_only = true;
  if (!coverage.reset && coverage.currentCardId) body.exclude_card_id = coverage.currentCardId;
  return body;
}
