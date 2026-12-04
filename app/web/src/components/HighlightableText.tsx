"use client";

import React, { useMemo } from "react";
import {
  findQuoteRanges,
  findTermRanges,
  HL_COLORS,
  splitTextWithMarks,
  type MarkRange,
  type MarkedSegment,
  type TermMatcher,
} from "@/lib/highlights";
import type { UserHighlight } from "@/lib/types";

const NO_RANGES: MarkRange[] = [];
const NO_HIGHLIGHTS: UserHighlight[] = [];

// Search-term matches are outlined and bold so they do not rely on colour alone, and they differ from the
// user's own highlights (coloured, underlined). `data-flash` is set for a moment on the match a jump lands on.
export const TERM_HIT_CLASS =
  "rounded-sm bg-yellow-200/90 dark:bg-yellow-400/25 text-[var(--ink)] font-semibold ring-1 ring-yellow-600/60 dark:ring-yellow-300/60 data-[active=true]:ring-2 data-[active=true]:ring-[var(--primary)] data-[flash=true]:ring-[3px] data-[flash=true]:ring-[var(--primary)]";
export const QUOTE_CLASS = "rounded bg-amber-300/40 dark:bg-amber-500/30 text-[var(--ink)] font-medium";

function Piece({ seg }: { seg: MarkedSegment }) {
  let node: React.ReactNode = seg.text;
  if (seg.hit) {
    // Every piece of a match is styled; only its first piece carries data-term-first, so that counting and
    // stepping go by occurrence even when a highlight or quote boundary cuts a match in two.
    node = (
      <mark data-term-hit="true" data-term-first={seg.hitStart ? "true" : undefined} className={TERM_HIT_CLASS}>
        {seg.text}
      </mark>
    );
  }
  if (seg.quoted) {
    return (
      <mark data-quote="true" className={QUOTE_CLASS}>
        {node}
      </mark>
    );
  }
  return <>{node}</>;
}

export function HighlightableText({
  text,
  sectionKey,
  itemIndex = 0,
  highlights,
  onClickHighlight,
  className = "",
  matcher = null,
  quotes,
  selectable = true,
}: {
  /** Must be the string as it came from the API: the search's marks are looked up by the exact text. */
  text: string;
  sectionKey: string;
  itemIndex?: number;
  highlights: UserHighlight[];
  /** Omit to render the user's highlights read-only. */
  onClickHighlight?: (hl: UserHighlight) => void;
  className?: string;
  /** The search's matches in this item (see marksMatcher): every range of `text` is marked. */
  matcher?: TermMatcher | null;
  /** Provenance quotes cited by the card: every occurrence is marked. */
  quotes?: string[];
  /** False for read-only copies of the text where creating new highlights is not offered. */
  selectable?: boolean;
}) {
  const termRanges = useMemo(() => (matcher ? findTermRanges(text, matcher) : NO_RANGES), [text, matcher]);
  const quoteRanges = useMemo(() => (quotes && quotes.length > 0 ? findQuoteRanges(text, quotes) : NO_RANGES), [text, quotes]);

  const matched = highlights.filter((h) => h.section_key === sectionKey && h.item_index === itemIndex);
  const segments = splitTextWithMarks(text, matched, termRanges, quoteRanges);

  const groups: { highlight?: UserHighlight; segs: MarkedSegment[] }[] = [];
  for (const seg of segments) {
    const last = groups[groups.length - 1];
    if (last && last.highlight?.highlight_id === seg.highlight?.highlight_id) last.segs.push(seg);
    else groups.push({ highlight: seg.highlight, segs: [seg] });
  }

  const hostProps = selectable ? { "data-hl-section": sectionKey, "data-hl-index": String(itemIndex) } : {};

  return (
    <span {...hostProps} className={className}>
      {groups.map((g, gi) => {
        const hl = g.highlight;
        const pieces = g.segs.map((s, si) => <Piece key={si} seg={s} />);
        if (!hl) return <React.Fragment key={gi}>{pieces}</React.Fragment>;
        return (
          <mark
            key={`${hl.highlight_id}-${gi}`}
            data-hl-id={hl.highlight_id}
            onClick={
              onClickHighlight
                ? (e) => {
                    e.stopPropagation();
                    onClickHighlight(hl);
                  }
                : undefined
            }
            title={[
              HL_COLORS[hl.color]?.label,
              hl.folder_name ? `Folder: ${hl.folder_name}` : "",
              hl.note ? `Note: ${hl.note}` : "",
            ]
              .filter(Boolean)
              .join(" · ")}
            className={`rounded-sm px-0.5 transition ${onClickHighlight ? "cursor-pointer hover:brightness-95" : ""} ${
              HL_COLORS[hl.color]?.markClass || HL_COLORS.amber.markClass
            }`}
          >
            {pieces}
          </mark>
        );
      })}
    </span>
  );
}

/**
 * Text that takes no user highlights (title, headings, table cells, boxes, captions) with the search marked by the
 * same mechanism and in the same style as everywhere else. `text` must be the string as it came from the API.
 * Without a matcher it is the plain text.
 */
export function TermMarkedText({ text, matcher }: { text: string; matcher: TermMatcher | null }) {
  if (!matcher || !text) return <>{text}</>;
  return <HighlightableText text={text} sectionKey="" highlights={NO_HIGHLIGHTS} matcher={matcher} selectable={false} />;
}

/**
 * The heading path of a source block, shown as "A / B / C". Each element is a text of its own: the marks are
 * looked up per element, never on the joined line.
 */
export function TermMarkedPath({ path, matcher }: { path: readonly string[]; matcher: TermMatcher | null }) {
  return (
    <>
      {path.map((heading, i) => (
        <React.Fragment key={i}>
          {i > 0 && " / "}
          <TermMarkedText text={heading} matcher={matcher} />
        </React.Fragment>
      ))}
    </>
  );
}
