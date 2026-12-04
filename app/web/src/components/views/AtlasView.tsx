"use client";

import React, { useEffect, useRef, useState } from "react";
import { GitBranch, Image as ImageIcon, ShieldCheck } from "lucide-react";
import { apiFetch, errorMessage } from "@/lib/api";
import type { FlowchartItem, SuttonFigure } from "@/lib/types";
import { ErrorNotice } from "../ErrorNotice";
import { ImageLightbox } from "../ImageLightbox";

export interface AtlasFocus {
  figureId: string;
  nonce: number;
}

export const AtlasView = React.memo(function AtlasView({
  active,
  focus,
  onOpenCard,
}: {
  active: boolean;
  /** A flowchart hit from the search: switch to the flowchart list and scroll to exactly that flowchart. */
  focus: AtlasFocus | null;
  onOpenCard: (cardId: string) => void;
}) {
  const [subTab, setSubTab] = useState<"flowcharts" | "figures">("flowcharts");
  const [flowcharts, setFlowcharts] = useState<FlowchartItem[]>([]);
  const [flowchartsLoaded, setFlowchartsLoaded] = useState(false);
  const [flowchartsError, setFlowchartsError] = useState("");
  const [flowchartsNonce, setFlowchartsNonce] = useState(0);
  const [figures, setFigures] = useState<SuttonFigure[]>([]);
  const [figuresError, setFiguresError] = useState("");
  const [figuresNonce, setFiguresNonce] = useState(0);
  const [totalFigs, setTotalFigs] = useState(0);
  const [modality, setModality] = useState("");
  const [offset, setOffset] = useState(0);
  const [zoomFig, setZoomFig] = useState<SuttonFigure | null>(null);
  const [focusedId, setFocusedId] = useState<string | null>(null);
  const [scrollTarget, setScrollTarget] = useState<string | null>(null);
  const [focusMissing, setFocusMissing] = useState("");

  const flowchartRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const handledFocus = useRef(0);

  useEffect(() => {
    let cancelled = false;
    setFlowchartsError("");
    apiFetch<{ flowcharts: FlowchartItem[] }>("/api/flowcharts")
      .then((res) => {
        if (cancelled) return;
        setFlowcharts(res.flowcharts);
        setFlowchartsLoaded(true);
      })
      .catch((err) => {
        if (!cancelled) setFlowchartsError(errorMessage(err, "The flowcharts could not be loaded."));
      });
    return () => {
      cancelled = true;
    };
  }, [flowchartsNonce]);

  useEffect(() => {
    if (subTab !== "figures") return;
    let cancelled = false;
    setFiguresError("");
    const p = new URLSearchParams({ limit: "36", offset: String(offset) });
    if (modality) p.set("modality", modality);
    apiFetch<{ total: number; figures: SuttonFigure[] }>(`/api/figures?${p.toString()}`)
      .then((res) => {
        if (cancelled) return;
        setTotalFigs(res.total);
        setFigures(res.figures);
      })
      .catch((err) => {
        if (!cancelled) setFiguresError(errorMessage(err, "The figures could not be loaded."));
      });
    return () => {
      cancelled = true;
    };
  }, [subTab, modality, offset, figuresNonce]);

  // A flowchart hit: show the flowchart list and remember which flowchart to bring into view.
  useEffect(() => {
    if (!focus || focus.nonce === handledFocus.current) return;
    handledFocus.current = focus.nonce;
    setSubTab("flowcharts");
    setFocusedId(focus.figureId);
    setScrollTarget(focus.figureId);
    setFocusMissing("");
  }, [focus]);

  // Scroll only once the view is visible and the list is rendered; a hidden view cannot be scrolled.
  useEffect(() => {
    if (!scrollTarget || !active || subTab !== "flowcharts" || !flowchartsLoaded) return;
    const el = flowchartRefs.current[scrollTarget];
    if (el) el.scrollIntoView({ block: "start" });
    else setFocusMissing(`Flowchart ${scrollTarget} is not in the verified flowchart list.`);
    setScrollTarget(null);
  }, [scrollTarget, active, subTab, flowchartsLoaded]);

  return (
    <div className="space-y-4 pb-10">
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            aria-pressed={subTab === "flowcharts"}
            onClick={() => setSubTab("flowcharts")}
            className={`cursor-pointer inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-semibold transition ${
              subTab === "flowcharts" ? "bg-[var(--primary)] text-white" : "bg-[var(--surface-2)] text-[var(--ink-muted)]"
            }`}
          >
            <GitBranch className="h-3.5 w-3.5" /> Verified Flowcharts{flowchartsLoaded ? ` (${flowcharts.length})` : ""}
          </button>
          <button
            type="button"
            aria-pressed={subTab === "figures"}
            onClick={() => setSubTab("figures")}
            className={`cursor-pointer inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-semibold transition ${
              subTab === "figures" ? "bg-[var(--primary)] text-white" : "bg-[var(--surface-2)] text-[var(--ink-muted)]"
            }`}
          >
            <ImageIcon className="h-3.5 w-3.5" /> Sutton Figures Atlas
          </button>
        </div>

        {subTab === "figures" && (
          <div className="flex items-center gap-2">
            <select
              aria-label="Modality Filter"
              value={modality}
              onChange={(e) => {
                setModality(e.target.value);
                setOffset(0);
              }}
              className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs font-semibold"
            >
              <option value="">All Modalities ({totalFigs})</option>
              <option value="CT">CT</option>
              <option value="MRI">MRI</option>
              <option value="US">Ultrasound</option>
              <option value="Radiograph">Radiograph</option>
              <option value="Angiography">Angiography</option>
            </select>
          </div>
        )}
      </div>

      {subTab === "flowcharts" ? (
        <div className="space-y-4">
          {focusMissing && <ErrorNotice message={focusMissing} />}
          {flowchartsError ? (
            <ErrorNotice message={flowchartsError} onRetry={() => setFlowchartsNonce((n) => n + 1)} />
          ) : !flowchartsLoaded ? (
            <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center text-xs text-[var(--ink-muted)]" role="status">
              Loading flowcharts...
            </div>
          ) : flowcharts.length === 0 ? (
            <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center text-xs text-[var(--ink-muted)]">
              No verified flowcharts are available yet.
            </div>
          ) : (
            flowcharts.map((fc) => {
              const focused = focusedId === fc.figure_id;
              return (
                <div
                  key={fc.figure_id}
                  ref={(el) => {
                    flowchartRefs.current[fc.figure_id] = el;
                  }}
                  className={`scroll-mt-16 rounded-2xl border bg-[var(--surface)] p-4 sm:p-5 space-y-3 ${
                    focused ? "border-[var(--primary)] ring-2 ring-[var(--primary)]/40" : "border-[var(--border)]"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <span className="font-mono-num text-xs font-bold text-[var(--primary)]">
                        {fc.chapter_id} · {fc.label}
                      </span>
                      <h2 className="text-base font-bold mt-0.5">{fc.entry_node}</h2>
                      {focused && (
                        <span className="inline-block mt-1 rounded bg-[var(--primary-soft)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--primary)]">
                          Opened from your search
                        </span>
                      )}
                    </div>
                    <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-[var(--accent-soft)] px-2.5 py-1 text-[11px] font-semibold text-[var(--accent)]">
                      <ShieldCheck className="h-3.5 w-3.5" /> Codex {fc.verified_status}
                    </span>
                  </div>

                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 items-start">
                    <img
                      src={`/media/${fc.media_rel}`}
                      alt={fc.caption}
                      className="w-full rounded-xl border border-[var(--border)] bg-white object-contain max-h-96"
                    />
                    <div className="space-y-2 text-xs">
                      {fc.rules.map((r, i) => (
                        <div key={i} className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
                          <div className="font-semibold text-[var(--ink)]">{r.condition_path}</div>
                          <div className="font-semibold text-[var(--accent)] mt-0.5">→ {r.action_or_diagnosis}</div>
                        </div>
                      ))}
                      {fc.key_cutoffs.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          {fc.key_cutoffs.map((k, idx) => (
                            <span key={idx} className="font-mono-num rounded bg-[var(--amber-soft)] text-[var(--amber)] px-2 py-0.5 text-[11px] font-semibold">
                              {k}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              );
            })
          )}
        </div>
      ) : (
        <div className="space-y-4">
          {figuresError && <ErrorNotice message={figuresError} onRetry={() => setFiguresNonce((n) => n + 1)} />}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3.5">
            {figures.map((f) => (
              <div key={f.figure_id} className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-3 flex flex-col justify-between gap-2.5">
                <button type="button" onClick={() => setZoomFig(f)} className="cursor-pointer text-left">
                  <img src={`/media/${f.media_rel}`} alt={f.caption} loading="lazy" className="w-full h-48 object-contain rounded-xl bg-slate-950" />
                  <div className="mt-2">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="font-bold text-[var(--primary)]">{f.label}</span>
                      <span className="font-mono-num text-[var(--ink-muted)]">{f.chapter_id}</span>
                    </div>
                    <p className="text-xs text-[var(--ink-muted)] line-clamp-2 mt-1">{f.caption}</p>
                  </div>
                </button>
                {f.card_id && (
                  <button
                    type="button"
                    onClick={() => onOpenCard(f.card_id!)}
                    className="cursor-pointer text-left text-[11px] font-semibold text-[var(--primary)] hover:underline"
                  >
                    Open Linked Study Card →
                  </button>
                )}
              </div>
            ))}
          </div>

          <div className="flex items-center justify-between">
            <button
              type="button"
              disabled={offset === 0}
              onClick={() => setOffset((o) => Math.max(0, o - 36))}
              className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-semibold disabled:opacity-40"
            >
              Previous
            </button>
            <span className="font-mono-num text-xs text-[var(--ink-muted)]" role="status">
              {totalFigs === 0 ? "No figures" : `Showing ${offset + 1}–${Math.min(totalFigs, offset + figures.length)} of ${totalFigs}`}
            </span>
            <button
              type="button"
              disabled={offset + 36 >= totalFigs}
              onClick={() => setOffset((o) => o + 36)}
              className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-semibold disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </div>
      )}

      {zoomFig && (
        <ImageLightbox label={zoomFig.label} caption={zoomFig.caption} mediaRel={zoomFig.media_rel} onClose={() => setZoomFig(null)} />
      )}
    </div>
  );
});
