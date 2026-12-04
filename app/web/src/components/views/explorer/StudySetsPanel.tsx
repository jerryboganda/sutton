"use client";

import React, { useEffect, useRef, useState } from "react";
import { CheckCircle2, Download, Layers, Play, Printer, Timer, Trash2, X } from "lucide-react";
import { apiDownload, apiFetch, errorMessage } from "@/lib/api";
import { dossierFileName } from "@/lib/format";
import { buildDossierUrl } from "@/lib/requests";
import { listStudySets } from "@/lib/studySets";
import type { ProgressFlags, StudySetSummary, TopicLaunchParams, TopicQueueItem, TopicQueueState } from "@/lib/types";
import { ErrorNotice } from "../../ErrorNotice";

export function StudySetsPanel({
  active,
  progressOverrides,
  onStartQueue,
  onLaunchFsrs,
  onLaunchToacs,
}: {
  /** True while this sub-tab is on screen; the lists refresh each time it becomes visible. */
  active: boolean;
  progressOverrides: Record<string, ProgressFlags>;
  onStartQueue: (queue: TopicQueueState) => void;
  onLaunchFsrs: (params: TopicLaunchParams) => void;
  onLaunchToacs: (params: TopicLaunchParams) => void;
}) {
  const [studySets, setStudySets] = useState<StudySetSummary[]>([]);
  const [listLoaded, setListLoaded] = useState(false);
  const [listError, setListError] = useState("");
  const [selectedSetId, setSelectedSetId] = useState<number | null>(null);
  // Items always carry the id of the set they belong to, so one set's name can never sit over another set's items.
  const [detail, setDetail] = useState<{ setId: number; items: TopicQueueItem[] } | null>(null);
  const [detailError, setDetailError] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState("");

  const listSeq = useRef(0);
  const detailSeq = useRef(0);
  const selectedRef = useRef<number | null>(null);
  selectedRef.current = selectedSetId;

  async function loadSetDetail(id: number) {
    const seq = ++detailSeq.current;
    setSelectedSetId(id);
    selectedRef.current = id;
    setDetailError("");
    try {
      const res = await apiFetch<{ study_set: StudySetSummary; items: TopicQueueItem[] }>(`/api/study-sets/${id}`);
      if (seq !== detailSeq.current) return;
      setDetail({ setId: id, items: res.items });
    } catch (err) {
      if (seq !== detailSeq.current) return;
      setDetail(null);
      setDetailError(errorMessage(err, "This study set could not be loaded."));
    }
  }

  async function refreshSets() {
    const seq = ++listSeq.current;
    setListError("");
    try {
      const sets = await listStudySets();
      if (seq !== listSeq.current) return;
      setStudySets(sets);
      setListLoaded(true);
      const current = selectedRef.current;
      const stillThere = current !== null && sets.some((s) => s.study_set_id === current);
      if (stillThere) void loadSetDetail(current);
      else if (sets.length > 0) void loadSetDetail(sets[0].study_set_id);
      else {
        detailSeq.current += 1;
        setSelectedSetId(null);
        setDetail(null);
      }
    } catch (err) {
      if (seq !== listSeq.current) return;
      setListError(errorMessage(err, "Your study sets could not be loaded."));
    }
  }

  useEffect(() => {
    if (active) void refreshSets();
  }, [active]);

  async function handleRemoveSetItem(setId: number, itemId: string) {
    if (busy) return;
    setBusy(`remove:${itemId}`);
    setActionError("");
    try {
      await apiFetch(`/api/study-sets/${setId}/items/${encodeURIComponent(itemId)}`, { method: "DELETE" });
      await refreshSets();
    } catch (err) {
      setActionError(`The item was not removed: ${errorMessage(err, "request failed")}`);
    } finally {
      setBusy("");
    }
  }

  async function handleDeleteSet(setId: number) {
    if (busy) return;
    setBusy(`delete:${setId}`);
    setActionError("");
    try {
      await apiFetch(`/api/study-sets/${setId}`, { method: "DELETE" });
      setConfirmDeleteId(null);
      if (selectedRef.current === setId) {
        detailSeq.current += 1;
        selectedRef.current = null;
        setSelectedSetId(null);
        setDetail(null);
      }
      await refreshSets();
    } catch (err) {
      setActionError(`The study set was not deleted: ${errorMessage(err, "request failed")}`);
    } finally {
      setBusy("");
    }
  }

  async function exportSet(set: StudySetSummary) {
    if (busy) return;
    setBusy("export");
    setActionError("");
    try {
      // The set is exported in full: search filters from the Topic Search tab do not apply here.
      await apiDownload(buildDossierUrl({ studySetId: set.study_set_id }, "md"), dossierFileName(set.name));
    } catch (err) {
      setActionError(`The dossier was not exported: ${errorMessage(err, "request failed")}`);
    } finally {
      setBusy("");
    }
  }

  const selectedSet = studySets.find((x) => x.study_set_id === selectedSetId) || null;
  const items = detail && detail.setId === selectedSetId ? detail.items : null;
  const isMastered = (it: TopicQueueItem) => progressOverrides[it.card_id]?.mastered ?? !!it.mastered;
  const masteredCount = items ? items.filter(isMastered).length : 0;

  function queueFor(set: StudySetSummary, setItems: TopicQueueItem[], index: number): TopicQueueState {
    return {
      title: set.name,
      items: setItems.map((it) => ({ ...it, mastered: isMastered(it) })),
      index,
      studySetId: set.study_set_id,
      // The stored query lets the reader ask where that search is printed in each item, and mark it.
      query: set.query || undefined,
    };
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[320px_1fr] gap-4">
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-3 space-y-2">
        <div className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)] px-1">
          My Saved Study Sets{listLoaded ? ` (${studySets.length})` : ""}
        </div>
        {listError ? (
          <ErrorNotice compact message={listError} onRetry={() => void refreshSets()} />
        ) : !listLoaded ? (
          <p className="text-xs text-[var(--ink-muted)] py-6 text-center" role="status">
            Loading study sets...
          </p>
        ) : studySets.length === 0 ? (
          <p className="text-xs text-[var(--ink-muted)] py-6 text-center">
            No study sets yet. Search any topic and click &ldquo;Save Study Set&rdquo;, or click &ldquo;+ Study Set&rdquo; inside any card.
          </p>
        ) : (
          studySets.map((s) => (
            <div
              key={s.study_set_id}
              className={`rounded-xl border p-2.5 transition ${
                selectedSetId === s.study_set_id
                  ? "border-[var(--primary)] bg-[var(--primary-soft)]"
                  : "border-transparent hover:border-[var(--border)] hover:bg-[var(--surface-2)]"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <button
                  type="button"
                  aria-current={selectedSetId === s.study_set_id ? "true" : undefined}
                  onClick={() => void loadSetDetail(s.study_set_id)}
                  className="cursor-pointer text-left flex-1 min-w-0"
                >
                  <div className="text-xs font-bold text-[var(--ink)] truncate">{s.name}</div>
                  <div className="text-[11px] font-mono-num text-[var(--ink-muted)] mt-0.5">
                    {s.mastered_count || 0} / {s.item_count} mastered
                  </div>
                </button>
                <button
                  type="button"
                  aria-label={`Delete study set ${s.name}`}
                  onClick={() => setConfirmDeleteId(confirmDeleteId === s.study_set_id ? null : s.study_set_id)}
                  className="cursor-pointer p-1.5 text-[var(--ink-muted)] hover:text-[var(--danger)]"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
              {confirmDeleteId === s.study_set_id && (
                <div
                  role="alert"
                  className="mt-2 rounded-lg border border-red-500/40 bg-[var(--surface)] p-2 text-[11px] space-y-1.5"
                >
                  <p className="font-semibold text-[var(--ink)]">
                    Delete &ldquo;{s.name}&rdquo; and its {s.item_count} saved items? This cannot be undone.
                  </p>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={!!busy}
                      onClick={() => void handleDeleteSet(s.study_set_id)}
                      className="cursor-pointer rounded-lg bg-red-600 px-2.5 py-1 font-semibold text-white disabled:opacity-50"
                    >
                      {busy === `delete:${s.study_set_id}` ? "Deleting..." : "Delete set"}
                    </button>
                    <button
                      type="button"
                      autoFocus
                      onClick={() => setConfirmDeleteId(null)}
                      className="cursor-pointer rounded-lg border border-[var(--border)] px-2.5 py-1 font-semibold"
                    >
                      Keep
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))
        )}
      </div>

      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 sm:p-5 min-w-0">
        {actionError && <ErrorNotice compact message={actionError} className="mb-3" />}
        {selectedSet ? (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] pb-3">
              <div className="min-w-0">
                <h2 className="text-base font-bold break-words">{selectedSet.name}</h2>
                <p className="text-xs text-[var(--ink-muted)]" role="status">
                  {items
                    ? `${items.length} of ${selectedSet.item_count} saved items shown · ${masteredCount} mastered`
                    : `${selectedSet.item_count} saved items`}
                </p>
                {items && items.length < selectedSet.item_count && (
                  <p className="text-[11px] font-semibold text-[var(--amber)]">
                    {selectedSet.item_count - items.length} saved ids no longer exist in the knowledge base and cannot be shown.
                  </p>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {items && items.length > 0 && (
                  <button
                    type="button"
                    onClick={() => onStartQueue(queueFor(selectedSet, items, 0))}
                    className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    <Play className="h-3.5 w-3.5" /> Study Queue
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => onLaunchFsrs({ studySetId: selectedSet.study_set_id, cram: true })}
                  className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-semibold"
                >
                  <Layers className="h-3.5 w-3.5 text-[var(--accent)]" /> Cram / FSRS
                </button>
                <button
                  type="button"
                  onClick={() => onLaunchToacs({ studySetId: selectedSet.study_set_id })}
                  className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-semibold"
                >
                  <Timer className="h-3.5 w-3.5 text-[var(--amber)]" /> TOACS
                </button>
                <button
                  type="button"
                  disabled={busy === "export"}
                  onClick={() => void exportSet(selectedSet)}
                  className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-semibold disabled:opacity-50"
                >
                  <Download className="h-3.5 w-3.5 text-[var(--primary)]" /> {busy === "export" ? "Exporting..." : "Export .md"}
                </button>
                <a
                  href={buildDossierUrl({ studySetId: selectedSet.study_set_id }, "html")}
                  target="_blank"
                  rel="noopener"
                  className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-semibold"
                >
                  <Printer className="h-3.5 w-3.5 text-[var(--primary)]" /> Print sheet
                </a>
              </div>
            </div>

            {detailError ? (
              <ErrorNotice message={detailError} onRetry={() => void loadSetDetail(selectedSet.study_set_id)} />
            ) : !items ? (
              <p className="text-xs text-[var(--ink-muted)] text-center py-8" role="status">
                Loading the items of this set...
              </p>
            ) : items.length === 0 ? (
              <p className="text-xs text-[var(--ink-muted)] text-center py-8">This set has no items yet.</p>
            ) : (
              <div className="space-y-2">
                {items.map((it, idx) => (
                  <div
                    key={it.card_id}
                    className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2.5"
                  >
                    <button
                      type="button"
                      onClick={() => onStartQueue(queueFor(selectedSet, items, idx))}
                      className="cursor-pointer flex-1 text-left min-w-0"
                    >
                      <div className="flex items-center gap-2">
                        <span className="font-mono-num text-[11px] text-[var(--ink-muted)]">#{idx + 1}</span>
                        <span className="text-xs font-bold text-[var(--ink)] truncate">{it.topic_title}</span>
                        {isMastered(it) && (
                          <span className="shrink-0" title="Mastered">
                            <CheckCircle2 className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                            <span className="sr-only">Mastered</span>
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] font-mono-num text-[var(--ink-muted)] mt-0.5">
                        Vol {it.volume} · {it.chapter_id} · T{it.tier} {it.is_raw_fallback ? "· Verbatim Source" : ""}
                      </div>
                    </button>
                    <button
                      type="button"
                      aria-label={`Remove ${it.topic_title} from ${selectedSet.name}`}
                      disabled={!!busy}
                      onClick={() => void handleRemoveSetItem(selectedSet.study_set_id, it.card_id)}
                      className="cursor-pointer p-1.5 text-[var(--ink-muted)] hover:text-[var(--danger)] disabled:opacity-50"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        ) : (
          <p className="text-xs text-[var(--ink-muted)] text-center py-12">
            {listError ? "Study sets are unavailable until the list loads." : "Select a Study Set on the left."}
          </p>
        )}
      </div>
    </div>
  );
}
