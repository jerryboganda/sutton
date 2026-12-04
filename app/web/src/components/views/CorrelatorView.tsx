"use client";

import React, { useEffect, useRef, useState } from "react";
import { ArrowUpRight, Check, CheckCircle2, GitBranch, Play, Plus, Search } from "lucide-react";
import { apiFetch, errorMessage, SEARCH_QUERY_MAX, tierBadgeClass } from "@/lib/api";
import { clampText, STUDY_SET_NAME_MAX } from "@/lib/format";
import { useLatestRef } from "@/lib/hooks";
import type {
  CardOpenContext,
  CorrelatorEntity,
  CorrelatorEntityDetail,
  ProgressFlags,
  TopicQueueState,
} from "@/lib/types";
import { ErrorNotice } from "../ErrorNotice";
import { SaveStudySetForm, type SaveOutcome } from "../SaveStudySetForm";

const PAGE_SIZE = 60;
const MAX_PAGE = 200;

interface CorrelatorListResponse {
  entities: CorrelatorEntity[];
  total?: number;
}

export const CorrelatorView = React.memo(function CorrelatorView({
  progressOverrides,
  onOpenCard,
  onStartQueue,
}: {
  /** Mastered/bookmark changes made in the reader since the lists were loaded. */
  progressOverrides: Record<string, ProgressFlags>;
  onOpenCard: (cardId: string, ctx?: CardOpenContext) => void;
  onStartQueue: (queue: TopicQueueState) => void;
}) {
  const [entities, setEntities] = useState<CorrelatorEntity[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [lastPageFull, setLastPageFull] = useState(false);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState("");
  const [listNonce, setListNonce] = useState(0);
  const [moreBusy, setMoreBusy] = useState<"more" | "all" | null>(null);
  const [moreError, setMoreError] = useState("");
  const [stalled, setStalled] = useState(false);

  const [crossVolOnly, setCrossVolOnly] = useState(true);
  const [category, setCategory] = useState("");
  const [query, setQuery] = useState("");

  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [selected, setSelected] = useState<CorrelatorEntityDetail | null>(null);
  const [detailError, setDetailError] = useState("");
  const [saveOpen, setSaveOpen] = useState(false);
  const [savedMsg, setSavedMsg] = useState("");

  const listSeq = useRef(0);
  const detailSeq = useRef(0);
  const entitiesRef = useLatestRef(entities);
  const totalRef = useLatestRef(total);
  const selectedIdRef = useLatestRef(selectedId);

  function listParams(offset: number, limit: number): string {
    const params = new URLSearchParams({
      cross_volume_only: String(crossVolOnly),
      limit: String(limit),
      offset: String(offset),
    });
    if (category) params.set("category", category);
    if (query.trim()) params.set("q", query.trim());
    return params.toString();
  }

  async function loadEntity(id: number) {
    const seq = ++detailSeq.current;
    setSelectedId(id);
    setDetailError("");
    setSavedMsg("");
    setSaveOpen(false);
    try {
      const res = await apiFetch<CorrelatorEntityDetail>(`/api/correlator/${id}`);
      // Only the entity clicked last may fill the detail pane.
      if (seq !== detailSeq.current) return;
      setSelected(res);
    } catch (err) {
      if (seq !== detailSeq.current) return;
      setSelected(null);
      setDetailError(errorMessage(err, "This entity could not be loaded."));
    }
  }

  useEffect(() => {
    // Debounced and sequenced: a slower response for an earlier filter never replaces the current list.
    const id = ++listSeq.current;
    setListLoading(true);
    setListError("");
    setMoreError("");
    setStalled(false);
    const timer = window.setTimeout(async () => {
      try {
        const res = await apiFetch<CorrelatorListResponse>(`/api/correlator?${listParams(0, PAGE_SIZE)}`);
        if (id !== listSeq.current) return;
        setEntities(res.entities);
        setTotal(typeof res.total === "number" ? res.total : null);
        setLastPageFull(res.entities.length >= PAGE_SIZE);
        if (res.entities.length > 0 && selectedIdRef.current === null) void loadEntity(res.entities[0].entity_id);
      } catch (err) {
        if (id !== listSeq.current) return;
        setEntities([]);
        setTotal(null);
        setLastPageFull(false);
        setListError(errorMessage(err, "The entity list could not be loaded."));
      } finally {
        if (id === listSeq.current) setListLoading(false);
      }
    }, 200);
    return () => window.clearTimeout(timer);
  }, [crossVolOnly, category, query, listNonce]);

  async function loadMore(all: boolean) {
    if (moreBusy) return;
    const id = listSeq.current;
    setMoreBusy(all ? "all" : "more");
    setMoreError("");
    setStalled(false);
    try {
      let list = entitiesRef.current;
      let knownTotal = totalRef.current;
      for (let round = 0; round < 200; round += 1) {
        const limit = all ? MAX_PAGE : PAGE_SIZE;
        const res = await apiFetch<CorrelatorListResponse>(`/api/correlator?${listParams(list.length, limit)}`);
        if (id !== listSeq.current) return;
        const seen = new Set(list.map((e) => e.entity_id));
        const fresh = res.entities.filter((e) => !seen.has(e.entity_id));
        list = fresh.length > 0 ? [...list, ...fresh] : list;
        if (typeof res.total === "number") knownTotal = res.total;
        const pageFull = res.entities.length >= limit;
        setEntities(list);
        setTotal(knownTotal);
        setLastPageFull(pageFull);
        const complete = knownTotal !== null ? list.length >= knownTotal : !pageFull;
        if (complete) break;
        if (fresh.length === 0) {
          // More are expected but none arrived: say so instead of presenting the list as complete.
          setStalled(true);
          break;
        }
        if (!all) break;
      }
    } catch (err) {
      if (id !== listSeq.current) return;
      setMoreError(errorMessage(err, "request failed"));
    } finally {
      setMoreBusy(null);
    }
  }

  const detail = selected && selected.entity.entity_id === selectedId ? selected : null;
  const isMastered = (cardId: string, fromServer?: boolean) => progressOverrides[cardId]?.mastered ?? !!fromServer;
  const masteredCount = detail ? detail.cards.filter((c) => isMastered(c.card_id, c.mastered)).length : 0;
  const hasMore = total !== null ? entities.length < total : lastPageFull;

  function queueFor(d: CorrelatorEntityDetail, index: number): TopicQueueState {
    return {
      title: d.entity.display_name,
      items: d.cards.map((c) => ({
        card_id: c.card_id,
        chapter_id: c.chapter_id,
        chapter_title: c.chapter_title,
        volume: c.volume,
        tier: c.tier,
        topic_title: c.topic_title,
        mastered: isMastered(c.card_id, c.mastered),
        bookmarked: progressOverrides[c.card_id]?.bookmarked ?? !!c.bookmarked,
      })),
      index,
      query: d.entity.display_name,
    };
  }

  function handleSaved(outcome: SaveOutcome) {
    const base =
      outcome.mode === "merged"
        ? `Merged: set now has ${outcome.itemCount} items`
        : outcome.mode === "replaced"
          ? `Replaced with ${outcome.requested} cards`
          : `Saved ${outcome.requested} cards`;
    setSavedMsg(outcome.skipped > 0 ? `${base} (${outcome.skipped} skipped: not found)` : base);
    setSaveOpen(false);
  }

  return (
    <div className="space-y-4 pb-8">
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold flex items-center gap-2">
            <GitBranch className="h-5 w-5 text-[var(--primary)]" />
            Cross-Volume Disease, Sign & Lexicon Correlator
          </h1>
          <p className="text-xs text-[var(--ink-muted)] mt-0.5">
            See every chapter in Vol 1 and Vol 2 covering the same pathology, sign, or staging system.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="h-3.5 w-3.5 text-[var(--ink-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              maxLength={SEARCH_QUERY_MAX}
              aria-label="Filter entities by name"
              placeholder="Filter entity..."
              className="rounded-xl border border-[var(--border)] bg-[var(--bg)] pl-8 pr-3 py-1.5 text-xs outline-none focus:ring-2 focus:ring-[var(--primary)]"
            />
          </div>
          <select
            aria-label="Entity category"
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            className="max-w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs outline-none"
          >
            <option value="">All Entities (a name filter also searches Modalities)</option>
            <option value="disease">Diseases</option>
            <option value="sign">Signs</option>
            <option value="lexicon">Staging / Lexicons</option>
            <option value="modality">Modalities (HRCT, MRI, US...)</option>
          </select>
          <label className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-semibold">
            <input type="checkbox" checked={crossVolOnly} onChange={(e) => setCrossVolOnly(e.target.checked)} className="accent-[var(--primary)]" />
            <span>Spans Vol 1 & Vol 2</span>
          </label>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-[360px_1fr] gap-4">
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-3 max-h-[68vh] overflow-y-auto space-y-1.5">
          {listError ? (
            <ErrorNotice compact message={listError} onRetry={() => setListNonce((n) => n + 1)} />
          ) : listLoading ? (
            <p className="text-xs text-[var(--ink-muted)] text-center py-8" role="status">
              Loading entities...
            </p>
          ) : entities.length === 0 ? (
            <p className="text-xs text-[var(--ink-muted)] text-center py-8">
              {crossVolOnly
                ? "Cross-volume links expand automatically as Vol 2 chapters finish synthesis. Uncheck 'Spans Vol 1 & Vol 2' to browse current entities."
                : "No entities matched your filter."}
            </p>
          ) : (
            <>
              <p className="px-1 text-[11px] text-[var(--ink-muted)]" role="status" aria-live="polite">
                {total !== null ? (
                  <>
                    Showing <strong className="font-mono-num text-[var(--ink)]">{entities.length}</strong> of{" "}
                    <strong className="font-mono-num text-[var(--ink)]">{total}</strong> entities
                  </>
                ) : (
                  <>
                    Showing the first <strong className="font-mono-num text-[var(--ink)]">{entities.length}</strong> entities
                    {lastPageFull ? " (more may exist: load more)" : ""}
                  </>
                )}
              </p>
              {entities.map((e) => (
                <button
                  key={e.entity_id}
                  type="button"
                  aria-current={selectedId === e.entity_id ? "true" : undefined}
                  onClick={() => void loadEntity(e.entity_id)}
                  className={`cursor-pointer w-full text-left rounded-xl border p-2.5 transition ${
                    selectedId === e.entity_id
                      ? "border-[var(--primary)] bg-[var(--primary-soft)]"
                      : "border-transparent hover:border-[var(--border)] hover:bg-[var(--surface-2)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold text-[var(--ink)]">{e.display_name}</span>
                    <span className="text-[10px] uppercase font-semibold text-[var(--primary)]">{e.category}</span>
                  </div>
                  <div className="text-[11px] font-mono-num text-[var(--ink-muted)] mt-1">
                    {e.chapter_count} ch · V1:{e.vol1_count} / V2:{e.vol2_count} cards
                  </div>
                </button>
              ))}
              {moreError && <ErrorNotice compact message={`More entities could not be loaded: ${moreError}`} onRetry={() => void loadMore(false)} />}
              {stalled && !moreError && (
                <ErrorNotice
                  compact
                  message="The server returned no further entities although more are expected."
                  onRetry={() => void loadMore(false)}
                />
              )}
              {hasMore && (
                <div className="flex flex-wrap items-center justify-center gap-2 pt-1 text-xs">
                  <button
                    type="button"
                    disabled={!!moreBusy}
                    onClick={() => void loadMore(false)}
                    className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] px-3 py-1.5 font-semibold disabled:opacity-50"
                  >
                    {moreBusy === "more" ? "Loading..." : "Load more"}
                  </button>
                  <button
                    type="button"
                    disabled={!!moreBusy}
                    onClick={() => void loadMore(true)}
                    className="cursor-pointer rounded-xl border border-[var(--primary)] bg-[var(--surface)] px-3 py-1.5 font-semibold text-[var(--primary)] disabled:opacity-50"
                  >
                    {moreBusy === "all" ? "Loading all..." : total !== null ? `Load all ${total}` : "Load all"}
                  </button>
                </div>
              )}
            </>
          )}
        </div>

        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 sm:p-5 min-w-0">
          {detailError ? (
            <ErrorNotice message={detailError} onRetry={() => selectedId !== null && void loadEntity(selectedId)} />
          ) : detail ? (
            <div className="space-y-4">
              <div className="border-b border-[var(--border)] pb-3 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <span className="text-[10px] font-bold uppercase tracking-wider text-[var(--primary)] break-all">
                    {detail.entity.category} · Canonical key: {detail.entity.canonical_key}
                  </span>
                  <h2 className="text-lg font-bold mt-0.5 break-words">{detail.entity.display_name}</h2>
                  <p className="text-[11px] text-[var(--ink-muted)]" role="status">
                    All {detail.cards.length} linked cards shown · {masteredCount} mastered
                  </p>
                </div>
                {detail.cards.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onStartQueue(queueFor(detail, 0))}
                      className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-3 py-1.5 text-xs font-semibold text-white"
                    >
                      <Play className="h-3.5 w-3.5" /> Study All {detail.cards.length}
                    </button>
                    <button
                      type="button"
                      aria-expanded={saveOpen}
                      onClick={() => setSaveOpen((v) => !v)}
                      className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-semibold"
                    >
                      {savedMsg ? <Check className="h-3.5 w-3.5 text-[var(--accent)]" /> : <Plus className="h-3.5 w-3.5 text-[var(--primary)]" />}
                      <span role="status">{savedMsg || "Save Study Set"}</span>
                    </button>
                  </div>
                )}
              </div>

              {saveOpen && (
                <SaveStudySetForm
                  defaultName={clampText(detail.entity.display_name, STUDY_SET_NAME_MAX)}
                  query={detail.entity.display_name}
                  variants={[
                    {
                      key: "cards",
                      label: `Save ${detail.cards.length} Cards`,
                      getItemIds: async () => detail.cards.map((c) => c.card_id),
                    },
                  ]}
                  onSaved={handleSaved}
                  onCancel={() => setSaveOpen(false)}
                />
              )}

              {detail.cards.length === 0 ? (
                <p className="text-xs text-[var(--ink-muted)] text-center py-8">No synthesized cards are linked to this entity yet.</p>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {detail.cards.map((c) => (
                    <button
                      key={c.card_id}
                      type="button"
                      onClick={() => onOpenCard(c.card_id)}
                      className="cursor-pointer text-left rounded-xl border border-[var(--border)] hover:border-[var(--primary)] bg-[var(--surface-2)] p-3.5 transition"
                    >
                      <div className="flex items-center justify-between gap-2 text-[11px]">
                        <span className="font-mono-num font-bold text-[var(--primary)]">
                          Vol {c.volume} · {c.chapter_id}
                        </span>
                        <span className="flex items-center gap-1.5">
                          {isMastered(c.card_id, c.mastered) && (
                            <span title="Mastered">
                              <CheckCircle2 className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                              <span className="sr-only">Mastered</span>
                            </span>
                          )}
                          <span className={`px-1.5 py-0.5 rounded border font-bold ${tierBadgeClass(c.tier)}`}>T{c.tier}</span>
                        </span>
                      </div>
                      <div className="text-sm font-bold text-[var(--ink)] mt-1 flex items-center justify-between gap-2">
                        <span>{c.topic_title}</span>
                        <ArrowUpRight className="h-4 w-4 shrink-0 text-[var(--primary)]" />
                      </div>
                      <div className="text-xs text-[var(--ink-muted)] mt-0.5">{c.chapter_title}</div>
                    </button>
                  ))}
                </div>
              )}
            </div>
          ) : selectedId !== null ? (
            <p className="text-xs text-[var(--ink-muted)] text-center py-12" role="status">
              Loading the cross-volume map...
            </p>
          ) : (
            <p className="text-xs text-[var(--ink-muted)] text-center py-12">Select a disease, sign, or lexicon on the left to trace its cross-volume map.</p>
          )}
        </div>
      </div>
    </div>
  );
});
