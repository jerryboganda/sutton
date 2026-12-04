"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, Quote, ShieldCheck, X } from "lucide-react";
import { describeTermBlocks, HL_COLORS, type CardTermsState, type TermBlock } from "@/lib/highlights";
import { hasModifierKey, isTopmostDialog, isTypingTarget, useDialogFocus } from "@/lib/hooks";
import type { ProvenanceBullet, SourceChunk, UserHighlight } from "@/lib/types";
import { ErrorNotice } from "./ErrorNotice";
import { HighlightableText, QUOTE_CLASS, TERM_HIT_CLASS, TermMarkedPath, TermMarkedText } from "./HighlightableText";

const NO_HIGHLIGHTS: UserHighlight[] = [];
const NO_BLOCKS: TermBlock[] = [];
// One mark per occurrence: a match cut in two by a highlight or quote boundary has a single first piece.
const TERM_MARK_SELECTOR = "mark[data-term-first]";
// The legend reuses the real mark styles so it can never drift from what the text shows.
const USER_MARK_SAMPLE_CLASS = HL_COLORS.violet.markClass;

export function SourceDrawer({
  open,
  onClose,
  cardId,
  cardTitle,
  loading,
  error,
  onRetry,
  chunks,
  provenanceBullets,
  terms = null,
  onRetryTerms,
  userHighlights = NO_HIGHLIGHTS,
  cardTermBlocks = NO_BLOCKS,
  onShowInCard,
  position = null,
  onPrev = null,
  onNext = null,
}: {
  open: boolean;
  onClose: () => void;
  cardId: string | null;
  cardTitle: string;
  loading: boolean;
  error: string;
  onRetry: () => void;
  chunks: SourceChunk[];
  provenanceBullets: ProvenanceBullet[];
  /**
   * The search this item was opened with and the server's marks for it (null: no search is known). The same
   * matcher marks the card, so the cited claims, headings and paragraphs here show the same matches.
   */
  terms?: CardTermsState | null;
  /** Ask again for the marks of this item. */
  onRetryTerms?: () => void;
  /** The user's saved highlights for this card (verbatim-prose highlights keep their anchors here). */
  userHighlights?: UserHighlight[];
  /** Where the item itself (card, table, box, caption) prints the terms; named when these source blocks do not. */
  cardTermBlocks?: TermBlock[];
  /** Close the drawer and show the first of those marks on the card. */
  onShowInCard?: () => void;
  position?: { index: number; total: number } | null;
  onPrev?: (() => void) | null;
  onNext?: (() => void) | null;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const activeHit = useRef(0);
  const [hitCount, setHitCount] = useState(0);
  const [hitLabel, setHitLabel] = useState(0);

  const matcher = terms ? terms.matcher : null;
  const marksLoading = !!terms && terms.status === "loading";
  // A token for the text now on screen. Its marks are counted after it is rendered; until then nothing is said
  // about matches, so a count left over from the previous card is never shown for this one.
  const textToken = useMemo(() => ({}), [open, loading, cardId, chunks, provenanceBullets, matcher, marksLoading]);
  const [countedFor, setCountedFor] = useState<object | null>(null);
  const counted = countedFor === textToken;

  // Focus moves into the drawer (so its shortcuts and screen-reader context apply), Tab stays inside it,
  // Escape closes it, and focus goes back to where it was.
  useDialogFocus(dialogRef, open, { onEscape: onClose, initialFocus: panelRef });

  // The drawer is modal, so it also owns J / K / S while it is the topmost overlay.
  useEffect(() => {
    if (!open) return;
    function onKey(e: KeyboardEvent) {
      if (hasModifierKey(e) || isTypingTarget(e.target)) return;
      if (!isTopmostDialog(dialogRef.current)) return;
      const key = e.key.toLowerCase();
      if (key === "s") {
        e.preventDefault();
        onClose();
      } else if (key === "j" && onNext) {
        e.preventDefault();
        onNext();
      } else if (key === "k" && onPrev) {
        e.preventDefault();
        onPrev();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose, onNext, onPrev]);

  function activateHit(index: number, marks: NodeListOf<HTMLElement>) {
    marks.forEach((m) => m.removeAttribute("data-active"));
    const target = marks[index];
    if (!target) return;
    target.setAttribute("data-active", "true");
    target.scrollIntoView({ block: "center" });
    activeHit.current = index;
    setHitLabel(index + 1);
  }

  // Whenever new source text is on screen: count the marked matches and bring the first one into view. Not
  // while the marks are still on their way: the text would be counted without them.
  useEffect(() => {
    if (!open || loading || marksLoading) return;
    const body = bodyRef.current;
    if (!body) return;
    const frame = window.requestAnimationFrame(() => {
      const marks = body.querySelectorAll<HTMLElement>(TERM_MARK_SELECTOR);
      setHitCount(marks.length);
      setCountedFor(textToken);
      if (marks.length > 0) {
        activateHit(0, marks);
      } else {
        setHitLabel(0);
        body.scrollTop = 0;
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [textToken]);

  function stepHit(delta: number) {
    const marks = bodyRef.current?.querySelectorAll<HTMLElement>(TERM_MARK_SELECTOR);
    if (!marks || marks.length === 0) return;
    activateHit((activeHit.current + delta + marks.length) % marks.length, marks);
  }

  if (!open) return null;

  const hasQuotes = chunks.some((c) => c.highlighted_quotes.length > 0);
  const hasUserMarks = userHighlights.some((h) => h.section_key.startsWith("raw_chunk_"));
  const printedInItem = describeTermBlocks(cardTermBlocks);
  // Loading the text and counting its marks are one wait for the reader.
  const locating = loading || (!counted && !error);
  // Something is said about matches only once the marks are loaded and those in the text here are counted.
  const settled = !!matcher && !locating && !error;
  const showInItem = !!onShowInCard && !!printedInItem && settled && hitCount === 0;

  return (
    <div
      ref={dialogRef}
      className="fixed inset-0 z-50 flex justify-end bg-slate-950/50 backdrop-blur-[1px]"
      role="dialog"
      aria-modal="true"
      aria-label="Verbatim Source Drawer"
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        className="w-full max-w-2xl h-full bg-[var(--surface)] border-l border-[var(--border)] flex flex-col shadow-2xl outline-none"
      >
        <div className="flex items-center justify-between gap-2 px-4 sm:px-6 py-3.5 border-b border-[var(--border)]">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <BookOpen className="h-4 w-4 text-[var(--primary)] shrink-0" />
            <h2 className="text-sm font-bold">Verbatim Sutton 8e Source Chunks</h2>
            <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-semibold text-[var(--accent)]">
              <ShieldCheck className="h-3 w-3" /> Gate-1 & Gate-2 Verified
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close source drawer"
            title="Close [S / Esc]"
            className="cursor-pointer rounded-lg p-1.5 text-[var(--ink-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] shrink-0"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Which card these sources belong to, with queue stepping so the drawer never hides a card change */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 sm:px-6 py-2 border-b border-[var(--border)] bg-[var(--surface-2)] text-xs">
          <div className="min-w-0">
            <div className="font-bold text-[var(--ink)] truncate">{cardTitle || "Loading card..."}</div>
            {cardId && <div className="font-mono-num text-[11px] text-[var(--ink-muted)]">{cardId}</div>}
          </div>
          {(onPrev || onNext || position) && (
            <div className="flex items-center gap-1.5 shrink-0">
              {position && (
                <span className="font-mono-num rounded-full border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[11px] font-bold">
                  {position.index + 1} / {position.total}
                </span>
              )}
              <button
                type="button"
                disabled={!onPrev}
                onClick={() => onPrev?.()}
                aria-label="Previous item sources"
                title="Previous item [K]"
                className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] p-1.5 disabled:opacity-40"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                disabled={!onNext}
                onClick={() => onNext?.()}
                aria-label="Next item sources"
                title="Next item [J]"
                className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] p-1.5 disabled:opacity-40"
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>

        {/* The marks are the server's answer for this item and search: it failed, so nothing is marked here */}
        {terms && terms.status === "error" && (
          <div className="px-4 sm:px-6 py-2 border-b border-[var(--border)]">
            <ErrorNotice
              compact
              message={`Where your search appears in this item could not be loaded: ${terms.error}`}
              onRetry={onRetryTerms}
            />
          </div>
        )}
        {terms && terms.status !== "error" && (
          <div
            className="flex flex-wrap items-center justify-between gap-2 px-4 sm:px-6 py-2 border-b border-[var(--border)] text-[11px]"
            role="status"
            aria-live="polite"
          >
            <span className="text-[var(--ink-muted)]">
              {terms.status === "loading" ? (
                "Looking for your search in this item..."
              ) : locating ? (
                "Locating search-term matches..."
              ) : error ? (
                // Not "no occurrence": the text could not be read, so nothing is known about matches yet.
                "The source text is not loaded, so its matches cannot be shown yet."
              ) : hitCount > 0 ? (
                <>
                  Match <strong className="text-[var(--ink)]">{hitLabel}</strong> of{" "}
                  <strong className="text-[var(--ink)]">{hitCount}</strong> search-term matches in this source
                </>
              ) : printedInItem ? (
                // The source prose does not print the term, but the item does (its card text, a table, a box or
                // a caption): say where, instead of leaving the reader to hunt for it.
                <>
                  The search terms are not printed in these source blocks. They are printed in this item&apos;s{" "}
                  <strong className="text-[var(--ink)]">{printedInItem}</strong>.
                </>
              ) : (
                "No literal occurrence of the search terms in these source blocks."
              )}
            </span>
            {showInItem && (
              <button
                type="button"
                onClick={onShowInCard}
                className="cursor-pointer shrink-0 rounded-lg border border-[var(--primary)] bg-[var(--surface)] px-2.5 py-1 font-semibold text-[var(--primary)]"
              >
                Show it in the item
              </button>
            )}
            {hitCount > 1 && (
              <span className="flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  onClick={() => stepHit(-1)}
                  aria-label="Previous match"
                  className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface-2)] p-1.5"
                >
                  <ChevronUp className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => stepHit(1)}
                  aria-label="Next match"
                  className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface-2)] p-1.5"
                >
                  <ChevronDown className="h-3.5 w-3.5" />
                </button>
              </span>
            )}
          </div>
        )}

        {/* Focusable, so the text can be scrolled with the keyboard while Tab is kept inside the drawer. */}
        <div
          ref={bodyRef}
          tabIndex={0}
          role="region"
          aria-label="Source text"
          className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-5 outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--primary)]"
        >
          {loading ? (
            <div className="text-sm text-[var(--ink-muted)] py-8 text-center" role="status">
              Loading exact EPUB chunks...
            </div>
          ) : error ? (
            <ErrorNotice message={`Source text could not be loaded: ${error}`} onRetry={onRetry} />
          ) : (
            <>
              <section className="space-y-2.5">
                <h3 className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                  Provenance Audit Mapping ({provenanceBullets.length} cited claims)
                </h3>
                <div className="space-y-2">
                  {provenanceBullets.map((b, i) => (
                    <div key={i} className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-xs space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono-num font-semibold text-[var(--primary)] break-all">
                          [{b.source_chunk_ids.join(", ")}]
                        </span>
                        <span className="uppercase text-[10px] font-semibold text-[var(--ink-muted)]">{b.section}</span>
                      </div>
                      <p className="font-medium text-[var(--ink)]">
                        <TermMarkedText text={b.bullet} matcher={matcher} />
                      </p>
                      <p className="flex items-start gap-1.5 text-[var(--ink-muted)] italic">
                        <Quote className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                        <span>
                          <TermMarkedText text={b.supporting_quote} matcher={matcher} />
                        </span>
                      </p>
                    </div>
                  ))}
                </div>
              </section>

              <section className="space-y-3">
                <h3 className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                  Original EPUB Prose ({chunks.length} source blocks)
                </h3>
                {(matcher || hasQuotes || hasUserMarks) && (
                  <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[var(--ink-muted)]">
                    <span className="font-semibold">Marks:</span>
                    {matcher && (
                      <span>
                        <mark className={`px-0.5 ${TERM_HIT_CLASS}`}>outlined</mark> search-term match
                      </span>
                    )}
                    {hasQuotes && (
                      <span>
                        <mark className={`px-0.5 ${QUOTE_CLASS}`}>shaded</mark> cited by this card
                      </span>
                    )}
                    {hasUserMarks && (
                      <span>
                        <mark className={`px-0.5 ${USER_MARK_SAMPLE_CLASS}`}>underlined</mark> your highlight
                      </span>
                    )}
                  </p>
                )}
                {chunks.length === 0 ? (
                  <p className="rounded-xl border border-dashed border-[var(--border)] p-4 text-xs text-[var(--ink-muted)]">
                    No verbatim source blocks are linked to this item.
                  </p>
                ) : (
                  chunks.map((c) => (
                    <article key={c.chunk_id} className="rounded-xl border border-[var(--border)] bg-[var(--bg)] p-4 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] pb-2">
                        <span className="text-xs font-semibold text-[var(--primary)]">
                          <TermMarkedPath path={c.heading_path} matcher={matcher} />
                        </span>
                        <span className="font-mono-num text-[11px] text-[var(--ink-muted)]">
                          {c.chunk_id} · {c.word_count}w
                        </span>
                      </div>
                      <div className="space-y-2 text-[13px] leading-relaxed text-[var(--ink)]">
                        {c.paragraphs.map((p, idx) => (
                          <p key={idx}>
                            <HighlightableText
                              text={p.text}
                              sectionKey={`raw_chunk_${c.chunk_id}`}
                              itemIndex={idx}
                              highlights={userHighlights}
                              matcher={matcher}
                              quotes={c.highlighted_quotes}
                              selectable={false}
                            />
                          </p>
                        ))}
                      </div>
                    </article>
                  ))
                )}
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
