"use client";

import React, { useEffect, useRef, useState } from "react";
import { CheckCircle2, Eye, RefreshCw, Search, Timer, XCircle } from "lucide-react";
import { ApiError, apiFetch, errorMessage, SEARCH_QUERY_MAX, tierBadgeClass } from "@/lib/api";
import { useLatestRef } from "@/lib/hooks";
import { buildToacsNextBody, hasAnyRevisionFilter, type ToacsFilters } from "@/lib/requests";
import type { CardDetailResponse, LaunchRequest, ToacsCase } from "@/lib/types";
import { useRevisionLists } from "@/lib/useRevisionLists";
import { ErrorNotice } from "../ErrorNotice";

export const ToacsView = React.memo(function ToacsView({
  active,
  onOpenInReader,
  launch,
  onLaunchConsumed,
}: {
  /** False while another tab is shown: coverage and the current case stay, the countdown pauses. */
  active: boolean;
  onOpenInReader: (cardId: string) => void;
  /** One-shot launch from the Explorer; applied once, then cleared by the shell. */
  launch: LaunchRequest | null;
  onLaunchConsumed: () => void;
}) {
  const [tier, setTier] = useState<number | null>(1);
  const [volume, setVolume] = useState<number | null>(null);
  const [chapterId, setChapterId] = useState<string>("");
  const [query, setQuery] = useState<string>("");
  const [exact, setExact] = useState<boolean>(false);
  const [studySetId, setStudySetId] = useState<string>("");
  const [folderId, setFolderId] = useState<string>("");
  const [bookmarkedOnly, setBookmarkedOnly] = useState<boolean>(false);
  // Checked by default: the unfiltered spotter is a figure drill. Topic launches clear it for full coverage.
  const [imagesOnly, setImagesOnly] = useState<boolean>(true);
  const [timerMode, setTimerMode] = useState<number>(180);
  const [reloadNonce, setReloadNonce] = useState(0);

  const { chapters, studySets, folders, listsError, reloadLists } = useRevisionLists(active);

  const [secondsLeft, setSecondsLeft] = useState<number>(180);
  const [running, setRunning] = useState(false);
  const [spotter, setSpotter] = useState<ToacsCase | null>(null);
  const [revealed, setRevealed] = useState<CardDetailResponse | null>(null);
  const [graded, setGraded] = useState<string>("");
  const [seenIds, setSeenIds] = useState<string[]>([]);
  const [loadingCase, setLoadingCase] = useState(true);
  // The server's own words when the pool is empty (its 404 says how many items are verbatim-only or lack figures).
  const [noCases, setNoCases] = useState("");
  const [caseError, setCaseError] = useState("");
  const [revealBusy, setRevealBusy] = useState(false);
  const [revealError, setRevealError] = useState("");
  const [gradeBusy, setGradeBusy] = useState(false);
  const [gradeError, setGradeError] = useState("");

  const caseSeq = useRef(0);
  const gradeBusyRef = useRef(false);

  const filters: ToacsFilters = { tier, volume, chapterId, query, exact, studySetId, folderId, bookmarkedOnly, imagesOnly };
  const filterSig = JSON.stringify([tier, volume, chapterId, query.trim(), exact, studySetId, folderId, bookmarkedOnly, imagesOnly]);
  const coverageRef = useLatestRef({ seenIds, currentCardId: spotter ? spotter.card_id : null, timerMode });

  useEffect(() => {
    if (!launch) return;
    const p = launch.params;
    setQuery((p.q || "").slice(0, SEARCH_QUERY_MAX));
    setExact(!!p.exact);
    setStudySetId(p.studySetId ? String(p.studySetId) : "");
    setFolderId(p.folderId ? String(p.folderId) : "");
    setBookmarkedOnly(!!p.bookmarkedOnly);
    setChapterId(p.chapterId || "");
    setVolume(p.volume ?? null);
    setTier(p.tier ?? null);
    // A topic drill covers every matched card, including text vivas without figures.
    setImagesOnly(false);
    setReloadNonce((n) => n + 1);
    onLaunchConsumed();
  }, [launch]);

  async function loadNextCase(reset: boolean, id: number = ++caseSeq.current) {
    const coverage = coverageRef.current;
    setRevealed(null);
    setGraded("");
    setNoCases("");
    setCaseError("");
    setRevealError("");
    setGradeError("");
    setRunning(false);
    setLoadingCase(true);
    const activeSeen = reset ? [] : coverage.seenIds;
    // POST: the seen list grows with every case and must not travel in the URL.
    const body = buildToacsNextBody(filters, { seenIds: activeSeen, currentCardId: coverage.currentCardId, reset });
    try {
      const next = await apiFetch<ToacsCase>("/api/toacs/next", { method: "POST", body: JSON.stringify(body) });
      if (id !== caseSeq.current) return;
      setSpotter(next);
      setSeenIds(next.cycle_reset ? [next.card_id] : [...activeSeen.filter((x) => x !== next.card_id), next.card_id]);
      setSecondsLeft(coverage.timerMode);
      setRunning(coverage.timerMode > 0);
    } catch (err) {
      if (id !== caseSeq.current) return;
      setSpotter(null);
      // Only this request's 404 means "the pool is empty"; its detail is kept and shown as sent.
      if (err instanceof ApiError && err.status === 404) setNoCases(err.message || "No TOACS cases match these filters.");
      else setCaseError(errorMessage(err, "The next case could not be loaded."));
    } finally {
      if (id === caseSeq.current) setLoadingCase(false);
    }
  }

  useEffect(() => {
    // Invalidate at once: a case still in flight for the previous filters must not be shown.
    const id = ++caseSeq.current;
    setLoadingCase(true);
    const t = window.setTimeout(() => {
      setSeenIds([]);
      void loadNextCase(true, id);
    }, 180);
    return () => window.clearTimeout(t);
  }, [filterSig, reloadNonce]);

  useEffect(() => {
    if (!active || !running || timerMode === 0) return;
    const t = window.setInterval(() => {
      setSecondsLeft((s) => (s > 0 ? s - 1 : 0));
    }, 1000);
    return () => window.clearInterval(t);
  }, [active, running, timerMode]);

  async function handleReveal() {
    if (!spotter || revealBusy) return;
    const seq = caseSeq.current;
    setRunning(false);
    setRevealBusy(true);
    setRevealError("");
    try {
      const full = await apiFetch<CardDetailResponse>(`/api/cards/${encodeURIComponent(spotter.card_id)}`);
      if (seq !== caseSeq.current) return;
      setRevealed(full);
    } catch (err) {
      if (seq !== caseSeq.current) return;
      setRevealError(errorMessage(err, "The answer could not be loaded."));
    } finally {
      setRevealBusy(false);
    }
  }

  async function submitGrade(grade: "pass" | "borderline" | "fail") {
    // One recorded attempt per case.
    if (!spotter || graded || gradeBusyRef.current) return;
    gradeBusyRef.current = true;
    setGradeBusy(true);
    setGradeError("");
    const seq = caseSeq.current;
    const elapsed = timerMode > 0 ? Math.max(1, timerMode - secondsLeft) : 0;
    try {
      await apiFetch("/api/toacs/attempt", {
        method: "POST",
        body: JSON.stringify({ card_id: spotter.card_id, grade, elapsed_sec: elapsed, timer_mode_sec: timerMode }),
      });
      if (seq === caseSeq.current) setGraded(grade);
    } catch (err) {
      if (seq === caseSeq.current) setGradeError(`The grade was not recorded: ${errorMessage(err, "request failed")}`);
    } finally {
      gradeBusyRef.current = false;
      setGradeBusy(false);
    }
  }

  function resetFilters() {
    setTier(1);
    setVolume(null);
    setChapterId("");
    setQuery("");
    setExact(false);
    setStudySetId("");
    setFolderId("");
    setBookmarkedOnly(false);
    setImagesOnly(true);
  }

  function changeVolume(next: number | null) {
    setVolume(next);
    if (next && chapterId) {
      const ch = chapters.find((c) => c.chapter_id === chapterId);
      if (ch && ch.volume !== next) setChapterId("");
    }
  }

  const mm = String(Math.floor(secondsLeft / 60)).padStart(2, "0");
  const ss = String(secondsLeft % 60).padStart(2, "0");
  const visibleChapters = chapters.filter((c) => !volume || c.volume === volume);
  const scoped = hasAnyRevisionFilter({ ...filters, tier: tier === 1 ? null : tier });
  const meta = spotter?.pool_meta || null;

  return (
    <div className="space-y-4 pb-10">
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-lg font-bold flex items-center gap-2">
              <Timer className="h-5 w-5 text-[var(--amber)]" /> Blind TOACS Viva Spotter
            </h1>
            <p className="text-xs text-[var(--ink-muted)]">
              Non-repeating topic coverage across Vol 1 &amp; 2 — diagnoses &amp; captions withheld until reveal.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="TOACS Timer"
              value={timerMode}
              onChange={(e) => {
                const v = Number(e.target.value);
                setTimerMode(v);
                setSecondsLeft(v);
                setRunning(v > 0 && !!spotter && !revealed);
              }}
              className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs font-semibold"
            >
              <option value={180}>3-Min Spotter</option>
              <option value={300}>5-Min Viva</option>
              <option value={0}>Untimed</option>
            </select>

            {timerMode > 0 && (
              <div
                role="timer"
                aria-label={`Time left ${mm}:${ss}`}
                className={`font-mono-num rounded-xl px-3 py-1.5 text-sm font-bold border ${
                  secondsLeft <= 20
                    ? "border-red-500 text-[var(--danger)] bg-[var(--danger-soft)]"
                    : "border-[var(--border)] bg-[var(--surface-2)]"
                }`}
              >
                {mm}:{ss}
              </div>
            )}

            <button
              type="button"
              disabled={loadingCase}
              onClick={() => void loadNextCase(false)}
              className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Next Blind Case
            </button>
          </div>
        </div>

        {/* Topic / Study Set / Folder / Volume / Chapter / Tier / Image Mode Filters */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2 text-xs pt-2 border-t border-[var(--border)] [&>*]:min-w-0">
          <div className="relative sm:col-span-2 flex items-center gap-1.5">
            <div className="relative flex-1 min-w-0">
              <Search className="h-3.5 w-3.5 text-[var(--ink-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                maxLength={SEARCH_QUERY_MAX}
                aria-label="TOACS topic or keyword"
                placeholder="Topic / keyword (e.g. HRCT, temporal bone)..."
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] pl-8 pr-3 py-1.5 text-xs outline-none focus:ring-2 focus:ring-[var(--primary)]"
              />
            </div>
            <button
              type="button"
              aria-pressed={exact}
              onClick={() => setExact((v) => !v)}
              className={`cursor-pointer rounded-xl border px-2.5 py-1.5 font-semibold ${
                exact
                  ? "border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]"
                  : "border-[var(--border)] text-[var(--ink-muted)]"
              }`}
            >
              Exact
            </button>
          </div>

          <select
            aria-label="TOACS Study Set"
            value={studySetId}
            onChange={(e) => setStudySetId(e.target.value)}
            className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-semibold"
          >
            <option value="">All Study Sets</option>
            {studySetId && !studySets.some((s) => String(s.study_set_id) === studySetId) && (
              <option value={studySetId}>Set #{studySetId}</option>
            )}
            {studySets.map((s) => (
              <option key={s.study_set_id} value={s.study_set_id}>
                Set: {s.name} ({s.item_count})
              </option>
            ))}
          </select>

          <select
            aria-label="TOACS Folder"
            value={folderId}
            onChange={(e) => setFolderId(e.target.value)}
            className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-semibold"
          >
            <option value="">All Notebook Folders</option>
            {folderId && !folders.some((f) => String(f.folder_id) === folderId) && <option value={folderId}>Folder #{folderId}</option>}
            {folders.map((f) => (
              <option key={f.folder_id} value={f.folder_id}>
                Folder: {f.name}
              </option>
            ))}
          </select>

          <select
            aria-label="TOACS Volume"
            value={volume || ""}
            onChange={(e) => changeVolume(e.target.value ? Number(e.target.value) : null)}
            className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-semibold"
          >
            <option value="">Vol 1 &amp; Vol 2</option>
            <option value="1">Vol 1 Only</option>
            <option value="2">Vol 2 Only</option>
          </select>

          <select
            aria-label="TOACS Chapter"
            value={chapterId}
            onChange={(e) => setChapterId(e.target.value)}
            className="min-w-0 rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-semibold"
          >
            <option value="">All Chapters{volume ? ` (Vol ${volume})` : ""}</option>
            {chapterId && !visibleChapters.some((c) => c.chapter_id === chapterId) && <option value={chapterId}>{chapterId}</option>}
            {visibleChapters.map((c) => (
              <option key={c.chapter_id} value={c.chapter_id}>
                {c.chapter_id}: {c.title}
              </option>
            ))}
          </select>

          <select
            aria-label="Tier Filter"
            value={tier || ""}
            onChange={(e) => setTier(e.target.value ? Number(e.target.value) : null)}
            className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 font-semibold"
          >
            <option value="1">Tier 1 Core</option>
            <option value="2">Tier 2 Moderate</option>
            <option value="3">Tier 3 Low Yield</option>
            <option value="">All Tiers</option>
          </select>

          <div className="flex flex-wrap items-center gap-2">
            <label className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 font-semibold">
              <input
                type="checkbox"
                checked={imagesOnly}
                onChange={(e) => setImagesOnly(e.target.checked)}
                className="accent-[var(--primary)]"
              />
              <span>Figures Only</span>
            </label>
            <label className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 font-semibold">
              <input
                type="checkbox"
                checked={bookmarkedOnly}
                onChange={(e) => setBookmarkedOnly(e.target.checked)}
                className="accent-[var(--primary)]"
              />
              <span>Bookmarks Only</span>
            </label>
          </div>
        </div>

        {listsError && <ErrorNotice compact message={listsError} onRetry={() => void reloadLists()} />}

        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ink-muted)]">
          <span>
            {imagesOnly
              ? "Figures Only is on: cards without figures are left out of the pool."
              : "Text vivas are included: cards without figures appear as text-based cases."}
          </span>
          {scoped && (
            <button type="button" onClick={resetFilters} className="cursor-pointer py-1 font-semibold text-[var(--primary)] hover:underline">
              Clear filters: back to the Tier 1 figure spotter
            </button>
          )}
        </div>
      </div>

      {caseError && (
        <ErrorNotice
          message={`The next case could not be loaded, so coverage has not advanced: ${caseError}`}
          onRetry={() => void loadNextCase(seenIds.length === 0)}
        />
      )}

      {noCases && (
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 sm:p-8 text-center text-xs text-[var(--ink-muted)] space-y-3">
          <p className="text-sm font-semibold text-[var(--ink)] break-words" role="status">
            {noCases}
          </p>
          <p>
            Verbatim-only sections have no viva yet; try &ldquo;All Tiers&rdquo; or uncheck &ldquo;Figures Only&rdquo;.
          </p>
          <div className="flex flex-wrap items-center justify-center gap-2">
            {imagesOnly && (
              <button
                type="button"
                onClick={() => setImagesOnly(false)}
                className="cursor-pointer rounded-xl border border-[var(--primary)] bg-[var(--surface)] px-3 py-2 font-semibold text-[var(--primary)]"
              >
                Untick Figures Only
              </button>
            )}
            {tier !== null && (
              <button
                type="button"
                onClick={() => setTier(null)}
                className="cursor-pointer rounded-xl border border-[var(--primary)] bg-[var(--surface)] px-3 py-2 font-semibold text-[var(--primary)]"
              >
                Include All Tiers
              </button>
            )}
            <button
              type="button"
              disabled={loadingCase}
              onClick={() => setReloadNonce((n) => n + 1)}
              className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-2 font-semibold text-[var(--ink)] disabled:opacity-60"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> {loadingCase ? "Checking..." : "Retry"}
            </button>
          </div>
        </div>
      )}

      {loadingCase && !spotter && !caseError && !noCases && (
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center text-xs text-[var(--ink-muted)]" role="status">
          Loading a blind case...
        </div>
      )}

      {spotter && (
        <div
          aria-busy={loadingCase}
          className={`rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 space-y-4 ${loadingCase ? "opacity-60" : ""}`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className={`text-xs font-bold px-2 py-0.5 rounded border ${tierBadgeClass(spotter.tier)}`}>
                Tier {spotter.tier} · Volume {spotter.volume}
              </span>
              {spotter.pool_total !== undefined && (
                <span className="font-mono-num text-xs rounded-lg bg-[var(--surface-2)] px-2.5 py-0.5 text-[var(--ink-muted)]" role="status">
                  Case {spotter.covered_count} of {spotter.pool_total} covered
                  {spotter.cycle_reset ? " (cycle restarted)" : ""}
                </span>
              )}
              {meta && (
                <span className="text-[11px] text-[var(--ink-muted)]" role="status">
                  {meta.matched_items} matched study items
                  {meta.raw_only_items > 0 ? ` · ${meta.raw_only_items} verbatim-only items have no viva yet` : ""}
                  {meta.without_figures > 0 ? ` · ${meta.without_figures} without figures hidden` : ""}
                </span>
              )}
            </div>
            {!revealed && (
              <button
                type="button"
                disabled={revealBusy || loadingCase}
                onClick={() => void handleReveal()}
                className="cursor-pointer inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 px-4 py-2 text-xs font-semibold text-white disabled:opacity-60"
              >
                <Eye className="h-4 w-4" /> {revealBusy ? "Loading answer..." : "Reveal Answer & Examiner Script"}
              </button>
            )}
          </div>

          {revealError && <ErrorNotice compact message={revealError} onRetry={() => void handleReveal()} />}

          <p className="text-sm font-medium text-[var(--ink)]">{spotter.blind_prompt}</p>

          {spotter.images.length > 0 ? (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {spotter.images.map((im, i) => (
                <div key={i} className="rounded-xl border border-[var(--border)] bg-slate-950 p-3">
                  <img src={`/media/${im.media_rel}`} alt={`Blind case image ${i + 1}`} className="w-full max-h-80 object-contain mx-auto" />
                  <div className="text-[11px] text-slate-400 text-center mt-2">
                    Blind Panel #{i + 1} · {im.modalities.join(", ") || "Diagnostic Image"}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--ink-muted)]">
              Text-based Physics/Clinical Viva vignette (reveal for examiner Q&amp;A).
            </div>
          )}

          {revealed && (
            <div className="border-t border-[var(--border)] pt-4 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-[11px] font-bold uppercase text-[var(--accent)]">Verified Diagnosis &amp; Core Pattern</div>
                  <h2 className="text-lg font-bold">{revealed.card.topic_title}</h2>
                </div>
                <button
                  type="button"
                  onClick={() => onOpenInReader(revealed.card_id)}
                  title="Coverage and this case are kept while you read the card"
                  className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 text-xs font-semibold"
                >
                  Open Full Card in Reader
                </button>
              </div>

              <p className="text-sm text-[var(--ink)]">{revealed.card.core_pattern}</p>

              <div className="rounded-xl bg-[var(--viva-bg)] text-[var(--viva-ink)] p-4 text-sm leading-relaxed">
                {revealed.card.toacs_viva_script}
              </div>

              {gradeError && <ErrorNotice compact message={gradeError} />}

              <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
                <span className="text-xs font-semibold text-[var(--ink-muted)]" role="status">
                  {graded ? `Recorded: ${graded.toUpperCase()}` : gradeBusy ? "Recording..." : "Grade your blind viva performance:"}
                </span>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={!!graded || gradeBusy}
                    onClick={() => void submitGrade("pass")}
                    className="cursor-pointer inline-flex items-center gap-1 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white disabled:opacity-50"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" /> Pass
                  </button>
                  <button
                    type="button"
                    disabled={!!graded || gradeBusy}
                    onClick={() => void submitGrade("borderline")}
                    className="cursor-pointer rounded-xl bg-amber-600 px-3.5 py-2 text-xs font-semibold text-white disabled:opacity-50"
                  >
                    Borderline
                  </button>
                  <button
                    type="button"
                    disabled={!!graded || gradeBusy}
                    onClick={() => void submitGrade("fail")}
                    className="cursor-pointer inline-flex items-center gap-1 rounded-xl bg-red-600 px-3.5 py-2 text-xs font-semibold text-white disabled:opacity-50"
                  >
                    <XCircle className="h-3.5 w-3.5" /> Missed
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
});
