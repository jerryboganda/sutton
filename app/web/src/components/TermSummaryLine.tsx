"use client";

import React from "react";
import { describeUnprinted, type CardTermsState, type TermBlock } from "@/lib/highlights";
import type { TermOrigin } from "@/lib/queue";
import { ErrorNotice } from "./ErrorNotice";
import { TERM_HIT_CLASS } from "./HighlightableText";

/** What is known about the search in the verbatim source of a synthesized card. */
export interface SourceTermState {
  /**
   * "off": there is nothing to read separately. The item shows its source itself (a verbatim packet), or the
   * search is marked nowhere at all.
   */
  status: "off" | "loading" | "ready" | "error";
  /** Marked occurrences in the Source Drawer, once its text is read. */
  count: number;
  error: string;
}

export const NO_SOURCE_TERMS: SourceTermState = { status: "off", count: 0, error: "" };

// Said only when the server names nothing the search matched. A search match and an item of a saved set get no
// further explanation.
const ORIGIN_SENTENCE: Record<TermOrigin, string> = {
  search: "",
  sibling: " It is in this queue as a sibling card of a matched chapter, not as a match.",
  entity: " It is in this queue as a card of a linked Correlator entity, not as a match.",
  unknown: "",
};

const ENTRY_CLASS =
  "cursor-pointer rounded-md border border-yellow-600/40 bg-[var(--surface)] px-2 py-1 leading-4 font-semibold text-[var(--ink)] hover:border-[var(--primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--primary)]";

/**
 * "Your search appears in: Top differentials (1) · Table 5.3 (1) · Verbatim source (2)".
 * Shown only for an item opened with a search. Every entry jumps to the first mark of its block. While the
 * marks are being fetched, when they could not be fetched, and when the search is printed nowhere in the item
 * or its source, that is said plainly instead.
 */
export function TermSummaryLine({
  terms,
  blocks,
  hiddenAnswerHits,
  source,
  origin,
  onJump,
  onOpenSources,
  onRetry,
  onRetrySources,
}: {
  terms: CardTermsState;
  /** Blocks of the item that print the search, in card order. */
  blocks: TermBlock[];
  hiddenAnswerHits: number;
  source: SourceTermState;
  origin: TermOrigin;
  onJump: (blockKey: string) => void;
  onOpenSources: () => void;
  /** Ask again for the marks of this item. */
  onRetry: () => void;
  onRetrySources: () => void;
}) {
  const box = "rounded-xl border border-yellow-600/40 bg-yellow-200/25 dark:bg-yellow-400/10 px-3 py-2 text-xs text-[var(--ink)]";

  if (terms.status === "loading") {
    return (
      <p className={box} role="status">
        Looking for your search in this item...
      </p>
    );
  }
  if (terms.status === "error") {
    return <ErrorNotice message={`Where your search appears in this item could not be loaded: ${terms.error}`} onRetry={onRetry} />;
  }

  const sourceCount = source.status === "ready" ? source.count : 0;

  if (blocks.length === 0 && sourceCount === 0) {
    // No claim is made before the source is read, and none about the source when it could not be read.
    if (source.status === "loading") {
      return (
        <p className={box} role="status">
          Looking for the search term in this item&apos;s verbatim source...
        </p>
      );
    }
    if (source.status === "error") {
      return (
        <div className={`${box} space-y-1.5`}>
          <p>The search term is not printed in the text this card shows.</p>
          <ErrorNotice compact message={`Its verbatim source could not be checked: ${source.error}`} onRetry={onRetrySources} />
        </div>
      );
    }
    const hiddenOnly = terms.loose
      ? "The words of your search appear only in a flashcard answer of this item, which stays hidden until you reveal it."
      : "Your search appears only in a flashcard answer of this item, which stays hidden until you reveal it.";
    return (
      <p className={box} role="status">
        {hiddenAnswerHits > 0
          ? hiddenOnly
          : `The search term is not printed in this item's text.${describeUnprinted(terms.unprinted) || ORIGIN_SENTENCE[origin]}`}
      </p>
    );
  }

  const entries: React.ReactNode[] = blocks.map((b) => (
    <button key={b.key} type="button" onClick={() => onJump(b.key)} title={`Go to the first match in ${b.label}`} className={ENTRY_CLASS}>
      {b.label} ({b.count})
    </button>
  ));
  if (sourceCount > 0) {
    entries.push(
      <button key="source" type="button" onClick={onOpenSources} title="Open the Source Drawer on its first match" className={ENTRY_CLASS}>
        Verbatim source ({sourceCount})
      </button>
    );
  } else if (source.status === "loading") {
    entries.push(
      <span key="source" className="text-[var(--ink-muted)]" role="status">
        Verbatim source (checking...)
      </span>
    );
  }

  return (
    <div className={`${box} space-y-1.5`} role="group" aria-label="Where your search appears in this item">
      <p className="leading-8">
        <span className="font-semibold">{terms.loose ? "The words of your search appear in:" : "Your search appears in:"}</span>{" "}
        {entries.map((entry, i) => (
          <React.Fragment key={i}>
            {i > 0 && <span aria-hidden="true"> · </span>}
            {entry}
          </React.Fragment>
        ))}{" "}
        <span className="text-[var(--ink-muted)]">
          Marked <mark className={`px-0.5 ${TERM_HIT_CLASS}`}>like this</mark>.
        </span>
      </p>
      {source.status === "error" && (
        <ErrorNotice compact message={`The verbatim source could not be checked: ${source.error}`} onRetry={onRetrySources} />
      )}
    </div>
  );
}
