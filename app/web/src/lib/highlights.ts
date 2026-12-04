import type {
  CardDetailResponse,
  HighlightColor,
  ProvenanceBullet,
  SourceChunk,
  TermMarksResponse,
  UnprintedMatch,
  UserHighlight,
} from "./types";

export const HL_COLORS: Record<
  HighlightColor,
  { label: string; hint: string; markClass: string; badgeClass: string; swatchBg: string }
> = {
  amber: {
    label: "Core Pearl",
    hint: "High-Yield Exam Fact",
    markClass: "bg-amber-300/55 dark:bg-amber-500/35 text-[var(--ink)] border-b-2 border-amber-500",
    badgeClass: "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/35",
    swatchBg: "bg-amber-400",
  },
  cyan: {
    label: "Cutoff / Physics",
    hint: "Thresholds & Measurements",
    markClass: "bg-cyan-300/50 dark:bg-cyan-500/30 text-[var(--ink)] border-b-2 border-cyan-500",
    badgeClass: "bg-cyan-500/15 text-cyan-700 dark:text-cyan-300 border-cyan-500/35",
    swatchBg: "bg-cyan-500",
  },
  rose: {
    label: "Viva Trap",
    hint: "Pitfalls & Contraindications",
    markClass: "bg-rose-300/55 dark:bg-rose-500/30 text-[var(--ink)] border-b-2 border-rose-500",
    badgeClass: "bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/35",
    swatchBg: "bg-rose-500",
  },
  emerald: {
    label: "Sign / DDx",
    hint: "Pathognomonic Signs & Discriminators",
    markClass: "bg-emerald-300/50 dark:bg-emerald-500/30 text-[var(--ink)] border-b-2 border-emerald-500",
    badgeClass: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/35",
    swatchBg: "bg-emerald-500",
  },
  violet: {
    label: "Revisit",
    hint: "Drill Harder / Review",
    markClass: "bg-violet-300/50 dark:bg-violet-500/30 text-[var(--ink)] border-b-2 border-violet-500",
    badgeClass: "bg-violet-500/15 text-violet-700 dark:text-violet-300 border-violet-500/35",
    swatchBg: "bg-violet-500",
  },
};

export interface TextSegment {
  text: string;
  highlight?: UserHighlight;
}

/** Start of the occurrence of `needle` closest to `around` (the earlier one on a tie), or -1. */
function nearestIndexOf(text: string, needle: string, around: number): number {
  if (!needle) return -1;
  let best = -1;
  let from = 0;
  for (;;) {
    const idx = text.indexOf(needle, from);
    if (idx === -1) break;
    if (best === -1 || Math.abs(idx - around) < Math.abs(best - around)) best = idx;
    // Occurrences are found in ascending order: once past `around` they only get further away.
    if (idx >= around) break;
    from = idx + 1;
  }
  return best;
}

export function splitTextWithHighlights(text: string, highlights: UserHighlight[]): TextSegment[] {
  if (!text || highlights.length === 0) return [{ text }];

  const resolved: { start: number; end: number; highlight: UserHighlight }[] = [];
  for (const h of highlights) {
    let s = h.start_offset;
    let e = h.end_offset;
    const validSlice = s >= 0 && e <= text.length && s < e && text.slice(s, e) === h.quote_text;
    if (!validSlice) {
      // Offsets that no longer fit (a selection saved with a surrounding space, or edited text): the mark goes on
      // the occurrence nearest to where it was made, not on the first one in the paragraph.
      const idx = nearestIndexOf(text, h.quote_text, s);
      if (idx === -1) continue;
      s = idx;
      e = idx + h.quote_text.length;
    }
    resolved.push({ start: s, end: e, highlight: h });
  }

  resolved.sort((a, b) => a.start - b.start || a.end - b.end);

  const segments: TextSegment[] = [];
  let cursor = 0;
  for (const r of resolved) {
    const start = Math.max(cursor, r.start);
    if (start >= r.end) continue;
    if (start > cursor) {
      segments.push({ text: text.slice(cursor, start) });
    }
    segments.push({ text: text.slice(start, r.end), highlight: r.highlight });
    cursor = r.end;
  }
  if (cursor < text.length) {
    segments.push({ text: text.slice(cursor) });
  }
  return segments;
}

export interface MarkRange {
  start: number;
  end: number;
}

/**
 * Where a search is printed in the texts of one study item. The ranges are the search's own matches, sent by the
 * server for each text (GET /api/cards/{id}/term-marks): nothing is matched a second time in the browser.
 */
export interface TermMatcher {
  /** The ranges of `text`, sorted and never overlapping. One range is one occurrence. */
  find(text: string): MarkRange[];
}

/** A matcher built from the server's marks; it also knows whether anything is marked at all. */
export interface MarksMatcher extends TermMatcher {
  /** How many texts carry at least one range. */
  readonly size: number;
}

const NO_RANGES: MarkRange[] = [];

/** The ranges sent for one text, minus whatever cannot be a range of it; sorted and kept apart. */
function soundRanges(text: string, raw: unknown): MarkRange[] {
  if (!Array.isArray(raw)) return NO_RANGES;
  const ranges: MarkRange[] = [];
  for (const entry of raw) {
    if (!Array.isArray(entry)) continue;
    const start: unknown = entry[0];
    const end: unknown = entry[1];
    if (typeof start !== "number" || typeof end !== "number" || !Number.isInteger(start) || !Number.isInteger(end)) continue;
    if (start < 0 || start >= end || end > text.length) continue;
    ranges.push({ start, end });
  }
  ranges.sort((a, b) => a.start - b.start || a.end - b.end);
  const out: MarkRange[] = [];
  for (const r of ranges) {
    if (out.length === 0 || r.start >= out[out.length - 1].end) out.push(r);
  }
  return out;
}

/**
 * The matcher of one item for one search: a lookup by the exact text, as the card and sources responses contain
 * it (offsets are UTF-16 code units, as JS strings count). A text that is not a key has no ranges, and neither
 * has a trimmed, joined or re-wrapped copy of one. An answer without marks is still a matcher.
 */
export function marksMatcher(marks: Readonly<Record<string, unknown>> | null | undefined): MarksMatcher {
  const byText = new Map<string, MarkRange[]>();
  for (const [text, raw] of Object.entries(marks || {})) {
    const ranges = soundRanges(text, raw);
    if (ranges.length > 0) byText.set(text, ranges);
  }
  return { size: byText.size, find: (text) => byText.get(text) || NO_RANGES };
}

/** The search's ranges in `text`; none without a matcher. The same text always gets the same array. */
export function findTermRanges(text: string, matcher: TermMatcher | null | undefined): MarkRange[] {
  return matcher && text ? matcher.find(text) : NO_RANGES;
}

/** The server's marks of one item for one search, kept under the request path they were asked with. */
export interface LoadedMarks {
  path: string;
  matcher: MarksMatcher;
  /** What the search matched that the reader does not print as text of the item. */
  unprinted: UnprintedMatch[];
}

/**
 * The search an item was opened with, as far as the server's marks for it are known. Without a search there is
 * no such state: no marks and no summary line.
 */
export interface CardTermsState {
  /** "loading" and "error": nothing is marked (yet); the item itself stays usable. */
  status: "loading" | "error" | "ready";
  /** The search's own matches in the texts of this item and of its verbatim source; null until they are loaded. */
  matcher: MarksMatcher | null;
  /** Why the marks could not be loaded. */
  error: string;
  /** Opened from the looser mentions: the single words of the term are what is marked. */
  loose: boolean;
  unprinted: UnprintedMatch[];
}

const NO_UNPRINTED: UnprintedMatch[] = [];

/** The answer of GET /api/cards/{id}/term-marks as the reader keeps it. A malformed answer marks nothing. */
export function loadedMarks(
  path: string,
  response: Partial<Pick<TermMarksResponse, "marks" | "unprinted">> | null | undefined
): LoadedMarks {
  const unprinted = response ? response.unprinted : undefined;
  return { path, matcher: marksMatcher(response ? response.marks : null), unprinted: Array.isArray(unprinted) ? unprinted : NO_UNPRINTED };
}

/**
 * What an item is shown with for the request `path` ("" when no search is known for it). Marks and a failure
 * count only for the request they belong to: those of another card or search are never shown, and until its own
 * answer is there the item is waiting, with nothing marked.
 */
export function cardTermsState(
  path: string,
  loaded: LoadedMarks | null,
  failure: { path: string; message: string } | null,
  loose: boolean
): CardTermsState | null {
  if (!path) return null;
  if (loaded && loaded.path === path) return { status: "ready", matcher: loaded.matcher, error: "", loose, unprinted: loaded.unprinted };
  if (failure && failure.path === path) return { status: "error", matcher: null, error: failure.message, loose, unprinted: NO_UNPRINTED };
  return { status: "loading", matcher: null, error: "", loose, unprinted: NO_UNPRINTED };
}

/** All case-insensitive occurrences of each quote (quotes shorter than `minLength` are ignored), merged. */
export function findQuoteRanges(text: string, quotes: readonly string[], minLength = 8): MarkRange[] {
  if (!text) return [];
  const lower = text.toLowerCase();
  const raw: MarkRange[] = [];
  for (const q of quotes) {
    const needle = (q || "").trim().toLowerCase();
    if (needle.length < minLength) continue;
    let from = 0;
    for (;;) {
      const idx = lower.indexOf(needle, from);
      if (idx === -1) break;
      raw.push({ start: idx, end: idx + needle.length });
      from = idx + needle.length;
    }
  }
  raw.sort((a, b) => a.start - b.start || a.end - b.end);
  const merged: MarkRange[] = [];
  for (const r of raw) {
    const last = merged[merged.length - 1];
    if (last && r.start <= last.end) last.end = Math.max(last.end, r.end);
    else merged.push({ ...r });
  }
  return merged;
}

export interface MarkedSegment {
  text: string;
  highlight?: UserHighlight;
  /** Inside a search-term match. */
  hit: boolean;
  /** The first piece of a search-term match. A match cut by a highlight or quote boundary has several pieces. */
  hitStart: boolean;
  /** Inside a provenance quote cited by the card. */
  quoted: boolean;
}

/**
 * Cut `text` at every user-highlight, term-match and quote boundary.
 * The segments always concatenate back to `text`, so selection offsets stay valid.
 */
export function splitTextWithMarks(
  text: string,
  highlights: UserHighlight[],
  termRanges: MarkRange[],
  quoteRanges: MarkRange[]
): MarkedSegment[] {
  if (!text) return [{ text, hit: false, hitStart: false, quoted: false }];
  const base = splitTextWithHighlights(text, highlights);
  const cuts = new Set<number>([0, text.length]);
  const hlSpans: { start: number; end: number; highlight: UserHighlight }[] = [];
  let pos = 0;
  for (const seg of base) {
    const end = pos + seg.text.length;
    cuts.add(pos);
    cuts.add(end);
    if (seg.highlight) hlSpans.push({ start: pos, end, highlight: seg.highlight });
    pos = end;
  }
  for (const r of termRanges) {
    cuts.add(r.start);
    cuts.add(r.end);
  }
  for (const r of quoteRanges) {
    cuts.add(r.start);
    cuts.add(r.end);
  }
  const points = [...cuts].filter((p) => p >= 0 && p <= text.length).sort((a, b) => a - b);
  const out: MarkedSegment[] = [];
  for (let i = 0; i + 1 < points.length; i += 1) {
    const a = points[i];
    const b = points[i + 1];
    if (b <= a) continue;
    const covers = (r: MarkRange) => r.start <= a && b <= r.end;
    out.push({
      text: text.slice(a, b),
      highlight: hlSpans.find(covers)?.highlight,
      hit: termRanges.some(covers),
      hitStart: termRanges.some((r) => r.start === a && b <= r.end),
      quoted: quoteRanges.some(covers),
    });
  }
  return out;
}

export type TermBlockKind = "title" | "card" | "prose" | "flowchart" | "table" | "box" | "figure";

/** One block of a study item that prints the search terms. */
export interface TermBlock {
  /** Also the value of the block's `data-term-block` attribute on the card. */
  key: string;
  kind: TermBlockKind;
  /** Short name, e.g. "Top differentials" or "Table 5.3". */
  label: string;
  /** Marked occurrences in the block. */
  count: number;
}

export interface CardTermSummary {
  /** The blocks that print the search terms, in the order they appear on the card. */
  blocks: TermBlock[];
  /** Occurrences in flashcard answers that are still hidden: neither marked nor located. */
  hiddenAnswerHits: number;
}

type CardTextParts = Pick<CardDetailResponse, "card" | "tables" | "boxes" | "figures" | "flowcharts" | "raw_chunks" | "is_raw_fallback">;
type SourceBlockTexts = Pick<SourceChunk, "heading_path" | "paragraphs">;
type CitedTexts = Pick<ProvenanceBullet, "bullet" | "supporting_quote">;

const CARD_LIST_SECTIONS = [
  ["key_imaging_findings", "Key imaging findings"],
  ["top_differentials", "Top differentials"],
  ["cutoffs_and_staging", "Cutoffs and staging"],
  ["pitfalls_and_contraindications", "Pitfalls"],
] as const;

/** "Table 5.3" when the caption carries the book's number, otherwise the caption itself (never a made-up number). */
export function shortTableName(caption: string | null | undefined, index: number): string {
  const clean = (caption || "").trim();
  const numbered = /^table\s*([0-9]+(?:[.\-][0-9A-Za-z]+)*)/i.exec(clean);
  if (numbered) return `Table ${numbered[1]}`;
  if (clean) return `Table: ${clean.length > 40 ? `${clean.slice(0, 37).trimEnd()}...` : clean}`;
  return `Table ${index + 1} of this item`;
}

/**
 * Marked occurrences in verbatim source as it is shown: of every cited claim the bullet and its supporting quote,
 * and of every source block each element of its heading path and each paragraph. Each text is looked up as it
 * came from the API, so this is the number of marks the Source Drawer (or the prose of a verbatim packet) shows.
 */
export function countSourceTerms(
  chunks: readonly SourceBlockTexts[],
  bullets: readonly CitedTexts[],
  matcher: TermMatcher | null | undefined
): number {
  if (!matcher) return 0;
  let n = 0;
  for (const b of bullets) n += findTermRanges(b.bullet, matcher).length + findTermRanges(b.supporting_quote, matcher).length;
  for (const chunk of chunks) {
    for (const heading of chunk.heading_path || []) n += findTermRanges(heading, matcher).length;
    for (const p of chunk.paragraphs || []) n += findTermRanges(p.text, matcher).length;
  }
  return n;
}

/**
 * Where a study item prints the search, counted from the same ranges as every mark on screen (findTermRanges).
 * Only text the card shows is counted, each text as it came from the API: the sections of a synthesized card or
 * the headings and prose of a verbatim packet, the title, flowcharts, tables, boxes, figure captions (once per
 * image tile) and the visible side of each flashcard.
 */
export function summarizeCardTerms(
  parts: CardTextParts,
  matcher: TermMatcher | null | undefined,
  revealedFlashcards: Readonly<Record<number, boolean>> = {}
): CardTermSummary {
  const blocks: TermBlock[] = [];
  let hiddenAnswerHits = 0;
  if (!matcher) return { blocks, hiddenAnswerHits };
  const hits = (text: string | null | undefined) => (text ? findTermRanges(text, matcher).length : 0);
  const sum = (texts: readonly (string | null | undefined)[] | null | undefined) => {
    let n = 0;
    for (const t of texts || []) n += hits(t);
    return n;
  };
  const add = (key: string, kind: TermBlockKind, label: string, count: number) => {
    if (count > 0) blocks.push({ key, kind, label, count });
  };

  const card = parts.card;
  add("title", "title", "Title", hits(card.topic_title));
  if (parts.is_raw_fallback) {
    add("prose", "prose", "Verbatim text", countSourceTerms(parts.raw_chunks || [], [], matcher));
  } else {
    add("core_pattern", "card", "Core pattern", hits(card.core_pattern));
    add("modality_of_choice", "card", "Modality of choice", hits(card.modality_of_choice));
    for (const [key, label] of CARD_LIST_SECTIONS) add(key, "card", label, sum(card[key]));
    add("next_best_step", "card", "Next best step", hits(card.next_best_step));
    add("toacs_viva_script", "card", "TOACS viva script", hits(card.toacs_viva_script));
  }
  (parts.flowcharts || []).forEach((fc, i) => {
    let n = hits(fc.label) + hits(fc.entry_node) + hits(fc.caption) + sum(fc.key_cutoffs) + sum(fc.summary_bullets);
    for (const rule of fc.rules || []) n += hits(rule.condition_path) + hits(rule.action_or_diagnosis);
    add(`flowchart:${i}`, "flowchart", `Flowchart ${fc.label || i + 1}`, n);
  });
  (parts.tables || []).forEach((t, i) => {
    // The caption only: a table without one shows its id instead, which is not a text of the item.
    let n = hits(t.caption);
    for (const row of [...(t.headers || []), ...(t.rows || [])]) for (const cell of row) n += hits(cell.text);
    add(`table:${i}`, "table", shortTableName(t.caption, i), n);
  });
  (parts.boxes || []).forEach((b, i) => {
    add(`box:${i}`, "box", b.label || `Box ${i + 1} of this item`, hits(b.label) + hits(b.title) + sum(b.items));
  });
  let figureHits = 0;
  for (const f of parts.figures || []) figureHits += (hits(f.label) + hits(f.caption)) * Math.max(1, (f.images || []).length);
  add("figures", "figure", "Figure captions", figureHits);
  let visible = 0;
  (card.flashcards || []).forEach((fc, i) => {
    if (revealedFlashcards[i]) {
      visible += hits(fc.back);
    } else {
      visible += hits(fc.front);
      hiddenAnswerHits += hits(fc.back);
    }
  });
  add("flashcards", "card", "Flashcards", visible);
  return { blocks, hiddenAnswerHits };
}

const TERM_BLOCK_GROUPS: { kind: TermBlockKind; one: string; many: string; named: boolean }[] = [
  { kind: "title", one: "title", many: "title", named: false },
  { kind: "card", one: "study card", many: "study card", named: true },
  { kind: "prose", one: "verbatim text", many: "verbatim text", named: false },
  { kind: "flowchart", one: "flowchart", many: "flowcharts", named: true },
  { kind: "table", one: "table", many: "tables", named: true },
  { kind: "box", one: "box", many: "boxes", named: true },
  { kind: "figure", one: "figure captions", many: "figure captions", named: false },
];

/** "study card: Top differentials (1); table: Table 5.3 (1)": which parts of the item print the terms. */
export function describeTermBlocks(blocks: readonly TermBlock[]): string {
  const parts: string[] = [];
  for (const group of TERM_BLOCK_GROUPS) {
    const own = blocks.filter((b) => b.kind === group.kind);
    if (own.length === 0) continue;
    if (group.named) {
      parts.push(`${own.length > 1 ? group.many : group.one}: ${own.map((b) => `${b.label} (${b.count})`).join(", ")}`);
    } else {
      let total = 0;
      for (const b of own) total += b.count;
      parts.push(`${group.one} (${total})`);
    }
  }
  return parts.join("; ");
}

/** How many unprinted matches of one kind are named; any further ones are summed up as "and others". */
const UNPRINTED_NAMED = 3;

function quotedList(texts: readonly string[]): string {
  const shown = texts.slice(0, UNPRINTED_NAMED).map((t) => `"${t}"`).join(", ");
  return texts.length > UNPRINTED_NAMED ? `${shown} and others` : shown;
}

/**
 * What follows "The search term is not printed in this item's text." when the search matched something the
 * reader does not print as text of the item: a topic tag of the card, or a sign, topic or modality linked to
 * one of its figures. Empty when the server names nothing.
 */
export function describeUnprinted(unprinted: readonly UnprintedMatch[] | null | undefined): string {
  const of = (kind: string) => {
    const texts: string[] = [];
    for (const u of unprinted || []) {
      if (u && u.kind === kind && typeof u.text === "string" && u.text && !texts.includes(u.text)) texts.push(u.text);
    }
    return texts;
  };
  const tags = of("tag");
  const figures = of("figure");
  let out = "";
  if (tags.length > 0) out += ` It matches this item's topic ${tags.length > 1 ? "tags" : "tag"} ${quotedList(tags)}.`;
  if (figures.length > 0) out += ` It matches a sign, topic or modality linked to one of its figures: ${quotedList(figures)}.`;
  return out;
}

export interface SelectionAnchor {
  sectionKey: string;
  itemIndex: number;
  startOffset: number;
  endOffset: number;
  quoteText: string;
  rect: { top: number; left: number; bottom: number; width: number };
}

/**
 * A selection without its leading and trailing whitespace, with the offsets moved to match.
 * The server stores the trimmed quote, so untrimmed offsets would no longer point at it.
 */
export function trimSelection(selected: string, startOffset: number): { quoteText: string; startOffset: number; endOffset: number } {
  const lead = selected.length - selected.trimStart().length;
  const quoteText = selected.trim();
  return { quoteText, startOffset: startOffset + lead, endOffset: startOffset + lead + quoteText.length };
}

function findHlHost(node: Node | null): HTMLElement | null {
  let cur: Node | null = node;
  while (cur) {
    if (cur instanceof HTMLElement && cur.dataset.hlSection) {
      return cur;
    }
    cur = cur.parentNode;
  }
  return null;
}

export function computeSelectionAnchor(sel: Selection | null): SelectionAnchor | null {
  if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return null;
  const selected = sel.toString();
  if (selected.trim().length < 2) return null;

  const range = sel.getRangeAt(0);
  const startHost = findHlHost(range.startContainer);
  const endHost = findHlHost(range.endContainer);
  if (!startHost || !endHost || startHost !== endHost) return null;

  const sectionKey = startHost.dataset.hlSection || "";
  const itemIndex = Number(startHost.dataset.hlIndex || "0");
  if (!sectionKey) return null;

  const prefixRange = document.createRange();
  prefixRange.selectNodeContents(startHost);
  prefixRange.setEnd(range.startContainer, range.startOffset);
  const { quoteText, startOffset, endOffset } = trimSelection(selected, prefixRange.toString().length);

  const rect = range.getBoundingClientRect();
  return {
    sectionKey,
    itemIndex,
    startOffset,
    endOffset,
    quoteText,
    rect: { top: rect.top, left: rect.left, bottom: rect.bottom, width: rect.width },
  };
}
