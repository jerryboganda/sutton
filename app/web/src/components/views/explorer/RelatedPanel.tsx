"use client";

import React, { useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronUp, GitBranch, Play, Plus } from "lucide-react";
import { apiFetch, errorMessage, tierBadgeClass } from "@/lib/api";
import { checkedCardList, loadAllPages, type CheckedCardList } from "@/lib/format";
import type {
  CorrelatorCard,
  CorrelatorCardsResponse,
  CorrelatorEntity,
  CorrelatorEntityDetail,
  CorrelatorQueryCard,
  ProgressFlags,
  RelatedChapterCard,
  TopicQueueItem,
} from "@/lib/types";
import { ErrorNotice } from "../../ErrorNotice";
import { MasteredTick } from "./badges";

interface EntityLoad {
  status: "loading" | "ready" | "error";
  cards: CorrelatorCard[];
  error: string;
}

/** Entities per request of GET /api/correlator (its maximum). */
const ENTITY_PAGE = 200;

/** Which queue button was used last ("siblings", "entities" or "entity:<id>"), so that a failure is shown next to it. */
type QueueControl = string;

function toQueueItem(c: CorrelatorQueryCard): TopicQueueItem {
  return {
    card_id: c.card_id,
    chapter_id: c.chapter_id,
    chapter_title: c.chapter_title,
    volume: c.volume,
    tier: c.tier,
    topic_title: c.topic_title,
    is_raw_fallback: c.is_raw_fallback || undefined,
    mastered: c.mastered,
    bookmarked: c.bookmarked,
    match_sources: ["correlator_entity"],
  };
}

/**
 * Layer 2 of the Explorer: sibling cards of strongly matched chapters and linked Correlator entities.
 * Everything here can be opened or pulled into the Study Queue; nothing is a dead label, and the entity list
 * always says how many of the matching entities it shows.
 */
export function RelatedPanel({
  active,
  open,
  onToggle,
  relatedCards,
  relatedTotal,
  entities,
  entityTotal,
  query,
  primaryIds,
  progressOverrides,
  busy,
  queueError,
  onDismissQueueError,
  onStudyWithRelated,
  onOpenCard,
  onQueueWithExtras,
  onQueueOnly,
}: {
  /** False while the user is on another tab: a queue that finishes loading then is not opened over their work. */
  active: boolean;
  open: boolean;
  onToggle: () => void;
  relatedCards: RelatedChapterCard[];
  relatedTotal: number;
  /** The search's preview of the linked entities: the first few, best first. */
  entities: CorrelatorEntity[];
  /** How many entities match the search in total. */
  entityTotal: number;
  /** The searched text; the complete entity list is paged from the Correlator for the same text. */
  query: string;
  /** Ids of every primary match, to tell which linked cards are new. */
  primaryIds: Set<string>;
  progressOverrides: Record<string, ProgressFlags>;
  /** A queue is being prepared: disable the launch buttons. */
  busy: boolean;
  /** Why the queue asked for from this panel was not started. */
  queueError: string;
  onDismissQueueError: () => void;
  onStudyWithRelated: () => void;
  onOpenCard: (cardId: string) => void;
  /** Returns false when the request was not taken because another action was still running. */
  onQueueWithExtras: (extras: TopicQueueItem[], suffix: string) => boolean;
  onQueueOnly: (title: string, items: TopicQueueItem[]) => void;
}) {
  const [openEntityId, setOpenEntityId] = useState<number | null>(null);
  const [loads, setLoads] = useState<Record<number, EntityLoad>>({});
  // The complete list once it has been paged in; until then only the preview is known.
  const [listed, setListed] = useState<CorrelatorEntity[]>(entities);
  const [listTotal, setListTotal] = useState(Math.max(entityTotal, entities.length));
  const [listBusy, setListBusy] = useState(false);
  const [listError, setListError] = useState("");
  const [listStalled, setListStalled] = useState(false);
  const [allBusy, setAllBusy] = useState(false);
  const [allError, setAllError] = useState("");
  const [allNote, setAllNote] = useState("");
  const [lastControl, setLastControl] = useState<QueueControl>("siblings");

  const inFlight = useRef(new Map<number, Promise<CorrelatorCard[]>>());
  const listPromise = useRef<Promise<CorrelatorEntity[]> | null>(null);
  // The checked answer of GET /api/correlator/cards for this search, kept so that a second press is immediate.
  const allCards = useRef<CheckedCardList<CorrelatorQueryCard> | null>(null);
  const allBusyRef = useRef(false);
  const activeRef = useRef(active);
  activeRef.current = active;
  const listedRef = useRef(listed);
  listedRef.current = listed;
  const listTotalRef = useRef(listTotal);
  listTotalRef.current = listTotal;
  // The panel is replaced when the search changes; work still in flight for the old search must not act.
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const listComplete = listed.length >= listTotal;

  function loadEntity(entityId: number): Promise<CorrelatorCard[]> {
    const pending = inFlight.current.get(entityId);
    if (pending) return pending;
    setLoads((prev) => ({ ...prev, [entityId]: { status: "loading", cards: [], error: "" } }));
    const promise = apiFetch<CorrelatorEntityDetail>(`/api/correlator/${entityId}`)
      .then((res) => {
        setLoads((prev) => ({ ...prev, [entityId]: { status: "ready", cards: res.cards, error: "" } }));
        return res.cards;
      })
      .catch((err) => {
        inFlight.current.delete(entityId);
        setLoads((prev) => ({
          ...prev,
          [entityId]: { status: "error", cards: [], error: errorMessage(err, "The linked cards could not be loaded.") },
        }));
        throw err;
      });
    inFlight.current.set(entityId, promise);
    return promise;
  }

  /**
   * Every entity that matches the search, paged from the Correlator (same matcher, order and total as the search).
   * Resolves only with the complete list: a failed or short answer rejects, so nothing acts on a partial list.
   */
  function loadAllEntities(): Promise<CorrelatorEntity[]> {
    if (listPromise.current) return listPromise.current;
    setListBusy(true);
    setListError("");
    setListStalled(false);
    const promise = loadAllPages<CorrelatorEntity>({
      start: listedRef.current,
      // The search counted this many: the Correlator's list is complete only when it reaches that number too.
      knownTotal: listTotalRef.current,
      pageSize: ENTITY_PAGE,
      idOf: (e) => String(e.entity_id),
      fetchPage: async (offset, limit) => {
        const params = new URLSearchParams({ q: query, cross_volume_only: "false", limit: String(limit), offset: String(offset) });
        const res = await apiFetch<{ entities: CorrelatorEntity[]; total?: number }>(`/api/correlator?${params.toString()}`);
        return { items: res.entities || [], total: typeof res.total === "number" ? res.total : 0 };
      },
      onProgress: (items, total) => {
        if (!alive.current) return;
        setListed(items);
        setListTotal(Math.max(total, items.length));
      },
    })
      .then((res) => {
        if (alive.current) {
          setListed(res.items);
          setListTotal(Math.max(res.total, res.items.length));
        }
        if (!res.complete) {
          if (alive.current) setListStalled(true);
          throw new Error(`The server listed ${res.items.length} of ${res.total} linked entities.`);
        }
        return res.items;
      })
      .catch((err) => {
        listPromise.current = null;
        if (alive.current) setListError(errorMessage(err, "The linked entities could not be listed."));
        throw err;
      })
      .finally(() => {
        if (alive.current) setListBusy(false);
      });
    listPromise.current = promise;
    return promise;
  }

  function toggleEntity(entityId: number) {
    if (openEntityId === entityId) {
      setOpenEntityId(null);
      return;
    }
    setOpenEntityId(entityId);
    loadEntity(entityId).catch(() => {});
  }

  async function queueAllEntities() {
    if (allBusyRef.current) return;
    allBusyRef.current = true;
    setLastControl("entities");
    // A failure left by another button of this panel must not look like this request's result.
    onDismissQueueError();
    setAllBusy(true);
    setAllError("");
    setAllNote("");
    try {
      // One request: every card of every entity that matches the search, each card once, in book order.
      let list = allCards.current;
      if (!list) {
        try {
          list = checkedCardList(await apiFetch<CorrelatorCardsResponse>(`/api/correlator/cards?q=${encodeURIComponent(query)}`));
        } catch (err) {
          if (alive.current) setAllError(`The linked cards could not be loaded, so nothing was queued: ${errorMessage(err, "request failed")}`);
          return;
        }
        if (!alive.current) return;
        // A list shorter than the server's own count would leave cards out without a word: nothing is queued.
        if (!list.complete) {
          setAllError(
            list.cards.length < list.total
              ? `The server sent ${list.cards.length} of ${list.total} linked cards. Nothing was queued: retry so that none is missed.`
              : "The server's answer held no list of linked cards. Nothing was queued."
          );
          return;
        }
        allCards.current = list;
      }
      const entityCount = list.entityTotal || listTotalRef.current;
      if (list.entityTotal > listTotalRef.current) setListTotal(list.entityTotal);
      const recount =
        list.entityTotal > 0 && list.entityTotal !== listTotalRef.current
          ? ` The Correlator now matches ${list.entityTotal} entities; the search counted ${listTotalRef.current}.`
          : "";
      const extras = list.cards.filter((c) => !primaryIds.has(c.card_id)).map(toQueueItem);
      if (extras.length === 0) {
        setAllNote(`Every card linked to these ${entityCount} entities is already in the primary matches: there is nothing to add.${recount}`);
        return;
      }
      const loaded = `The ${list.cards.length} cards of all ${entityCount} linked entities are loaded: ${extras.length} are not in the primary matches.${recount}`;
      // A queue is not opened over whatever the user has moved on to while the cards were loading.
      if (!activeRef.current) {
        setAllNote(`${loaded} The queue was not started because you had left this page: select the button again to start it.`);
        return;
      }
      if (!onQueueWithExtras(extras, `${entityCount} linked entities`)) {
        setAllNote(`${loaded} Another action was still running: select the button again to start the queue.`);
      } else if (recount) {
        setAllNote(recount.trim());
      }
    } finally {
      allBusyRef.current = false;
      if (alive.current) setAllBusy(false);
    }
  }

  function queueOpenEntity(entity: CorrelatorEntity, newCards: CorrelatorCard[]) {
    setLastControl(`entity:${entity.entity_id}`);
    onQueueWithExtras(newCards.map(toQueueItem), entity.display_name);
  }

  const openEntity = listed.find((e) => e.entity_id === openEntityId) || null;
  const openLoad = openEntityId !== null ? loads[openEntityId] : undefined;
  const openNewCards = openLoad?.status === "ready" ? openLoad.cards.filter((c) => !primaryIds.has(c.card_id)) : [];
  const isMastered = (id: string, fromServer?: boolean) => progressOverrides[id]?.mastered ?? !!fromServer;
  const queueFailure = (control: QueueControl, retry?: () => void) =>
    queueError && lastControl === control ? (
      <ErrorNotice compact message={`The queue was not started: ${queueError}`} onRetry={busy ? undefined : retry} />
    ) : null;
  const listCount = listComplete ? String(listTotal) : `showing ${listed.length} of ${listTotal}`;

  return (
    <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-3">
      <button type="button" aria-expanded={open} onClick={onToggle} className="cursor-pointer w-full flex items-center justify-between gap-2 text-left">
        <div className="min-w-0">
          <div className="text-xs font-bold uppercase tracking-wider text-[var(--primary)] flex flex-wrap items-center gap-1.5">
            <GitBranch className="h-3.5 w-3.5 shrink-0" />
            Related Chapter &amp; Correlator Topics ({relatedTotal} chapter siblings · {listTotal} entities)
          </div>
          <p className="text-[11px] text-[var(--ink-muted)] mt-0.5">
            Not literal matches: sibling topics in strongly matched chapters and entities linked to the search term. Add them to the queue in one click.
          </p>
        </div>
        {open ? <ChevronUp className="h-4 w-4 shrink-0" /> : <ChevronDown className="h-4 w-4 shrink-0" />}
      </button>

      {open && (
        <div className="space-y-4 pt-2 border-t border-[var(--border)]">
          {relatedCards.length > 0 && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] font-bold text-[var(--ink-muted)] uppercase">
                  Uncaptured Sibling Cards in Matched Chapters (showing {relatedCards.length} of {relatedTotal})
                </span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setLastControl("siblings");
                    onStudyWithRelated();
                  }}
                  className="cursor-pointer inline-flex items-center gap-1 rounded-lg bg-[var(--primary-soft)] text-[var(--primary)] px-2.5 py-1 text-[11px] font-semibold disabled:opacity-50"
                >
                  <Play className="h-3 w-3" /> Study All +{relatedCards.length} Siblings Together
                </button>
              </div>
              {queueFailure("siblings", () => {
                setLastControl("siblings");
                onStudyWithRelated();
              })}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                {relatedCards.map((rc) => (
                  <button
                    key={rc.card_id}
                    type="button"
                    onClick={() => onOpenCard(rc.card_id)}
                    className="cursor-pointer text-left rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-2 text-xs"
                  >
                    <div className="font-semibold text-[var(--ink)] flex items-center justify-between gap-2">
                      <span>{rc.topic_title}</span>
                      {isMastered(rc.card_id, rc.mastered) && <MasteredTick />}
                    </div>
                    <div className="text-[10px] font-mono-num text-[var(--ink-muted)]">
                      Vol {rc.volume} · {rc.chapter_id} · {rc.chapter_title}
                      {rc.is_raw_fallback ? " · Verbatim Source" : ""}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          )}

          {listTotal > 0 && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] font-bold text-[var(--ink-muted)] uppercase">
                  Linked Correlator Entities (<span role="status">{listCount}</span>): select one to list and queue its cards
                </span>
                <span className="flex flex-wrap items-center gap-1.5">
                  {!listComplete && (
                    <button
                      type="button"
                      disabled={listBusy}
                      aria-busy={listBusy}
                      onClick={() => void loadAllEntities().catch(() => {})}
                      className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] px-2.5 py-1 text-[11px] font-semibold text-[var(--primary)] disabled:opacity-50"
                    >
                      {listBusy ? `Loading... (${listed.length} of ${listTotal})` : `Load all ${listTotal}`}
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={busy || allBusy}
                    aria-busy={allBusy}
                    onClick={() => void queueAllEntities()}
                    className="cursor-pointer inline-flex items-center gap-1 rounded-lg bg-[var(--primary-soft)] text-[var(--primary)] px-2.5 py-1 text-[11px] font-semibold disabled:opacity-50"
                  >
                    <Plus className="h-3 w-3" /> {allBusy ? "Loading the linked cards..." : `Add all ${listTotal} linked entities to queue`}
                  </button>
                </span>
              </div>
              {listError && !listStalled && (
                <ErrorNotice
                  compact
                  message={`More linked entities could not be loaded, so ${listed.length} of ${listTotal} are shown: ${listError}`}
                  onRetry={() => void loadAllEntities().catch(() => {})}
                />
              )}
              {listStalled && (
                <ErrorNotice
                  compact
                  message={`The server returned no further rows: ${Math.max(0, listTotal - listed.length)} of ${listTotal} linked entities are still not listed.`}
                  onRetry={() => void loadAllEntities().catch(() => {})}
                />
              )}
              {allError && <ErrorNotice compact message={allError} onRetry={allBusy ? undefined : () => void queueAllEntities()} />}
              {allNote && (
                <p className="text-[11px] text-[var(--ink-muted)]" role="status">
                  {allNote}
                </p>
              )}
              {queueFailure("entities", () => void queueAllEntities())}
              <div className="flex flex-wrap gap-2">
                {listed.map((ent) => (
                  <button
                    key={ent.entity_id}
                    type="button"
                    aria-expanded={openEntityId === ent.entity_id}
                    onClick={() => toggleEntity(ent.entity_id)}
                    className={`cursor-pointer rounded-xl border px-3 py-1.5 text-xs text-left transition ${
                      openEntityId === ent.entity_id
                        ? "border-[var(--primary)] bg-[var(--primary-soft)]"
                        : "border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)]"
                    }`}
                  >
                    <strong className="text-[var(--ink)]">{ent.display_name}</strong>{" "}
                    <span className="text-[10px] uppercase text-[var(--primary)] font-semibold">{ent.category}</span>{" "}
                    <span className="font-mono-num text-[10px] text-[var(--ink-muted)]">
                      ({ent.card_count} cards · V1:{ent.vol1_count}/V2:{ent.vol2_count})
                    </span>
                  </button>
                ))}
              </div>

              {openEntity && (
                <div className="rounded-xl border border-[var(--primary)]/30 bg-[var(--bg)] p-3 space-y-2.5">
                  {!openLoad || openLoad.status === "loading" ? (
                    <p className="text-xs text-[var(--ink-muted)]" role="status">
                      Loading cards linked to {openEntity.display_name}...
                    </p>
                  ) : openLoad.status === "error" ? (
                    <ErrorNotice
                      compact
                      message={`${openEntity.display_name}: ${openLoad.error}`}
                      onRetry={() => loadEntity(openEntity.entity_id).catch(() => {})}
                    />
                  ) : (
                    <>
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <span className="text-[var(--ink-muted)]" role="status">
                          <strong className="text-[var(--ink)]">{openEntity.display_name}</strong>: {openLoad.cards.length} linked cards ·{" "}
                          {openNewCards.length} not in the primary matches
                        </span>
                        <span className="flex flex-wrap items-center gap-1.5">
                          {openNewCards.length > 0 && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => queueOpenEntity(openEntity, openNewCards)}
                              className="cursor-pointer inline-flex items-center gap-1 rounded-lg bg-[var(--primary)] px-2.5 py-1 text-[11px] font-semibold text-white disabled:opacity-50"
                            >
                              <Plus className="h-3 w-3" /> Study matches + {openNewCards.length} new
                            </button>
                          )}
                          {openLoad.cards.length > 0 && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => onQueueOnly(openEntity.display_name, openLoad.cards.map(toQueueItem))}
                              className="cursor-pointer inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] font-semibold disabled:opacity-50"
                            >
                              <Play className="h-3 w-3" /> Study only these {openLoad.cards.length}
                            </button>
                          )}
                        </span>
                      </div>
                      {queueFailure(`entity:${openEntity.entity_id}`, () => queueOpenEntity(openEntity, openNewCards))}
                      {openLoad.cards.length === 0 ? (
                        <p className="text-xs text-[var(--ink-muted)]">No synthesized cards are linked to this entity yet.</p>
                      ) : (
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                          {openLoad.cards.map((c) => (
                            <button
                              key={c.card_id}
                              type="button"
                              onClick={() => onOpenCard(c.card_id)}
                              className="cursor-pointer text-left rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-2 text-xs"
                            >
                              <div className="font-semibold text-[var(--ink)] flex items-center justify-between gap-2">
                                <span>{c.topic_title}</span>
                                {isMastered(c.card_id, c.mastered) && <MasteredTick />}
                              </div>
                              <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono-num text-[var(--ink-muted)] mt-0.5">
                                <span className={`px-1 rounded border ${tierBadgeClass(c.tier)}`}>T{c.tier}</span>
                                <span>
                                  Vol {c.volume} · {c.chapter_id}
                                </span>
                                <span>{primaryIds.has(c.card_id) ? "· already a primary match" : "· new"}</span>
                              </div>
                            </button>
                          ))}
                        </div>
                      )}
                    </>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
