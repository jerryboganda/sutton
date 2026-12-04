"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen,
  Bookmark,
  Check,
  Compass,
  Download,
  FileText,
  GitBranch,
  Image as ImageIcon,
  Layers,
  ListChecks,
  Play,
  Plus,
  Printer,
  Search,
  Table2,
  Timer,
  type LucideIcon,
} from "lucide-react";
import { apiDownload, apiFetch, errorMessage, SEARCH_QUERY_MAX, tierBadgeClass } from "@/lib/api";
import { clampText, dossierFileName, groupLooseMatches, mergeById, pluralize, scopeLabel, STUDY_SET_NAME_MAX } from "@/lib/format";
import { useLatestRef } from "@/lib/hooks";
import { isSourceOnlyMatch } from "@/lib/queue";
import { buildDossierUrl, searchSignature, type SearchFilters } from "@/lib/requests";
import { fetchAllStudyItems, fetchSearch, type FullStudyResult } from "@/lib/search";
import type {
  CardOpenContext,
  ChapterSummary,
  ExplorerLaunch,
  ProgressFlags,
  RelatedChapterCard,
  ResultLayer,
  SearchResponse,
  TopicLaunchParams,
  TopicQueueItem,
  TopicQueueState,
} from "@/lib/types";
import { ErrorNotice } from "../ErrorNotice";
import { ImageLightbox } from "../ImageLightbox";
import { SaveStudySetForm, type SaveOutcome } from "../SaveStudySetForm";
import { MasteredTick, VERBATIM_BADGE } from "./explorer/badges";
import { BookmarksPanel } from "./explorer/BookmarksPanel";
import { LayerStatus } from "./explorer/LayerStatus";
import { LooseMatchesPanel } from "./explorer/LooseMatchesPanel";
import { RelatedPanel } from "./explorer/RelatedPanel";
import { StudySetsPanel } from "./explorer/StudySetsPanel";

type ExplorerTab = "search" | "sets" | "bookmarks";
type HitLayer = Exclude<ResultLayer, "study">;

const PAGE_SIZE = 50;
const MORE_SIZE = 100;
const TERM_PREVIEW = 8;

const LAYERS: { key: ResultLayer; label: string; noun: string; icon: LucideIcon }[] = [
  { key: "study", label: "Complete Study Deck", noun: "study items", icon: BookOpen },
  { key: "cards", label: "Study Cards", noun: "synthesized card hits", icon: Layers },
  { key: "chunks", label: "Raw EPUB Chunks", noun: "raw chunk hits", icon: FileText },
  { key: "figures", label: "Figures", noun: "figure hits", icon: ImageIcon },
  { key: "tables", label: "Tables", noun: "table hits", icon: Table2 },
  { key: "boxes", label: "Boxes", noun: "box hits", icon: ListChecks },
  { key: "flowcharts", label: "Flowcharts", noun: "flowchart hits", icon: GitBranch },
];

const HIT_ID_FIELD: Record<HitLayer, string> = {
  cards: "card_id",
  chunks: "chunk_id",
  figures: "figure_id",
  tables: "table_id",
  boxes: "box_id",
  flowcharts: "figure_id",
};

function layerLength(data: SearchResponse, key: ResultLayer): number {
  return key === "study" ? data.study_items.length : data.results[key].length;
}

function layerTotal(data: SearchResponse, key: ResultLayer): number {
  return key === "study" ? data.totals.study_items : data.totals[key];
}

/** Append one more page of a single layer; rows already present are dropped and only that layer's total is updated. */
function appendPage(prev: SearchResponse, key: ResultLayer, res: SearchResponse): { data: SearchResponse; added: number } {
  const nextTotal = (reported: number | undefined, loaded: number, before: number) =>
    Math.max(loaded, typeof reported === "number" && reported > 0 ? reported : before);
  if (key === "study") {
    const merged = mergeById(prev.study_items, res.study_items, (x) => x.card_id);
    return {
      added: merged.added,
      data: {
        ...prev,
        study_items: merged.items,
        totals: {
          ...prev.totals,
          study_items: nextTotal(res.totals?.study_items, merged.items.length, prev.totals.study_items),
        },
      },
    };
  }
  const field = HIT_ID_FIELD[key];
  const merged = mergeById<object>(prev.results[key], res.results[key], (item) =>
    String((item as Record<string, unknown>)[field])
  );
  return {
    added: merged.added,
    data: {
      ...prev,
      results: { ...prev.results, [key]: merged.items } as SearchResponse["results"],
      totals: { ...prev.totals, [key]: nextTotal(res.totals?.[key], merged.items.length, prev.totals[key]) },
    },
  };
}

/** A hit with no parent card or packet: its text stays readable and its chapter can still be opened. */
function ParentlessActions({ chapterId, onOpenChapter }: { chapterId: string; onOpenChapter: (chapterId: string) => void }) {
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px]">
      <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-semibold text-[var(--ink-muted)]">No linked study item</span>
      <button
        type="button"
        onClick={() => onOpenChapter(chapterId)}
        className="cursor-pointer py-1 font-semibold text-[var(--primary)] hover:underline"
      >
        Browse chapter {chapterId} in the Reader →
      </button>
    </div>
  );
}

export const TopicExplorerView = React.memo(function TopicExplorerView({
  active,
  launch,
  onLaunchConsumed,
  progressOverrides,
  onOpenCard,
  onOpenChapter,
  onStartQueue,
  onLaunchFsrs,
  onLaunchToacs,
  onOpenFlowchart,
}: {
  /** False while another tab is shown: the view stays mounted with its query, filters, pages and scroll. */
  active: boolean;
  /** One-shot request from the search modal. */
  launch: ExplorerLaunch | null;
  onLaunchConsumed: () => void;
  /** Mastered/bookmark changes made in the reader since the lists were loaded. */
  progressOverrides: Record<string, ProgressFlags>;
  onOpenCard: (cardId: string, ctx?: CardOpenContext) => void;
  onOpenChapter: (chapterId: string) => void;
  onStartQueue: (queue: TopicQueueState, opts?: { focusMatch?: boolean }) => void;
  onLaunchFsrs: (params: TopicLaunchParams) => void;
  onLaunchToacs: (params: TopicLaunchParams) => void;
  onOpenFlowchart: (figureId: string) => void;
}) {
  const [subTab, setSubTab] = useState<ExplorerTab>("search");
  const [visitedTabs, setVisitedTabs] = useState<Record<ExplorerTab, boolean>>({ search: true, sets: false, bookmarks: false });
  const [query, setQuery] = useState("");
  const [exact, setExact] = useState(false);
  const [volume, setVolume] = useState<string>("");
  const [tier, setTier] = useState<string>("");
  const [chapterId, setChapterId] = useState<string>("");
  const [sort, setSort] = useState<"relevance" | "book_order">("book_order");
  const [layer, setLayer] = useState<ResultLayer>("study");

  const [data, setData] = useState<SearchResponse | null>(null);
  const [dataSig, setDataSig] = useState("");
  const [searchError, setSearchError] = useState("");
  const [searchNonce, setSearchNonce] = useState(0);
  const [layerBusy, setLayerBusy] = useState<Partial<Record<ResultLayer, "more" | "all">>>({});
  const [layerError, setLayerError] = useState<Partial<Record<ResultLayer, string>>>({});
  const [layerStalled, setLayerStalled] = useState<Partial<Record<ResultLayer, boolean>>>({});

  const [showContext, setShowContext] = useState(false);
  const [showLoose, setShowLoose] = useState(false);
  // Nonce of the launch that asked for the looser mentions; 0 = none.
  const [looseReveal, setLooseReveal] = useState(0);
  const [showAllTerms, setShowAllTerms] = useState(false);
  const [zoomFig, setZoomFig] = useState<{ label: string; caption: string; media_rel: string } | null>(null);
  const [chapters, setChapters] = useState<ChapterSummary[]>([]);
  const [chaptersError, setChaptersError] = useState("");
  const [chaptersNonce, setChaptersNonce] = useState(0);
  const [saveOpen, setSaveOpen] = useState(false);
  const [saveDoneMsg, setSaveDoneMsg] = useState("");
  // The slot says where the failed control is ("panel", "related" or "row:<key>"), so the message is shown there.
  const [actionError, setActionError] = useState<{ slot: string; message: string } | null>(null);
  const [busyAction, setBusyAction] = useState("");

  const filters: SearchFilters = { query, exact, volume, tier, chapterId, sort };
  const sig = searchSignature(filters);
  const trimmed = query.trim();
  // Results are shown only while they belong to the text and filters currently on screen.
  const current = data && dataSig === sig ? data : null;
  const label = scopeLabel({ query: trimmed, volume, tier, chapterId, exact });

  const searchSeq = useRef(0);
  const dataRef = useRef<SearchResponse | null>(null);
  const busyRef = useRef("");
  const fullCache = useRef<{ key: string; promise: Promise<FullStudyResult> } | null>(null);
  const looseToggleRef = useRef<HTMLButtonElement>(null);
  const sigRef = useLatestRef(sig);
  const layerBusyRef = useLatestRef(layerBusy);

  function selectSubTab(next: ExplorerTab) {
    setVisitedTabs((prev) => (prev[next] ? prev : { ...prev, [next]: true }));
    setSubTab(next);
  }

  useEffect(() => {
    if (!launch) return;
    setQuery(launch.query.slice(0, SEARCH_QUERY_MAX));
    if (launch.exact !== undefined) setExact(launch.exact);
    if (launch.layer) setLayer(launch.layer);
    if (launch.showLoose) {
      setShowLoose(true);
      setLooseReveal(launch.nonce);
    }
    // The modal searched without filters: clear leftovers so the Explorer shows the same matches.
    setVolume("");
    setTier("");
    setChapterId("");
    selectSubTab("search");
    onLaunchConsumed();
  }, [launch]);

  useEffect(() => {
    let cancelled = false;
    setChaptersError("");
    apiFetch<{ chapters: ChapterSummary[] }>("/api/chapters")
      .then((res) => {
        if (!cancelled) setChapters(res.chapters);
      })
      .catch((err) => {
        if (!cancelled) setChaptersError(errorMessage(err, "The chapter list could not be loaded."));
      });
    return () => {
      cancelled = true;
    };
  }, [chaptersNonce]);

  useEffect(() => {
    // A new id drops the previous search and every "load more" page still in flight for it.
    const id = ++searchSeq.current;
    fullCache.current = null;
    setLayerBusy({});
    setLayerError({});
    setLayerStalled({});
    setActionError(null);
    setSaveOpen(false);
    setSearchError("");
    if (trimmed.length < 2) {
      dataRef.current = null;
      setData(null);
      setDataSig("");
      return;
    }
    const timer = window.setTimeout(async () => {
      try {
        const normalized = await fetchSearch(filters, { limit: PAGE_SIZE, offset: 0 });
        if (id !== searchSeq.current) return;
        dataRef.current = normalized;
        setData(normalized);
        setDataSig(sig);
        setSaveDoneMsg("");
        setShowAllTerms(false);
      } catch (err) {
        if (id !== searchSeq.current) return;
        dataRef.current = null;
        setData(null);
        setDataSig("");
        setSearchError(errorMessage(err, "The search request failed."));
      }
    }, 200);
    return () => window.clearTimeout(timer);
  }, [sig, searchNonce]);

  // The complete study list carries each item's mastered and bookmark flags. Once progress changes, a cached copy
  // is out of date, so the next queue or saved set fetches it again.
  useEffect(() => {
    fullCache.current = null;
  }, [progressOverrides]);

  async function loadLayer(key: ResultLayer, mode: "more" | "all") {
    const base = dataRef.current;
    if (!base || dataSig !== sig || layerBusyRef.current[key]) return;
    const id = searchSeq.current;
    const startSig = sig;
    setLayerBusy((p) => ({ ...p, [key]: mode }));
    setLayerError((p) => ({ ...p, [key]: "" }));
    setLayerStalled((p) => ({ ...p, [key]: false }));
    try {
      // scope restricts the returned arrays to this layer; study items page with any scope.
      const res = await fetchSearch(filters, {
        scope: key === "study" ? "cards" : key,
        offset: layerLength(base, key),
        limit: mode === "all" ? 0 : MORE_SIZE,
      });
      if (id !== searchSeq.current || sigRef.current !== startSig) return;
      const latest = dataRef.current;
      if (!latest) return;
      const { data: next, added } = appendPage(latest, key, res);
      dataRef.current = next;
      setData(next);
      if (added === 0 && layerLength(next, key) < layerTotal(next, key)) {
        setLayerStalled((p) => ({ ...p, [key]: true }));
      }
    } catch (err) {
      if (id !== searchSeq.current) return;
      setLayerError((p) => ({ ...p, [key]: errorMessage(err, "request failed") }));
    } finally {
      if (id === searchSeq.current) {
        setLayerBusy((p) => {
          const next = { ...p };
          delete next[key];
          return next;
        });
      }
    }
  }

  /** Every study item of the current search (not just the loaded page), fetched once per search. */
  function fetchFull(): Promise<FullStudyResult> {
    const key = `${sig}#${searchSeq.current}`;
    if (fullCache.current && fullCache.current.key === key) return fullCache.current.promise;
    const promise = fetchAllStudyItems(filters);
    fullCache.current = { key, promise };
    promise.catch(() => {
      if (fullCache.current && fullCache.current.promise === promise) fullCache.current = null;
    });
    return promise;
  }

  /** One action at a time. `slot` names the place of the control that started it; a failure is shown there. */
  async function runAction(name: string, fn: () => Promise<void>, slot = "panel") {
    if (busyRef.current) return;
    busyRef.current = name;
    setBusyAction(name);
    setActionError(null);
    try {
      await fn();
    } catch (err) {
      setActionError({ slot, message: errorMessage(err, "The action could not be completed.") });
    } finally {
      busyRef.current = "";
      setBusyAction("");
    }
  }

  function relatedAsItems(related: RelatedChapterCard[]): TopicQueueItem[] {
    return related.map((rc) => ({ ...rc, match_sources: ["related_chapter"] }));
  }

  function startTopicQueue(includeRelated: boolean) {
    const startSig = sig;
    void runAction(
      includeRelated ? "queue-related" : "queue",
      async () => {
        const full = await fetchFull();
        if (sigRef.current !== startSig) return;
        const items = includeRelated ? mergeById(full.items, relatedAsItems(full.related), (x) => x.card_id).items : full.items;
        if (items.length === 0) throw new Error("There are no study items for this search.");
        onStartQueue({
          title: includeRelated ? `${label} (+ Related Chapters)` : label,
          items,
          index: 0,
          query: trimmed,
          exact,
        });
      },
      includeRelated ? "related" : "panel"
    );
  }

  /** Returns false when another action is still running, so the caller can say that nothing was started. */
  function startQueueWithExtras(extras: TopicQueueItem[], suffix: string): boolean {
    if (busyRef.current) return false;
    const startSig = sig;
    void runAction(
      "queue-extras",
      async () => {
        const full = await fetchFull();
        if (sigRef.current !== startSig) return;
        const items = mergeById(full.items, extras, (x) => x.card_id).items;
        onStartQueue({ title: `${label} (+ ${suffix})`, items, index: 0, query: trimmed, exact });
      },
      "related"
    );
    return true;
  }

  /**
   * Open a hit inside the full topic queue (positioned at its card) so J / K keep working. Either way the reader
   * gets the search the hit belongs to, and marks where it is printed in the card.
   * `rowKey` identifies the clicked row, so a failure is reported on that row and not at the top of the page.
   */
  function openInQueue(cardId: string, focusMatch: boolean, rowKey: string) {
    const startSig = sig;
    void runAction(
      `open:${cardId}`,
      async () => {
        const full = await fetchFull();
        if (sigRef.current !== startSig) return;
        const idx = full.items.findIndex((x) => x.card_id === cardId);
        if (idx !== -1) {
          onStartQueue({ title: label, items: full.items, index: idx, query: trimmed, exact }, { focusMatch });
        } else {
          onOpenCard(cardId, { query: trimmed, exact, focusMatch });
        }
      },
      `row:${rowKey}`
    );
  }

  /** The failure of a hit click, next to the row that was clicked. */
  function rowError(rowKey: string, retry: () => void) {
    if (!actionError || actionError.slot !== `row:${rowKey}`) return null;
    return <ErrorNotice compact message={`This item could not be opened: ${actionError.message}`} onRetry={retry} />;
  }

  function exportDossier() {
    void runAction("dossier", async () => {
      await apiDownload(buildDossierUrl({ q: trimmed, exact, volume, tier, chapterId }, "md"), dossierFileName(label));
    });
  }

  function handleSaved(outcome: SaveOutcome) {
    const base =
      outcome.mode === "merged"
        ? `Merged into "${outcome.name}": the set now has ${outcome.itemCount} items`
        : outcome.mode === "replaced"
          ? `Replaced "${outcome.name}" with ${outcome.requested} items`
          : `Saved ${outcome.requested} items to "${outcome.name}"`;
    setSaveDoneMsg(outcome.skipped > 0 ? `${base} (${outcome.skipped} ids skipped: not found in the knowledge base)` : base);
    setSaveOpen(false);
  }

  function changeVolume(next: string) {
    setVolume(next);
    if (next && chapterId) {
      const ch = chapters.find((c) => c.chapter_id === chapterId);
      if (ch && String(ch.volume) !== next) setChapterId("");
    }
  }

  const launchScope: TopicLaunchParams = {
    q: trimmed,
    exact,
    volume: volume ? Number(volume) : undefined,
    tier: tier ? Number(tier) : undefined,
    chapterId: chapterId || undefined,
  };

  const totals = current?.totals;
  const primaryIds = useMemo(() => new Set(current ? current.all_study_item_ids : []), [current?.all_study_item_ids]);
  const chapterVolumes = useMemo(() => Array.from(new Set(chapters.map((c) => c.volume))).sort((a, b) => a - b), [chapters]);
  const isMastered = (id: string, fromServer?: boolean) => progressOverrides[id]?.mastered ?? !!fromServer;
  const hasFilters = !!(volume || tier || chapterId || exact);
  const anyHits = !!totals && Object.values(totals).some((n) => n > 0);
  const openingId = busyAction.startsWith("open:") ? busyAction.slice(5) : "";
  const relatedCards = current?.related_context.related_chapter_cards || [];
  const relatedTotal = Math.max(current?.related_context.related_total ?? 0, relatedCards.length);
  const entities = current?.related_context.correlator_entities || [];
  // The search sends a preview of the linked entities and says how many match in all.
  const entityTotal = Math.max(current?.related_context.correlator_total ?? 0, entities.length);
  // Not hits: the words of a multi-word term without the term itself, or only its acronym in another sense.
  // Listed apart (nearby + apart + other_sense, plus any kind this client does not know) and never queued.
  const looseGroups = useMemo(
    () => groupLooseMatches(current?.related_context.loose_matches, current?.match_summary),
    [current?.related_context.loose_matches, current?.match_summary]
  );

  function revealLoose() {
    setShowLoose(true);
    const toggle = looseToggleRef.current;
    if (!toggle) return;
    toggle.focus({ preventScroll: true });
    toggle.scrollIntoView({ block: "center" });
  }

  // Opened from the search modal's "looser mentions" line: once the results are in, bring that section into view.
  const handledLooseReveal = useRef(0);
  useEffect(() => {
    if (looseReveal === handledLooseReveal.current || !current || !active || subTab !== "search") return;
    handledLooseReveal.current = looseReveal;
    if (looseGroups.total > 0) revealLoose();
  }, [looseReveal, current, active, subTab]);

  function statusFor(key: ResultLayer, position: "top" | "bottom") {
    if (!current) return null;
    const meta = LAYERS.find((l) => l.key === key);
    return (
      <LayerStatus
        noun={meta ? meta.noun : "results"}
        shown={layerLength(current, key)}
        total={layerTotal(current, key)}
        busy={layerBusy[key] || null}
        error={layerError[key] || ""}
        stalled={!!layerStalled[key]}
        pageSize={MORE_SIZE}
        onMore={() => void loadLayer(key, "more")}
        onAll={() => void loadLayer(key, "all")}
        position={position}
      />
    );
  }

  function emptyLayer(noun: string) {
    return (
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center text-xs text-[var(--ink-muted)]">
        No {noun} for &ldquo;{trimmed}&rdquo;{hasFilters ? " with the current filters" : ""}.
      </div>
    );
  }

  return (
    <div className="space-y-4 pb-12">
      {/* Header & Top Mode Switch */}
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold flex items-center gap-2">
            <Compass className="h-5 w-5 text-[var(--primary)]" /> Cross-Volume Topic Explorer & Study Sets
          </h1>
          <p className="text-xs text-[var(--ink-muted)] mt-0.5">
            Searches every layer of Vol 1 &amp; Vol 2 with radiology alias expansion: synthesized cards, verbatim EPUB chunks, tables, boxes, figures and flowcharts. Each list states how many of its matches are shown.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {(
            [
              ["search", "Topic Search", Search],
              ["sets", "Saved Study Sets", ListChecks],
              ["bookmarks", "Bookmarks", Bookmark],
            ] as const
          ).map(([id, tabLabel, Icon]) => (
            <button
              key={id}
              type="button"
              aria-pressed={subTab === id}
              onClick={() => selectSubTab(id)}
              className={`cursor-pointer inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-semibold transition ${
                subTab === id
                  ? "bg-[var(--primary)] text-white"
                  : "bg-[var(--surface-2)] text-[var(--ink-muted)] hover:text-[var(--ink)]"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              <span>{tabLabel}</span>
            </button>
          ))}
        </div>
      </div>

      {/* TAB 1: TOPIC SEARCH (kept mounted so query, filters, loaded pages and layer survive sub-tab switches) */}
      <div hidden={subTab !== "search"} className="space-y-4">
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-3">
          <div className="flex flex-col md:flex-row gap-2.5">
            <div className="relative flex-1 min-w-0">
              <Search className="h-4 w-4 text-[var(--primary)] absolute left-3.5 top-1/2 -translate-y-1/2" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                maxLength={SEARCH_QUERY_MAX}
                aria-label="Search topic across both volumes"
                placeholder="Search any topic across both volumes (e.g. HRCT, PE, TB, cholangiocarcinoma, osteomyelitis)..."
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] pl-10 pr-3 py-2.5 text-sm outline-none focus:ring-2 focus:ring-[var(--primary)]"
              />
            </div>

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <button
                type="button"
                aria-pressed={exact}
                onClick={() => setExact((v) => !v)}
                className={`cursor-pointer rounded-xl border px-3 py-2 font-semibold transition ${
                  exact
                    ? "border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]"
                    : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--ink-muted)]"
                }`}
              >
                Exact Literal{exact ? ": On" : ""}
              </button>
              <select
                aria-label="Volume filter"
                value={volume}
                onChange={(e) => changeVolume(e.target.value)}
                className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-2 font-semibold"
              >
                <option value="">Vol 1 &amp; Vol 2</option>
                <option value="1">Vol 1 Only</option>
                <option value="2">Vol 2 Only</option>
              </select>
              <select
                aria-label="Tier filter"
                value={tier}
                onChange={(e) => setTier(e.target.value)}
                className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-2 font-semibold"
              >
                <option value="">All Tiers</option>
                <option value="1">Tier 1 Core</option>
                <option value="2">Tier 2 Moderate</option>
                <option value="3">Tier 3 Low Yield</option>
              </select>
              <select
                aria-label="Chapter filter"
                value={chapterId}
                disabled={!!chaptersError}
                onChange={(e) => setChapterId(e.target.value)}
                className="max-w-[14rem] rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-2 font-semibold disabled:opacity-60"
              >
                <option value="">{chaptersError ? "Chapters unavailable" : "All Chapters"}</option>
                {chapterVolumes
                  .filter((v) => !volume || String(v) === volume)
                  .map((v) => (
                    <optgroup key={v} label={`Volume ${v}`}>
                      {chapters
                        .filter((c) => c.volume === v)
                        .map((c) => (
                          <option key={c.chapter_id} value={c.chapter_id}>
                            {c.chapter_id}: {c.title}
                          </option>
                        ))}
                    </optgroup>
                  ))}
              </select>
              <select
                aria-label="Sort order for every result layer"
                value={sort}
                onChange={(e) => setSort(e.target.value as "relevance" | "book_order")}
                className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-2 font-semibold"
              >
                <option value="book_order">Order: Vol 1 → Vol 2</option>
                <option value="relevance">Order: Best Match</option>
              </select>
            </div>
          </div>

          {chaptersError && (
            <ErrorNotice compact message={`Chapter filter: ${chaptersError}`} onRetry={() => setChaptersNonce((n) => n + 1)} />
          )}

          {current && (current.expanded_terms.length > 1 || (current.expansion_notes || []).length > 0) && (
            <div className="space-y-1.5">
              {current.expanded_terms.length > 1 && (
                <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--ink-muted)]">
                  <span className="font-semibold">Expanded aliases ({current.expanded_terms.length}):</span>
                  {(showAllTerms ? current.expanded_terms : current.expanded_terms.slice(0, TERM_PREVIEW)).map((t, i) => (
                    <span key={`${t}-${i}`} className="rounded-md bg-[var(--surface-2)] border border-[var(--border)] px-2 py-0.5 font-mono-num">
                      {t}
                    </span>
                  ))}
                  {current.expanded_terms.length > TERM_PREVIEW && (
                    <button
                      type="button"
                      aria-expanded={showAllTerms}
                      onClick={() => setShowAllTerms((v) => !v)}
                      className="cursor-pointer rounded-md border border-[var(--primary)]/40 px-2 py-1 font-semibold text-[var(--primary)] hover:underline"
                    >
                      {showAllTerms ? "Show fewer" : `+${current.expanded_terms.length - TERM_PREVIEW} more`}
                    </button>
                  )}
                </div>
              )}
              {(current.expansion_notes || []).map((note, i) => (
                <p key={`${note}-${i}`} role="note" className="text-[11px] text-[var(--ink-muted)]">
                  <span className="font-semibold text-[var(--amber)]">Note:</span> {note}
                </p>
              ))}
            </div>
          )}

          {/* One-Click Study & Revision Action Bar */}
          {current && current.totals.study_items > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--border)]">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={!!busyAction}
                  onClick={() => startTopicQueue(false)}
                  className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-3.5 py-2 text-xs font-semibold text-white hover:opacity-95 disabled:opacity-60"
                >
                  <Play className="h-3.5 w-3.5" />{" "}
                  {busyAction === "queue" ? "Building queue..." : `Study All ${current.totals.study_items} Matches`}
                </button>
                <button
                  type="button"
                  aria-expanded={saveOpen}
                  onClick={() => setSaveOpen((v) => !v)}
                  className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-2 text-xs font-semibold"
                >
                  <Plus className="h-3.5 w-3.5 text-[var(--primary)]" /> Save Study Set
                </button>
                <button
                  type="button"
                  onClick={() => onLaunchFsrs({ ...launchScope, cram: true })}
                  className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-2 text-xs font-semibold"
                >
                  <Layers className="h-3.5 w-3.5 text-[var(--accent)]" /> Cram / FSRS Deck
                </button>
                <button
                  type="button"
                  onClick={() => onLaunchToacs(launchScope)}
                  className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-2 text-xs font-semibold"
                >
                  <Timer className="h-3.5 w-3.5 text-[var(--amber)]" /> TOACS Drill
                </button>
                <button
                  type="button"
                  disabled={!!busyAction}
                  onClick={exportDossier}
                  className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-2 text-xs font-semibold disabled:opacity-60"
                >
                  <Download className="h-3.5 w-3.5 text-[var(--primary)]" />{" "}
                  {busyAction === "dossier" ? "Exporting..." : "Export Dossier .md"}
                </button>
                <a
                  href={buildDossierUrl({ q: trimmed, exact, volume, tier, chapterId }, "html")}
                  target="_blank"
                  rel="noopener"
                  className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-2 text-xs font-semibold"
                >
                  <Printer className="h-3.5 w-3.5 text-[var(--primary)]" /> Print sheet
                </a>
              </div>
              {saveDoneMsg && (
                <span className="inline-flex items-center gap-1 text-xs font-semibold text-[var(--accent)]" role="status">
                  <Check className="h-3.5 w-3.5 shrink-0" /> {saveDoneMsg}
                </span>
              )}
            </div>
          )}

          {current && current.totals.study_items > 0 && hasFilters && (
            <p className="text-[11px] text-[var(--ink-muted)]">
              Study, Save, Cram, TOACS and the dossier all use this filtered scope: <strong className="text-[var(--ink)]">{label}</strong>.
            </p>
          )}

          {saveOpen && current && (
            <SaveStudySetForm
              defaultName={clampText(label, STUDY_SET_NAME_MAX)}
              query={trimmed}
              variants={[
                {
                  key: "matches",
                  label: `Save ${current.totals.study_items} Items`,
                  getItemIds: async () => (await fetchFull()).items.map((i) => i.card_id),
                },
                ...(relatedCards.length > 0
                  ? [
                      {
                        key: "related",
                        label: `Save +${relatedCards.length} Related Chapter Cards`,
                        getItemIds: async () => {
                          const full = await fetchFull();
                          return mergeById(full.items, relatedAsItems(full.related), (x) => x.card_id).items.map((i) => i.card_id);
                        },
                      },
                    ]
                  : []),
              ]}
              onSaved={handleSaved}
              onCancel={() => setSaveOpen(false)}
            />
          )}

          {actionError?.slot === "panel" && <ErrorNotice message={actionError.message} />}
        </div>

        {trimmed.length < 2 ? (
          <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-10 text-center space-y-2">
            <Compass className="h-7 w-7 text-[var(--primary)] mx-auto" />
            <div className="text-sm font-bold">Search Any Radiology Topic Across Both Volumes</div>
            <p className="text-xs text-[var(--ink-muted)] max-w-xl mx-auto">
              Type 2+ characters (try <code className="font-mono-num px-1 rounded bg-[var(--surface-2)]">HRCT</code>,{" "}
              <code className="font-mono-num px-1 rounded bg-[var(--surface-2)]">PE</code>,{" "}
              <code className="font-mono-num px-1 rounded bg-[var(--surface-2)]">tuberculosis</code>, or{" "}
              <code className="font-mono-num px-1 rounded bg-[var(--surface-2)]">cholesteatoma</code>) to retrieve every matching Study Card, Verbatim EPUB Source Section, Figure, Table, Box, and Flowchart.
            </p>
          </div>
        ) : searchError ? (
          <ErrorNotice
            message={`The search for "${trimmed}" failed, so no results are shown: ${searchError}`}
            onRetry={() => setSearchNonce((n) => n + 1)}
          />
        ) : !current ? (
          <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-10 text-center text-xs text-[var(--ink-muted)]" role="status">
            Searching across cards, raw Sutton EPUB chunks, figures, tables, boxes &amp; flowcharts...
          </div>
        ) : (
          <div className="space-y-4">
            <div>
              <h2 className="text-sm font-bold text-[var(--ink)]">Primary Exact + Alias Matches</h2>
              <p className="text-[11px] text-[var(--ink-muted)]">
                {exact ? "Exact Literal is on: aliases are not expanded. " : ""}
                {current.totals.study_items} study items in scope{hasFilters ? ` (${label})` : " across Vol 1 & Vol 2"}. Every layer
                lists how many of its matches are loaded and can be loaded in full.
                {looseGroups.total > 0 && (
                  <>
                    {" "}
                    <button
                      type="button"
                      onClick={revealLoose}
                      className="cursor-pointer py-1 font-semibold text-[var(--primary)] hover:underline"
                    >
                      Not counted here: {pluralize(looseGroups.total, "looser mention")}, listed below
                    </button>
                  </>
                )}
              </p>
            </div>

            {/* Layer Filter Pills */}
            <div className="flex flex-wrap items-center gap-1.5">
              {LAYERS.map(({ key, label: layerLabel, icon: Icon }) => (
                <button
                  key={key}
                  type="button"
                  aria-pressed={layer === key}
                  onClick={() => setLayer(key)}
                  className={`cursor-pointer inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-semibold transition ${
                    layer === key
                      ? "border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]"
                      : "border-[var(--border)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)]"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>
                    {layerLabel} ({layerTotal(current, key)})
                  </span>
                </button>
              ))}
            </div>

            {!anyHits && (
              <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center text-xs text-[var(--ink-muted)]">
                No matches found for &ldquo;{trimmed}&rdquo; in any layer. Try toggling off &ldquo;Exact Literal&rdquo; or broadening the filters.
              </div>
            )}

            {/* Layer Views */}
            {anyHits && layer === "study" && (
              <div className="space-y-2">
                {statusFor("study", "top")}
                {current.totals.study_items === 0
                  ? emptyLayer("study items")
                  : current.study_items.map((it, idx) => {
                      const sourceOnly = isSourceOnlyMatch(it);
                      const rowKey = `study:${it.card_id}`;
                      const open = () => openInQueue(it.card_id, sourceOnly, rowKey);
                      return (
                        <div key={it.card_id} className="space-y-1.5">
                          <button
                            type="button"
                            aria-busy={openingId === it.card_id}
                            onClick={open}
                            className="cursor-pointer w-full text-left rounded-2xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] p-3.5 transition"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-2 min-w-0">
                                <span className="font-mono-num text-[11px] font-bold text-[var(--ink-muted)]">#{idx + 1}</span>
                                <span className="text-sm font-bold text-[var(--ink)] break-words min-w-0">{it.topic_title}</span>
                                {isMastered(it.card_id, it.mastered) && <MasteredTick />}
                                {it.is_raw_fallback && <span className={VERBATIM_BADGE}>Verbatim Source</span>}
                                {sourceOnly && <span className={VERBATIM_BADGE}>Matched in Verbatim Source</span>}
                              </div>
                              <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                                {it.match_sources?.map((ms) => (
                                  <span key={ms} className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]">
                                    {ms.replace("_", " ")}
                                  </span>
                                ))}
                                <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded border ${tierBadgeClass(it.tier)}`}>
                                  T{it.tier}
                                </span>
                                <span className="font-mono-num text-[11px] font-semibold text-[var(--primary)]">
                                  Vol {it.volume} · {it.chapter_id}
                                </span>
                              </div>
                            </div>
                            <div className="text-[11px] text-[var(--ink-muted)] mt-0.5">{it.chapter_title}</div>
                            {it.snippet_text && <p className="text-xs text-[var(--ink-muted)] mt-1.5 line-clamp-2">{it.snippet_text}</p>}
                            {openingId === it.card_id && (
                              <p className="text-[11px] font-semibold text-[var(--primary)] mt-1" role="status">
                                Opening in the topic queue...
                              </p>
                            )}
                          </button>
                          {rowError(rowKey, open)}
                        </div>
                      );
                    })}
                {statusFor("study", "bottom")}
              </div>
            )}

            {anyHits && layer === "cards" && (
              <div className="space-y-2">
                {statusFor("cards", "top")}
                {current.totals.cards === 0
                  ? emptyLayer("synthesized card hits")
                  : current.results.cards.map((c) => {
                      const rowKey = `cards:${c.card_id}`;
                      const open = () => openInQueue(c.card_id, false, rowKey);
                      return (
                        <div key={c.card_id} className="space-y-1.5">
                          <button
                            type="button"
                            aria-busy={openingId === c.card_id}
                            onClick={open}
                            className="cursor-pointer w-full text-left rounded-2xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] p-3.5 transition"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="flex items-center gap-2 min-w-0">
                                <span className="text-sm font-bold text-[var(--ink)] break-words min-w-0">{c.topic_title}</span>
                                {isMastered(c.card_id, c.mastered) && <MasteredTick />}
                              </span>
                              <span className="flex items-center gap-1.5 shrink-0">
                                <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded border ${tierBadgeClass(c.tier)}`}>T{c.tier}</span>
                                <span className="font-mono-num text-[11px] font-semibold text-[var(--primary)]">
                                  Vol {c.volume} · {c.chapter_id}
                                </span>
                              </span>
                            </div>
                            <div className="text-[11px] text-[var(--ink-muted)] mt-0.5">{c.chapter_title}</div>
                            {c.snippet_text && <p className="text-xs text-[var(--ink-muted)] mt-1.5 line-clamp-2">{c.snippet_text}</p>}
                          </button>
                          {rowError(rowKey, open)}
                        </div>
                      );
                    })}
                {statusFor("cards", "bottom")}
              </div>
            )}

            {anyHits && layer === "chunks" && (
              <div className="space-y-2">
                {statusFor("chunks", "top")}
                {current.totals.chunks === 0
                  ? emptyLayer("raw chunk hits")
                  : current.results.chunks.map((c) => {
                      // A passage that belongs to no study item (a chapter title or author line) has no parent:
                      // card_id is then only the nearest item, and that item's source does not contain this text.
                      const parentId = c.owned === false ? null : c.card_id;
                      const rowKey = `chunks:${c.chunk_id}`;
                      const open = () => {
                        if (parentId) openInQueue(parentId, true, rowKey);
                      };
                      const head = (
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                          <span className="flex flex-wrap items-center gap-2 min-w-0">
                            <span className="font-semibold text-[var(--primary)] break-words min-w-0">{c.heading_path.join(" / ")}</span>
                            {parentId && (
                              <span className={VERBATIM_BADGE}>{c.is_raw_fallback ? "Verbatim Source" : "Matched in Verbatim Source"}</span>
                            )}
                          </span>
                          <span className="font-mono-num text-[11px] text-[var(--ink-muted)]">
                            Vol {c.volume} · {c.chunk_id}
                          </span>
                        </div>
                      );
                      return parentId ? (
                        <div key={c.chunk_id} className="space-y-1.5">
                          <button
                            type="button"
                            aria-busy={openingId === parentId}
                            onClick={open}
                            className="cursor-pointer w-full text-left rounded-2xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] p-3.5 transition"
                          >
                            {head}
                            <p className="text-xs text-[var(--ink-muted)] mt-1.5">{c.snippet_text}</p>
                          </button>
                          {rowError(rowKey, open)}
                        </div>
                      ) : (
                        <div key={c.chunk_id} className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--surface)] p-3.5">
                          {head}
                          <p className="text-xs text-[var(--ink)] mt-1.5">{c.snippet_text}</p>
                          <ParentlessActions chapterId={c.chapter_id} onOpenChapter={onOpenChapter} />
                        </div>
                      );
                    })}
                {statusFor("chunks", "bottom")}
              </div>
            )}

            {anyHits && layer === "figures" && (
              <div className="space-y-3">
                {statusFor("figures", "top")}
                {current.totals.figures === 0 ? (
                  emptyLayer("figure hits")
                ) : (
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                    {current.results.figures.map((f) => {
                      const parentId = f.card_id;
                      return (
                        <div key={f.figure_id} className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-3 flex flex-col justify-between gap-2">
                          <button
                            type="button"
                            onClick={() => setZoomFig({ label: f.label, caption: f.caption, media_rel: f.media_rel })}
                            className="cursor-pointer text-left"
                          >
                            <img
                              src={`/media/${f.media_rel}`}
                              alt={f.label}
                              loading="lazy"
                              className="w-full h-44 object-contain rounded-xl bg-slate-950"
                            />
                            <div className="mt-2 flex items-center justify-between text-[11px]">
                              <span className="font-bold text-[var(--primary)]">{f.label}</span>
                              <span className="font-mono-num text-[var(--ink-muted)]">
                                Vol {f.volume} · {f.chapter_id}
                              </span>
                            </div>
                            <p className="text-xs text-[var(--ink-muted)] line-clamp-2 mt-1">{f.caption}</p>
                          </button>
                          {parentId ? (
                            <>
                              <button
                                type="button"
                                aria-busy={openingId === parentId}
                                onClick={() => openInQueue(parentId, false, `figures:${f.figure_id}`)}
                                className="cursor-pointer py-1 text-left text-[11px] font-semibold text-[var(--primary)] hover:underline"
                              >
                                {f.is_raw_fallback ? "Open Verbatim Source Section →" : "Open Study Card →"}
                              </button>
                              {rowError(`figures:${f.figure_id}`, () => openInQueue(parentId, false, `figures:${f.figure_id}`))}
                            </>
                          ) : (
                            <ParentlessActions chapterId={f.chapter_id} onOpenChapter={onOpenChapter} />
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
                {statusFor("figures", "bottom")}
              </div>
            )}

            {anyHits && layer === "tables" && (
              <div className="space-y-2">
                {statusFor("tables", "top")}
                {current.totals.tables === 0
                  ? emptyLayer("table hits")
                  : current.results.tables.map((t) => {
                      const head = (
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-bold text-[var(--ink)] break-words min-w-0">{t.caption || t.table_id}</span>
                          <span className="font-mono-num text-[var(--primary)]">
                            Vol {t.volume} · {t.chapter_id}
                            {t.is_raw_fallback ? " · Verbatim Source" : ""}
                          </span>
                        </div>
                      );
                      const parentId = t.card_id;
                      const rowKey = `tables:${t.table_id}`;
                      const open = () => {
                        if (parentId) openInQueue(parentId, false, rowKey);
                      };
                      return parentId ? (
                        <div key={t.table_id} className="space-y-1.5">
                          <button
                            type="button"
                            aria-busy={openingId === parentId}
                            onClick={open}
                            className="cursor-pointer w-full text-left rounded-2xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] p-3.5 text-xs"
                          >
                            {head}
                          </button>
                          {rowError(rowKey, open)}
                        </div>
                      ) : (
                        <div key={t.table_id} className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--surface)] p-3.5 text-xs">
                          {head}
                          <p className="font-mono-num text-[11px] text-[var(--ink-muted)] mt-1">{t.table_id}</p>
                          <ParentlessActions chapterId={t.chapter_id} onOpenChapter={onOpenChapter} />
                        </div>
                      );
                    })}
                {statusFor("tables", "bottom")}
              </div>
            )}

            {anyHits && layer === "boxes" && (
              <div className="space-y-2">
                {statusFor("boxes", "top")}
                {current.totals.boxes === 0
                  ? emptyLayer("box hits")
                  : current.results.boxes.map((b) => {
                      const head = (
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-bold text-[var(--ink)] break-words min-w-0">
                            {b.label}: {b.title}
                          </span>
                          <span className="font-mono-num text-[var(--primary)]">
                            Vol {b.volume} · {b.chapter_id}
                            {b.is_raw_fallback ? " · Verbatim Source" : ""}
                          </span>
                        </div>
                      );
                      const parentId = b.card_id;
                      const rowKey = `boxes:${b.box_id}`;
                      const open = () => {
                        if (parentId) openInQueue(parentId, false, rowKey);
                      };
                      return parentId ? (
                        <div key={b.box_id} className="space-y-1.5">
                          <button
                            type="button"
                            aria-busy={openingId === parentId}
                            onClick={open}
                            className="cursor-pointer w-full text-left rounded-2xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] p-3.5 text-xs"
                          >
                            {head}
                            <p className="text-[var(--ink-muted)] mt-1">{b.snippet_text}</p>
                          </button>
                          {rowError(rowKey, open)}
                        </div>
                      ) : (
                        <div key={b.box_id} className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--surface)] p-3.5 text-xs">
                          {head}
                          <p className="text-[var(--ink)] mt-1">{b.snippet_text}</p>
                          <ParentlessActions chapterId={b.chapter_id} onOpenChapter={onOpenChapter} />
                        </div>
                      );
                    })}
                {statusFor("boxes", "bottom")}
              </div>
            )}

            {anyHits && layer === "flowcharts" && (
              <div className="space-y-2">
                {statusFor("flowcharts", "top")}
                {current.totals.flowcharts === 0
                  ? emptyLayer("flowchart hits")
                  : current.results.flowcharts.map((fc) => (
                      <button
                        key={fc.figure_id}
                        type="button"
                        onClick={() => onOpenFlowchart(fc.figure_id)}
                        title="Open this flowchart in the Flow & Atlas view"
                        className="cursor-pointer w-full text-left rounded-2xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] p-3.5 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-bold text-[var(--ink)] break-words min-w-0">
                            {fc.label}: {fc.entry_node}
                          </span>
                          <span className="font-mono-num text-[var(--primary)]">
                            Vol {fc.volume} · {fc.chapter_id}
                          </span>
                        </div>
                        {fc.caption && <p className="text-[var(--ink-muted)] mt-1 line-clamp-2">{fc.caption}</p>}
                        <p className="text-[11px] font-semibold text-[var(--primary)] mt-1">Open this flowchart →</p>
                      </button>
                    ))}
                {statusFor("flowcharts", "bottom")}
              </div>
            )}

            {/* Layer 2: Collapsible Related Chapter Siblings & Correlator Expansion */}
            {(entityTotal > 0 || relatedCards.length > 0) && (
              <RelatedPanel
                key={dataSig}
                active={active && subTab === "search"}
                open={showContext}
                onToggle={() => setShowContext((v) => !v)}
                relatedCards={relatedCards}
                relatedTotal={relatedTotal}
                entities={entities}
                entityTotal={entityTotal}
                query={trimmed}
                primaryIds={primaryIds}
                progressOverrides={progressOverrides}
                busy={!!busyAction}
                queueError={actionError?.slot === "related" ? actionError.message : ""}
                onDismissQueueError={() => setActionError((prev) => (prev?.slot === "related" ? null : prev))}
                onStudyWithRelated={() => startTopicQueue(true)}
                onOpenCard={(cardId) => onOpenCard(cardId)}
                onQueueWithExtras={startQueueWithExtras}
                onQueueOnly={(title, items) => onStartQueue({ title, items, index: 0, query: title })}
              />
            )}

            {/* Looser mentions: opened with loose, so the single words of the term are marked; never queued */}
            {looseGroups.total > 0 && (
              <LooseMatchesPanel
                open={showLoose}
                onToggle={() => setShowLoose((v) => !v)}
                toggleRef={looseToggleRef}
                groups={looseGroups}
                progressOverrides={progressOverrides}
                onOpen={(lm) => onOpenCard(lm.card_id, { query: trimmed, exact, loose: true, focusMatch: isSourceOnlyMatch(lm) })}
              />
            )}
          </div>
        )}
      </div>

      {/* TAB 2: SAVED STUDY SETS */}
      {visitedTabs.sets && (
        <div hidden={subTab !== "sets"}>
          <StudySetsPanel
            active={active && subTab === "sets"}
            progressOverrides={progressOverrides}
            onStartQueue={onStartQueue}
            onLaunchFsrs={onLaunchFsrs}
            onLaunchToacs={onLaunchToacs}
          />
        </div>
      )}

      {/* TAB 3: BOOKMARKS */}
      {visitedTabs.bookmarks && (
        <div hidden={subTab !== "bookmarks"}>
          <BookmarksPanel
            active={active && subTab === "bookmarks"}
            progressOverrides={progressOverrides}
            onStartQueue={onStartQueue}
            onLaunchFsrs={onLaunchFsrs}
            onLaunchToacs={onLaunchToacs}
          />
        </div>
      )}

      {zoomFig && (
        <ImageLightbox label={zoomFig.label} caption={zoomFig.caption} mediaRel={zoomFig.media_rel} onClose={() => setZoomFig(null)} />
      )}
    </div>
  );
});
