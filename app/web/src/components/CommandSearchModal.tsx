"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  ArrowRight,
  FileText,
  GitBranch,
  Image as ImageIcon,
  ListChecks,
  Play,
  Search,
  Table2,
  X,
} from "lucide-react";
import { errorMessage, SEARCH_QUERY_MAX, tierBadgeClass } from "@/lib/api";
import { groupLooseMatches, pluralize } from "@/lib/format";
import { useDialogFocus, useLatestRef } from "@/lib/hooks";
import { isSourceOnlyMatch } from "@/lib/queue";
import type { SearchFilters } from "@/lib/requests";
import { fetchAllStudyItems, fetchSearch } from "@/lib/search";
import type { CardOpenContext, ResultLayer, SearchResponse, TopicQueueState } from "@/lib/types";
import { ErrorNotice } from "./ErrorNotice";

const PREVIEW_LIMIT = 25;
const FIGURE_PREVIEW = 12;
const TABLE_PREVIEW = 10;
const BOX_PREVIEW = 8;

const LAYER_CHIPS: { key: ResultLayer; label: string }[] = [
  { key: "study", label: "Study deck" },
  { key: "cards", label: "Cards" },
  { key: "chunks", label: "Raw chunks" },
  { key: "figures", label: "Figures" },
  { key: "tables", label: "Tables" },
  { key: "boxes", label: "Boxes" },
  { key: "flowcharts", label: "Flowcharts" },
];

function modalFilters(query: string, exact: boolean): SearchFilters {
  return { query, exact, volume: "", tier: "", chapterId: "", sort: "relevance" };
}

export function CommandSearchModal({
  open,
  onClose,
  onSelectCard,
  onOpenFlowchart,
  onOpenExplorer,
  onStartQueue,
}: {
  open: boolean;
  onClose: () => void;
  onSelectCard: (cardId: string, ctx?: CardOpenContext) => void;
  onOpenFlowchart: (figureId: string) => void;
  onOpenExplorer: (query: string, opts?: { exact?: boolean; layer?: ResultLayer; showLoose?: boolean }) => void;
  onStartQueue: (queue: TopicQueueState) => void;
}) {
  const [query, setQuery] = useState("");
  const [exact, setExact] = useState(false);
  const [data, setData] = useState<SearchResponse | null>(null);
  const [dataKey, setDataKey] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [retryNonce, setRetryNonce] = useState(0);
  const [launchBusy, setLaunchBusy] = useState(false);
  const [launchError, setLaunchError] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const seq = useRef(0);

  const trimmed = query.trim();
  const key = JSON.stringify([trimmed, exact]);
  const keyRef = useLatestRef(key);
  // Results are shown only while they belong to the text currently in the box.
  const current = data && dataKey === key ? data : null;

  // Focus starts in the search box, Tab stays inside the modal, Escape closes it from anywhere in it (also when
  // focus has left it after a click on plain text), and focus returns to where it was.
  useDialogFocus(dialogRef, open, { onEscape: onClose, initialFocus: inputRef });

  useEffect(() => {
    // A new id drops any response still in flight for an earlier query.
    const id = ++seq.current;
    setError("");
    setLaunchError("");
    if (!open || trimmed.length < 2) {
      setData(null);
      setDataKey("");
      setLoading(false);
      return;
    }
    setLoading(true);
    const timer = setTimeout(async () => {
      try {
        const res = await fetchSearch(modalFilters(trimmed, exact), { limit: PREVIEW_LIMIT, offset: 0 });
        if (id !== seq.current) return;
        setData(res);
        setDataKey(key);
      } catch (err) {
        if (id !== seq.current) return;
        setData(null);
        setDataKey("");
        setError(errorMessage(err, "The search request failed."));
      } finally {
        if (id === seq.current) setLoading(false);
      }
    }, 180);
    return () => clearTimeout(timer);
  }, [key, open, retryNonce]);

  if (!open) return null;

  function goExplorer(layer?: ResultLayer, showLoose = false) {
    if (trimmed.length < 2) return;
    onOpenExplorer(trimmed, { exact, layer, showLoose });
    onClose();
  }

  function openCard(cardId: string, focusMatch: boolean) {
    // The reader asks the server where this search is printed in the card.
    onSelectCard(cardId, { query: trimmed, exact, focusMatch });
    onClose();
  }

  async function launchAllMatches() {
    if (launchBusy || trimmed.length < 2) return;
    const startKey = key;
    setLaunchBusy(true);
    setLaunchError("");
    try {
      const full = await fetchAllStudyItems({ ...modalFilters(trimmed, exact), sort: "book_order" });
      if (keyRef.current !== startKey) return;
      if (full.items.length === 0) throw new Error("There are no study items for this search.");
      onStartQueue({ title: exact ? `${trimmed} - Exact` : trimmed, items: full.items, index: 0, query: trimmed, exact });
      onClose();
    } catch (err) {
      setLaunchError(`The queue was not started: ${errorMessage(err, "request failed")}`);
    } finally {
      setLaunchBusy(false);
    }
  }

  const totals = current?.totals;
  const anyHits = !!totals && Object.values(totals).some((n) => n > 0);
  const totalFor = (layer: ResultLayer) => (totals ? (layer === "study" ? totals.study_items : totals[layer]) : 0);
  const figures = current ? current.results.figures.slice(0, FIGURE_PREVIEW) : [];
  const tables = current ? current.results.tables.slice(0, TABLE_PREVIEW) : [];
  const boxes = current ? current.results.boxes.slice(0, BOX_PREVIEW) : [];
  // What the server says about the search itself: why nothing matched, an acronym with two meanings, and how many
  // sections are looser mentions (the words without the term, or only its acronym in another sense). The count is
  // nearby + apart + other_sense; the rows are listed only in the Explorer.
  const notes = current?.expansion_notes || [];
  const looseTotal = current ? groupLooseMatches(current.related_context.loose_matches, current.match_summary).total : 0;

  function sectionHead(layer: ResultLayer, icon: React.ReactNode, title: string, shown: number) {
    const total = totalFor(layer);
    return (
      <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)] flex flex-wrap items-center justify-between gap-2 px-1">
        <span className="flex items-center gap-1.5">
          {icon} {title} (showing {shown} of {total})
        </span>
        {total > shown && (
          <button
            type="button"
            onClick={() => goExplorer(layer)}
            className="cursor-pointer py-1 text-[var(--primary)] hover:underline normal-case font-semibold"
          >
            See all {total} →
          </button>
        )}
      </div>
    );
  }

  return (
    <div
      ref={dialogRef}
      tabIndex={-1}
      className="fixed inset-0 z-50 flex items-start justify-center pt-10 sm:pt-16 px-3 bg-slate-950/55 backdrop-blur-[1px] outline-none"
      role="dialog"
      aria-modal="true"
      aria-label="Search Sutton"
    >
      <div className="w-full max-w-2xl rounded-2xl border border-[var(--border)] bg-[var(--surface)] shadow-2xl overflow-hidden">
        <div className="flex items-center gap-2 px-4 py-3 border-b border-[var(--border)]">
          <Search className="h-4 w-4 text-[var(--primary)] shrink-0" />
          <input
            ref={inputRef}
            value={query}
            maxLength={SEARCH_QUERY_MAX}
            aria-label="Search Sutton"
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && trimmed.length >= 2) {
                e.preventDefault();
                goExplorer();
              }
            }}
            placeholder="Search diseases, modalities (HRCT, CTPA), signs, or cutoffs..."
            className="w-full min-w-0 bg-transparent text-sm outline-none text-[var(--ink)] placeholder:text-[var(--ink-muted)]"
          />
          <button
            type="button"
            aria-pressed={exact}
            onClick={() => setExact((v) => !v)}
            className={`cursor-pointer shrink-0 rounded-lg border px-2 py-1 text-[11px] font-semibold ${
              exact
                ? "border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]"
                : "border-[var(--border)] text-[var(--ink-muted)]"
            }`}
          >
            Exact{exact ? ": On" : ""}
          </button>
          <button type="button" onClick={onClose} aria-label="Close search" className="cursor-pointer p-1 text-[var(--ink-muted)] hover:text-[var(--ink)]">
            <X className="h-4 w-4" />
          </button>
        </div>

        {current && (notes.length > 0 || looseTotal > 0) && (
          <div className="px-4 py-2 border-b border-[var(--border)] space-y-1 text-[11px] text-[var(--ink-muted)]">
            {notes.map((note, i) => (
              <p key={`${note}-${i}`} role="note">
                <span className="font-semibold text-[var(--amber)]">Note:</span> {note}
              </p>
            ))}
            {looseTotal > 0 && (
              <button
                type="button"
                onClick={() => goExplorer(undefined, true)}
                className="cursor-pointer py-1 text-left font-semibold text-[var(--primary)] hover:underline"
              >
                {pluralize(looseTotal, "looser mention")} (not the term itself, so not counted here): open them in the Topic Explorer →
              </button>
            )}
          </div>
        )}

        {/* Full Explorer & Queue Action Strip: shown whenever any layer has a match */}
        {current && totals && anyHits && (
          <div className="px-4 py-2.5 border-b border-[var(--border)] bg-[var(--surface-2)] space-y-2 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-[var(--ink-muted)]" role="status">
                <strong className="text-[var(--ink)]">{totals.study_items}</strong> study items across Vol 1 &amp; 2
                {current.expanded_terms.length > 1 && <span className="ml-1.5 text-[11px]">(+ aliases)</span>}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {totals.study_items > 0 && (
                  <button
                    type="button"
                    disabled={launchBusy}
                    onClick={() => void launchAllMatches()}
                    className="cursor-pointer inline-flex items-center gap-1 rounded-lg bg-[var(--primary)] px-2.5 py-1 text-[11px] font-semibold text-white disabled:opacity-60"
                  >
                    <Play className="h-3 w-3" /> {launchBusy ? "Building queue..." : `Study All ${totals.study_items}`}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => goExplorer()}
                  className="cursor-pointer inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] font-semibold text-[var(--primary)]"
                >
                  <span>Open Full Explorer</span>
                  <ArrowRight className="h-3 w-3" />
                </button>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="text-[var(--ink-muted)]">Full lists:</span>
              {LAYER_CHIPS.filter((c) => totalFor(c.key) > 0).map((c) => (
                <button
                  key={c.key}
                  type="button"
                  onClick={() => goExplorer(c.key)}
                  className="cursor-pointer rounded-md border border-[var(--border)] bg-[var(--surface)] px-2 py-1 font-semibold text-[var(--ink)] hover:border-[var(--primary)]"
                >
                  {c.label} <span className="font-mono-num text-[var(--primary)]">{totalFor(c.key)}</span>
                </button>
              ))}
            </div>
            {launchError && <ErrorNotice compact message={launchError} onRetry={() => void launchAllMatches()} />}
          </div>
        )}

        <div className="max-h-[66vh] overflow-y-auto p-3 sm:p-4 space-y-4">
          {trimmed.length < 2 ? (
            <p className="text-xs text-[var(--ink-muted)] text-center py-6">
              Type 2+ characters to search study cards, verbatim Sutton chunks, figures, tables, boxes &amp; flowcharts — press Enter for the full Topic Explorer.
            </p>
          ) : error ? (
            <ErrorNotice message={`The search failed, so no results are shown: ${error}`} onRetry={() => setRetryNonce((n) => n + 1)} />
          ) : !current ? (
            <p className="text-xs text-[var(--ink-muted)] text-center py-6" role="status">
              {loading ? "Searching Sutton 8e full index..." : "Preparing search..."}
            </p>
          ) : (
            <>
              {current.study_items.length > 0 && (
                <div className="space-y-1.5">
                  {sectionHead("study", <FileText className="h-3.5 w-3.5" />, "Study Deck & Source Sections", current.study_items.length)}
                  {current.study_items.map((c) => {
                    const sourceOnly = isSourceOnlyMatch(c);
                    return (
                      <button
                        key={c.card_id}
                        type="button"
                        onClick={() => openCard(c.card_id, sourceOnly)}
                        className="cursor-pointer w-full text-left rounded-xl border border-transparent hover:border-[var(--border)] hover:bg-[var(--surface-2)] px-3 py-2.5 transition"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-sm font-semibold text-[var(--ink)] min-w-0 break-words">{c.topic_title}</span>
                          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                            {c.is_raw_fallback && (
                              <span className="text-[10px] font-bold px-1.5 py-0.5 rounded border border-cyan-500/30 bg-cyan-500/10 text-cyan-700 dark:text-cyan-300">
                                Source
                              </span>
                            )}
                            {sourceOnly && !c.is_raw_fallback && (
                              <span className="text-[10px] font-bold px-1.5 py-0.5 rounded border border-cyan-500/30 bg-cyan-500/10 text-cyan-700 dark:text-cyan-300">
                                Matched in Verbatim Source
                              </span>
                            )}
                            {c.mastered && (
                              <span className="text-[10px] font-bold px-1.5 py-0.5 rounded border border-emerald-500/30 bg-[var(--accent-soft)] text-[var(--accent)]">
                                Mastered
                              </span>
                            )}
                            <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded border ${tierBadgeClass(c.tier)}`}>T{c.tier}</span>
                            <span className="font-mono-num text-[11px] text-[var(--ink-muted)]">
                              V{c.volume} · {c.chapter_id}
                            </span>
                          </div>
                        </div>
                        {c.snippet_text && <p className="text-xs text-[var(--ink-muted)] mt-1 line-clamp-2">{c.snippet_text}</p>}
                      </button>
                    );
                  })}
                </div>
              )}

              {totalFor("chunks") > 0 && (
                <div className="px-1 text-[11px] text-[var(--ink-muted)] flex flex-wrap items-center justify-between gap-2">
                  <span className="font-bold uppercase tracking-wider">Raw EPUB chunks: {totalFor("chunks")} hits (not previewed here)</span>
                  <button type="button" onClick={() => goExplorer("chunks")} className="cursor-pointer py-1 font-semibold text-[var(--primary)] hover:underline">
                    See all {totalFor("chunks")} →
                  </button>
                </div>
              )}

              {figures.length > 0 && (
                <div className="space-y-1.5">
                  {sectionHead("figures", <ImageIcon className="h-3.5 w-3.5" />, "Figures & Captions", figures.length)}
                  {figures.map((f) => {
                    const parentId = f.card_id;
                    const body = (
                      <>
                        <img src={`/media/${f.media_rel}`} alt={f.label} loading="lazy" className="h-12 w-12 rounded-lg object-cover bg-slate-900 shrink-0" />
                        <div className="min-w-0">
                          <div className="text-xs font-semibold text-[var(--ink)]">
                            {f.label} <span className="font-mono-num text-[var(--ink-muted)]">· V{f.volume} · {f.chapter_id}</span>
                          </div>
                          <p className="text-xs text-[var(--ink-muted)] line-clamp-2">{f.caption}</p>
                          {!parentId && <p className="text-[11px] font-semibold text-[var(--ink-muted)]">No linked study item: open the Figures list to view it.</p>}
                        </div>
                      </>
                    );
                    return parentId ? (
                      <button
                        key={f.figure_id}
                        type="button"
                        onClick={() => openCard(parentId, false)}
                        className="cursor-pointer w-full text-left rounded-xl border border-transparent hover:border-[var(--border)] hover:bg-[var(--surface-2)] px-3 py-2 flex items-center gap-3"
                      >
                        {body}
                      </button>
                    ) : (
                      <div key={f.figure_id} className="rounded-xl border border-dashed border-[var(--border)] px-3 py-2 flex items-center gap-3">
                        {body}
                      </div>
                    );
                  })}
                </div>
              )}

              {tables.length > 0 && (
                <div className="space-y-1.5">
                  {sectionHead("tables", <Table2 className="h-3.5 w-3.5" />, "Verbatim Tables", tables.length)}
                  {tables.map((t) => {
                    const parentId = t.card_id;
                    const body = (
                      <>
                        <span className="font-semibold text-[var(--ink)]">{t.caption || t.table_id}</span>
                        <span className="ml-2 font-mono-num text-[var(--ink-muted)]">V{t.volume} · {t.chapter_id}</span>
                        {!parentId && <span className="ml-2 font-semibold text-[var(--ink-muted)]">· no linked study item</span>}
                      </>
                    );
                    return parentId ? (
                      <button
                        key={t.table_id}
                        type="button"
                        onClick={() => openCard(parentId, false)}
                        className="cursor-pointer w-full text-left rounded-xl border border-transparent hover:border-[var(--border)] hover:bg-[var(--surface-2)] px-3 py-2 text-xs"
                      >
                        {body}
                      </button>
                    ) : (
                      <div key={t.table_id} className="rounded-xl border border-dashed border-[var(--border)] px-3 py-2 text-xs">
                        {body}
                      </div>
                    );
                  })}
                </div>
              )}

              {boxes.length > 0 && (
                <div className="space-y-1.5">
                  {sectionHead("boxes", <ListChecks className="h-3.5 w-3.5" />, "Sutton Boxes", boxes.length)}
                  {boxes.map((b) => {
                    const parentId = b.card_id;
                    const body = (
                      <>
                        <span className="font-semibold text-[var(--ink)]">
                          {b.label}: {b.title}
                        </span>
                        <span className="ml-2 font-mono-num text-[var(--ink-muted)]">V{b.volume} · {b.chapter_id}</span>
                        {!parentId && <span className="block text-[var(--ink)] mt-1">{b.snippet_text}</span>}
                      </>
                    );
                    return parentId ? (
                      <button
                        key={b.box_id}
                        type="button"
                        onClick={() => openCard(parentId, false)}
                        className="cursor-pointer w-full text-left rounded-xl border border-transparent hover:border-[var(--border)] hover:bg-[var(--surface-2)] px-3 py-2 text-xs"
                      >
                        {body}
                      </button>
                    ) : (
                      <div key={b.box_id} className="rounded-xl border border-dashed border-[var(--border)] px-3 py-2 text-xs">
                        {body}
                      </div>
                    );
                  })}
                </div>
              )}

              {current.results.flowcharts.length > 0 && (
                <div className="space-y-1.5">
                  {sectionHead("flowcharts", <GitBranch className="h-3.5 w-3.5" />, "Diagnostic Flowcharts", current.results.flowcharts.length)}
                  {current.results.flowcharts.map((fc) => (
                    <button
                      key={fc.figure_id}
                      type="button"
                      onClick={() => {
                        onOpenFlowchart(fc.figure_id);
                        onClose();
                      }}
                      className="cursor-pointer w-full text-left rounded-xl border border-transparent hover:border-[var(--border)] hover:bg-[var(--surface-2)] px-3 py-2 text-xs"
                    >
                      <span className="font-semibold text-[var(--ink)]">{fc.label}: {fc.entry_node}</span>
                      <span className="ml-2 font-mono-num text-[var(--ink-muted)]">{fc.chapter_id}</span>
                    </button>
                  ))}
                </div>
              )}

              {!anyHits && (
                <p className="text-xs text-[var(--ink-muted)] text-center py-6">
                  No matches found for &ldquo;{trimmed}&rdquo; in any layer. Try disabling Exact mode or checking spelling.
                </p>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
