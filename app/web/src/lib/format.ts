/** Pure naming and list helpers (no imports, so they can be unit-tested directly with node). */

export const STUDY_SET_NAME_MAX = 80;

export interface ScopeParts {
  query: string;
  volume?: string | number | null;
  tier?: string | number | null;
  chapterId?: string | null;
  exact?: boolean;
}

/** Human label for a search scope including its active filters, e.g. "HRCT - Vol 1 - T1". */
export function scopeLabel(parts: ScopeParts): string {
  const out: string[] = [];
  const q = (parts.query || "").trim();
  if (q) out.push(q);
  if (parts.volume) out.push(`Vol ${parts.volume}`);
  if (parts.tier) out.push(`T${parts.tier}`);
  if (parts.chapterId) out.push(parts.chapterId);
  if (parts.exact) out.push("Exact");
  return out.join(" - ");
}

export function clampText(text: string, max: number): string {
  const clean = text.trim();
  return clean.length > max ? clean.slice(0, max).trim() : clean;
}

export function slugify(label: string): string {
  return label
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

/** Download name for a dossier export: sutton-<slug>-dossier.md */
export function dossierFileName(label: string): string {
  const slug = slugify(label).slice(0, 48).replace(/-+$/g, "") || "topic";
  return `sutton-${slug}-dossier.md`;
}

/** Append a page to a loaded list, dropping rows that are already present. */
export function mergeById<T>(prev: T[], incoming: T[], idOf: (item: T) => string): { items: T[]; added: number } {
  const seen = new Set(prev.map(idOf));
  const fresh: T[] = [];
  for (const item of incoming) {
    const id = idOf(item);
    if (seen.has(id)) continue;
    seen.add(id);
    fresh.push(item);
  }
  return { items: fresh.length > 0 ? [...prev, ...fresh] : prev, added: fresh.length };
}

/** Re-insert an item `gap` positions after `index` (clamped to the end of the list). */
export function insertAhead<T>(list: T[], index: number, item: T, gap = 3): T[] {
  const copy = [...list];
  copy.splice(Math.min(copy.length, index + gap + 1), 0, item);
  return copy;
}

export interface PagedList<T> {
  items: T[];
  /** The count for the whole list: the server's own, or a higher one that was known beforehand. */
  total: number;
  /** False when the list stopped short of that count: it must then be shown as "n of N". */
  complete: boolean;
}

/**
 * Load a whole server list page by page, from the first row up to the server's own total.
 * Rows the caller already has (`start`, e.g. a preview) keep their place and are never duplicated.
 * A failed page rejects; an empty page before the total ends the loop with `complete: false`.
 */
export async function loadAllPages<T>(opts: {
  start: readonly T[];
  /** A count for the whole list that is already known (e.g. sent with the preview). Below it the list is incomplete. */
  knownTotal?: number;
  pageSize: number;
  fetchPage: (offset: number, limit: number) => Promise<{ items: T[]; total: number }>;
  idOf: (item: T) => string;
  onProgress?: (items: T[], total: number) => void;
}): Promise<PagedList<T>> {
  const known = typeof opts.knownTotal === "number" && opts.knownTotal > 0 ? opts.knownTotal : 0;
  let items: T[] = [...opts.start];
  let serverTotal = 0;
  let offset = 0;
  // The page cap only guards against a server whose total keeps growing; real lists end far earlier.
  for (let page = 0; page < 1000; page += 1) {
    const res = await opts.fetchPage(offset, opts.pageSize);
    const rows = res.items || [];
    serverTotal = typeof res.total === "number" && res.total > 0 ? res.total : Math.max(serverTotal, offset + rows.length);
    items = mergeById(items, rows, opts.idOf).items;
    offset += rows.length;
    opts.onProgress?.(items, Math.max(serverTotal, known));
    if (rows.length === 0 || offset >= serverTotal) break;
  }
  const total = Math.max(serverTotal, known);
  return { items, total, complete: items.length >= total };
}

/** Alt text for an image inside a verbatim table cell: which table it is in, and which row and column. */
export function tableCellImageAlt(p: {
  caption: string;
  cellText?: string;
  rowLabel?: string;
  columnLabel?: string;
  row: number;
  column: number;
  /** Position among the images of the same cell, when there are several. */
  index?: number;
  count?: number;
}): string {
  const where = [p.rowLabel, p.columnLabel]
    .map((s) => (s || "").trim())
    .filter(Boolean)
    .join(", ");
  const what = (p.cellText || "").trim() || where || `row ${p.row + 1}, column ${p.column + 1}`;
  const nth = p.count && p.count > 1 ? ` (image ${(p.index || 0) + 1} of ${p.count})` : "";
  return `Image in ${p.caption.trim() || "table"}: ${what.length > 160 ? `${what.slice(0, 157)}...` : what}${nth}`;
}

/**
 * Whole calendar days from today to the exam date, by the reader's own clock (the server counts in UTC, which is a
 * day off for part of every day in Pakistan). Falls back to the server's figure if the date cannot be read.
 */
export function daysToExam(examDate: string | null | undefined, serverValue: number | null, now: Date = new Date()): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(examDate || "");
  if (!m) return serverValue;
  const exam = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.round((exam - today) / 86_400_000);
}

export function pluralize(count: number, singular: string, plural?: string): string {
  return `${count} ${count === 1 ? singular : plural || `${singular}s`}`;
}

export interface CheckedCardList<C> {
  /** Every card once, in the server's order. */
  cards: C[];
  /** How many cards the server counted for the whole list. */
  total: number;
  /** How many entities these cards belong to (0 when the server did not say). */
  entityTotal: number;
  /** False when the answer holds fewer cards than the server counted, or no card list: nothing may be built from it. */
  complete: boolean;
}

/** The answer of GET /api/correlator/cards, checked before a queue is built from it. */
export function checkedCardList<C extends { card_id: string }>(
  res: { cards?: readonly C[] | null; total?: unknown; entity_total?: unknown } | null | undefined
): CheckedCardList<C> {
  const listed = res && Array.isArray(res.cards) ? res.cards : null;
  const cards = mergeById<C>([], listed ? [...listed] : [], (c) => c.card_id).items;
  const total = Math.max(countOf(res?.total), cards.length);
  return { cards, total, entityTotal: countOf(res?.entity_total), complete: !!listed && cards.length >= total };
}

/**
 * The count printed next to the invite list. When the server holds more invites than it sent, both numbers are
 * given, so the count never stops silently at the page size. `total` is null for a server that sends no total.
 */
export function inviteCountLabel(shown: number, loaded: number, total: number | null): string {
  if (total !== null && total > loaded) {
    const all = `showing the ${loaded} most recent of ${total}`;
    return shown < loaded ? `${all}; first ${shown} listed` : all;
  }
  if (total === null && loaded >= 100) return shown < loaded ? `showing ${shown} of the latest ${loaded}` : `latest ${loaded}`;
  return shown < loaded ? `showing ${shown} of ${loaded}` : String(loaded);
}

export interface LooseGroups<T> {
  /** Words within one clause. */
  nearby: T[];
  /** Words in the same passage but further apart. */
  apart: T[];
  /** Only an acronym of the term, in a chapter that defines that acronym as something else. */
  otherSense: T[];
  /** A closeness this client does not know: kept in a group of its own, never dropped. */
  other: T[];
  nearbyTotal: number;
  apartTotal: number;
  otherSenseTotal: number;
  otherTotal: number;
  total: number;
  /** Counted by the server but missing from the list; above zero the list must not be shown as complete. */
  unlisted: number;
}

function countOf(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
}

/**
 * Split looser mentions into their groups, keeping the server order inside each. Every row lands in exactly one
 * group. A group's total is the server's count for that kind, or the rows listed when that is more (a missing or
 * stale count never hides a row).
 */
export function groupLooseMatches<T extends { closeness?: string }>(
  matches: readonly T[] | null | undefined,
  summary?: { nearby?: number; apart?: number; other_sense?: number } | null
): LooseGroups<T> {
  const counts = (summary || {}) as Record<string, unknown>;
  const nearby: T[] = [];
  const apart: T[] = [];
  const otherSense: T[] = [];
  const other: T[] = [];
  const otherKinds = new Map<string, number>();
  for (const m of matches || []) {
    if (m.closeness === "nearby") nearby.push(m);
    else if (m.closeness === "apart") apart.push(m);
    else if (m.closeness === "other_sense") otherSense.push(m);
    else {
      other.push(m);
      const kind = m.closeness || "";
      otherKinds.set(kind, (otherKinds.get(kind) || 0) + 1);
    }
  }
  const nearbyTotal = Math.max(nearby.length, countOf(counts.nearby));
  const apartTotal = Math.max(apart.length, countOf(counts.apart));
  const otherSenseTotal = Math.max(otherSense.length, countOf(counts.other_sense));
  let otherTotal = 0;
  for (const [kind, rows] of otherKinds) otherTotal += Math.max(rows, kind && kind !== "term" ? countOf(counts[kind]) : 0);
  const total = nearbyTotal + apartTotal + otherSenseTotal + otherTotal;
  const listed = nearby.length + apart.length + otherSense.length + other.length;
  return { nearby, apart, otherSense, other, nearbyTotal, apartTotal, otherSenseTotal, otherTotal, total, unlisted: total - listed };
}
