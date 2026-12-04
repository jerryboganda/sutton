"use client";

import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  BookOpen,
  Compass,
  GitBranch,
  Image as ImageIcon,
  Layers,
  LayoutDashboard,
  LogOut,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Settings,
  Stethoscope,
  StickyNote,
  Sun,
  Timer,
} from "lucide-react";
import { apiFetch, errorMessage } from "@/lib/api";
import { daysToExam } from "@/lib/format";
import { hasModifierKey, isTypingTarget, useLatestRef, useStableCallback } from "@/lib/hooks";
import {
  EARLIER_QUEUE_MAX,
  hasQueueProgress,
  parseStoredSession,
  patchQueueItem,
  pushEarlierQueue,
  QUEUE_STORAGE_KEY,
  queueMasteredCount,
  queueSignature,
  resolveCardOpen,
  serializeSession,
  stepQueueState,
  withProgressOverrides,
  type StoredSession,
} from "@/lib/queue";
import type {
  CardOpenContext,
  ExplorerLaunch,
  LaunchRequest,
  ProgressFlags,
  ResultLayer,
  TopicLaunchParams,
  TopicQueueState,
  UserProfile,
} from "@/lib/types";
import { CommandSearchModal } from "./CommandSearchModal";
import { ErrorNotice } from "./ErrorNotice";
import { DashboardData, DashboardView } from "./views/DashboardView";
import { ReaderWorkspace, type ChapterRequest, type ReaderCardContext, type ReaderIntent } from "./views/ReaderWorkspace";
import { TopicExplorerView } from "./views/TopicExplorerView";
import { CorrelatorView } from "./views/CorrelatorView";
import { ToacsView } from "./views/ToacsView";
import { FsrsView } from "./views/FsrsView";
import { AtlasView, type AtlasFocus } from "./views/AtlasView";
import { NotebookView } from "./views/NotebookView";
import { AdminAndProfileView } from "./views/AdminAndProfileView";

function loadStoredSession(userId: number): StoredSession | null {
  if (typeof window === "undefined") return null;
  try {
    return parseStoredSession(window.sessionStorage.getItem(QUEUE_STORAGE_KEY), userId);
  } catch {
    return null;
  }
}

/** A visited view stays mounted (its state, loaded pages and timers survive) and is only hidden while inactive. */
function Pane({ show, children }: { show: boolean; children: React.ReactNode }) {
  return <div hidden={!show}>{children}</div>;
}

export function AppShell({
  user,
  onUserChange,
  onLogout,
}: {
  user: UserProfile;
  onUserChange: (u: UserProfile) => void;
  onLogout: () => void;
}) {
  const [stored] = useState(() => loadStoredSession(user.user_id));
  const [tab, setTab] = useState<string>("dashboard");
  const [visited, setVisited] = useState<Record<string, boolean>>({ dashboard: true });
  const [selectedCardId, setSelectedCardId] = useState<string | null>(() => {
    if (!stored || (!stored.queue && stored.previousQueues.length === 0)) return null;
    const q = stored.queue;
    return q && !q.paused ? q.items[q.index].card_id : stored.selectedCardId;
  });
  const [topicQueue, setTopicQueue] = useState<TopicQueueState | null>(stored ? stored.queue : null);
  // Queues replaced by a later one, most recent first; each stays resumable from the reader.
  const [previousQueues, setPreviousQueues] = useState<TopicQueueState[]>(stored ? stored.previousQueues : []);
  const [queueNotice, setQueueNotice] = useState("");
  const [cardContext, setCardContext] = useState<ReaderCardContext | null>(null);
  const [matchIntent, setMatchIntent] = useState<ReaderIntent | null>(null);
  const [chapterRequest, setChapterRequest] = useState<ChapterRequest | null>(null);
  const [progressOverrides, setProgressOverrides] = useState<Record<string, ProgressFlags>>({});
  const [explorerLaunch, setExplorerLaunch] = useState<ExplorerLaunch | null>(null);
  const [fsrsLaunch, setFsrsLaunch] = useState<LaunchRequest | null>(null);
  const [toacsLaunch, setToacsLaunch] = useState<LaunchRequest | null>(null);
  const [atlasFocus, setAtlasFocus] = useState<AtlasFocus | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);
  const [dashboard, setDashboard] = useState<DashboardData | null>(null);
  const [dashboardError, setDashboardError] = useState("");
  const [dark, setDark] = useState<boolean>(user.theme === "dark");
  const [collapsed, setCollapsed] = useState(false);

  const nonceRef = useRef(0);
  const dashboardSeq = useRef(0);
  const loggingOut = useRef(false);
  const scrollPositions = useRef<Record<string, number>>({});
  // The refs are the source of truth and are written synchronously by applyQueue / applyPrevious / recordOverride
  // (the only writers). Deriving the next value from state that has not rendered yet lost updates: a mastered tick
  // saved just before a J / K step was overwritten by the step.
  const queueRef = useRef(topicQueue);
  const previousQueuesRef = useRef(previousQueues);
  const overridesRef = useRef(progressOverrides);
  const tabRef = useLatestRef(tab);
  const dashboardRef = useLatestRef(dashboard);
  const selectedCardRef = useLatestRef(selectedCardId);

  const nextNonce = () => ++nonceRef.current;

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
  }, [dark]);

  function loadDashboard() {
    const id = ++dashboardSeq.current;
    setDashboardError("");
    // The daily goal counts the reader's calendar day, so the browser says how far its clock is from UTC.
    apiFetch<DashboardData>(`/api/dashboard?tz_offset=${new Date().getTimezoneOffset()}`)
      .then((d) => {
        if (id === dashboardSeq.current) setDashboard(d);
      })
      .catch((err) => {
        if (id === dashboardSeq.current) setDashboardError(errorMessage(err, "The dashboard could not be loaded."));
      });
  }

  // The dashboard stays mounted and refreshes each time it becomes the active view.
  useEffect(() => {
    if (tab === "dashboard" || !dashboardRef.current) loadDashboard();
  }, [tab]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearchOpen(true);
      } else if (e.key === "/" && !hasModifierKey(e) && !isTypingTarget(e.target)) {
        e.preventDefault();
        setSearchOpen(true);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // ---- Topic queue persistence: a reload (or an expired session) resumes the queue at its position ----

  function persistSession() {
    if (loggingOut.current || typeof window === "undefined") return;
    const queue = queueRef.current;
    const earlier = previousQueuesRef.current;
    try {
      if (!queue && earlier.length === 0) {
        window.sessionStorage.removeItem(QUEUE_STORAGE_KEY);
      } else {
        window.sessionStorage.setItem(
          QUEUE_STORAGE_KEY,
          serializeSession({
            userId: user.user_id,
            selectedCardId: selectedCardRef.current,
            queue,
            previousQueues: earlier,
          })
        );
      }
    } catch {
      // Storage is full or unavailable. An older snapshot must not stay behind: a reload would restore a queue
      // state that is no longer true. Without one the queue still works for this page view.
      try {
        window.sessionStorage.removeItem(QUEUE_STORAGE_KEY);
      } catch {
        /* storage unavailable */
      }
    }
  }

  useEffect(() => {
    const t = window.setTimeout(persistSession, 250);
    return () => window.clearTimeout(t);
  }, [topicQueue, previousQueues, selectedCardId]);

  useEffect(() => {
    window.addEventListener("pagehide", persistSession);
    return () => {
      window.removeEventListener("pagehide", persistSession);
      persistSession();
    };
  }, []);

  function handleLogout() {
    loggingOut.current = true;
    try {
      window.sessionStorage.removeItem(QUEUE_STORAGE_KEY);
    } catch {
      /* ignore */
    }
    onLogout();
  }

  // ---- Navigation: per-view scroll positions survive tab switches ----

  const switchTab = useStableCallback((next: string) => {
    if (next !== tabRef.current) scrollPositions.current[tabRef.current] = window.scrollY;
    setVisited((prev) => (prev[next] ? prev : { ...prev, [next]: true }));
    setTab(next);
  });

  useLayoutEffect(() => {
    window.scrollTo(0, scrollPositions.current[tab] ?? 0);
  }, [tab]);

  async function toggleTheme() {
    const next = !dark;
    setDark(next);
    try {
      const res = await apiFetch<{ user: UserProfile }>("/api/auth/profile", {
        method: "PATCH",
        body: JSON.stringify({ theme: next ? "dark" : "light" }),
      });
      onUserChange(res.user);
    } catch {
      /* keep local preference */
    }
  }

  // ---- Topic queue: every change goes through these functions, so the queue is never dropped by accident ----

  function applyQueue(next: TopicQueueState | null) {
    queueRef.current = next;
    setTopicQueue(next);
  }

  /** Writes the earlier queues; an unchanged list keeps its identity so nothing re-renders for it. */
  function applyPrevious(next: TopicQueueState[]) {
    const cur = previousQueuesRef.current;
    if (next.length === cur.length && next.every((q, i) => q === cur[i])) return;
    previousQueuesRef.current = next;
    setPreviousQueues(next);
  }

  function recordOverride(cardId: string, flags: ProgressFlags) {
    const known = overridesRef.current[cardId];
    if (known && known.mastered === flags.mastered && known.bookmarked === flags.bookmarked) return;
    const next = { ...overridesRef.current, [cardId]: flags };
    overridesRef.current = next;
    setProgressOverrides(next);
  }

  function selectCard(cardId: string, ctx?: CardOpenContext) {
    // Member of the running queue: jump to it. Anything else: the queue is paused, never discarded.
    const q = queueRef.current;
    if (q) applyQueue(resolveCardOpen(q, cardId));
    setSelectedCardId(cardId);
    // The search the card was opened from, so the reader can ask where it is printed in this card.
    const query = (ctx?.query || "").trim();
    setCardContext(query ? { cardId, query, exact: !!ctx?.exact, loose: !!ctx?.loose } : null);
    if (ctx?.focusMatch) setMatchIntent({ cardId, nonce: nextNonce() });
  }

  const navigateInReader = useStableCallback((cardId: string) => selectCard(cardId));

  const openCard = useStableCallback((cardId: string, ctx?: CardOpenContext) => {
    selectCard(cardId, ctx);
    scrollPositions.current.reader = 0;
    switchTab("reader");
  });

  const startQueue = useStableCallback((queue: TopicQueueState, opts?: { focusMatch?: boolean }) => {
    if (queue.items.length === 0) return;
    const index = Math.min(Math.max(0, queue.index), queue.items.length - 1);
    // The list a queue is built from may be older than the latest progress changes: the mastered counter and the
    // ticks must be right from the first card, also when the same queue is launched again.
    const next: TopicQueueState = {
      ...queue,
      items: withProgressOverrides(queue.items, overridesRef.current),
      index,
      paused: false,
    };
    const cur = queueRef.current;
    const nextSig = queueSignature(next);
    // The queue being started is no longer an earlier one; a different running queue stays resumable.
    let earlier = previousQueuesRef.current.filter((q) => queueSignature(q) !== nextSig);
    if (cur && queueSignature(cur) !== nextSig) {
      const pushed = pushEarlierQueue(earlier, cur);
      earlier = pushed.stack;
      if (pushed.dropped && hasQueueProgress(pushed.dropped)) {
        const d = pushed.dropped;
        setQueueNotice(
          `The earlier queue "${d.title}" (it was at ${d.index + 1}/${d.items.length}) was removed: only the ${EARLIER_QUEUE_MAX} most recent earlier queues are kept.`
        );
      }
    }
    applyPrevious(earlier);
    applyQueue(next);
    const first = next.items[index];
    setSelectedCardId(first.card_id);
    setCardContext(null);
    if (opts?.focusMatch) setMatchIntent({ cardId: first.card_id, nonce: nextNonce() });
    scrollPositions.current.reader = 0;
    switchTab("reader");
  });

  const stepQueue = useStableCallback((delta: 1 | -1) => {
    const next = stepQueueState(queueRef.current, delta);
    if (!next) return;
    applyQueue(next);
    setSelectedCardId(next.items[next.index].card_id);
    setCardContext(null);
  });

  const jumpQueue = useStableCallback((index: number) => {
    const q = queueRef.current;
    if (!q || index < 0 || index >= q.items.length) return;
    const next = { ...q, index, paused: false };
    applyQueue(next);
    setSelectedCardId(next.items[index].card_id);
    setCardContext(null);
  });

  const pauseQueue = useStableCallback(() => {
    const q = queueRef.current;
    if (q && !q.paused) applyQueue({ ...q, paused: true });
  });

  const resumeQueue = useStableCallback(() => {
    const q = queueRef.current;
    if (!q) return;
    const next = { ...q, paused: false };
    applyQueue(next);
    setSelectedCardId(next.items[next.index].card_id);
    setCardContext(null);
    scrollPositions.current.reader = 0;
    switchTab("reader");
  });

  const endQueue = useStableCallback(() => applyQueue(null));

  const resumePreviousQueue = useStableCallback((signature: string) => {
    const stack = previousQueuesRef.current;
    const target = stack.find((q) => queueSignature(q) === signature);
    if (!target) return;
    const cur = queueRef.current;
    // One queue leaves the stack and the running one takes its place, so the limit is never exceeded here.
    const rest = stack.filter((q) => q !== target);
    applyPrevious(cur && queueSignature(cur) !== signature ? pushEarlierQueue(rest, cur).stack : rest);
    const next = { ...target, paused: false };
    applyQueue(next);
    setSelectedCardId(next.items[next.index].card_id);
    setCardContext(null);
  });

  const dismissPreviousQueue = useStableCallback((signature: string) =>
    applyPrevious(previousQueuesRef.current.filter((q) => queueSignature(q) !== signature))
  );

  const dismissQueueNotice = useStableCallback(() => setQueueNotice(""));

  const handleProgress = useStableCallback((cardId: string, flags: ProgressFlags, userChange: boolean) => {
    const differs = (q: TopicQueueState | null) =>
      !!q && q.items.some((it) => it.card_id === cardId && (!!it.mastered !== flags.mastered || !!it.bookmarked !== flags.bookmarked));
    // A change made here always counts. Flags merely seen while loading a card count when they correct what this
    // session holds for that card (a queue item or an earlier override), e.g. after a change on another device.
    if (userChange || cardId in overridesRef.current || differs(queueRef.current) || previousQueuesRef.current.some(differs)) {
      recordOverride(cardId, flags);
    }
    // Patches by id only, on the latest queues: neither a position nor an earlier patch is ever overwritten.
    applyQueue(patchQueueItem(queueRef.current, cardId, flags));
    applyPrevious(previousQueuesRef.current.map((q) => patchQueueItem(q, cardId, flags)));
  });

  // ---- Launchers into other views ----

  const openChapter = useStableCallback((chapterId: string) => {
    pauseQueue();
    setCardContext(null);
    setChapterRequest({ chapterId, nonce: nextNonce() });
    scrollPositions.current.reader = 0;
    switchTab("reader");
  });

  const openExplorer = useStableCallback((query: string, opts?: { exact?: boolean; layer?: ResultLayer; showLoose?: boolean }) => {
    setExplorerLaunch({ query, exact: opts?.exact, layer: opts?.layer, showLoose: opts?.showLoose, nonce: nextNonce() });
    scrollPositions.current.explorer = 0;
    switchTab("explorer");
  });

  const launchFsrs = useStableCallback((params: TopicLaunchParams) => {
    setFsrsLaunch({ params: { ...params }, nonce: nextNonce() });
    scrollPositions.current.fsrs = 0;
    switchTab("fsrs");
  });

  const launchToacs = useStableCallback((params: TopicLaunchParams) => {
    setToacsLaunch({ params: { ...params }, nonce: nextNonce() });
    scrollPositions.current.toacs = 0;
    switchTab("toacs");
  });

  const openFlowchart = useStableCallback((figureId: string) => {
    setAtlasFocus({ figureId, nonce: nextNonce() });
    switchTab("atlas");
  });

  // Launch requests are one-shot: once a view has applied one, a later plain visit does not re-apply it.
  const clearExplorerLaunch = useStableCallback(() => setExplorerLaunch(null));
  const clearFsrsLaunch = useStableCallback(() => setFsrsLaunch(null));
  const clearToacsLaunch = useStableCallback(() => setToacsLaunch(null));
  const closeSearch = useStableCallback(() => setSearchOpen(false));

  const examDays = daysToExam(user.exam_date, user.days_to_exam);

  const navItems = [
    { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
    { id: "explorer", label: "Topic Explorer", icon: Compass },
    { id: "reader", label: "Chapters", icon: BookOpen },
    { id: "correlator", label: "Correlator", icon: GitBranch },
    { id: "toacs", label: "TOACS", icon: Timer },
    { id: "fsrs", label: "FSRS Deck", icon: Layers },
    { id: "notebook", label: "Notebook", icon: StickyNote },
    { id: "atlas", label: "Flow & Atlas", icon: ImageIcon },
    { id: "settings", label: user.role === "admin" ? "Profile & Admin" : "Profile", icon: Settings },
  ];

  const mobileTabs = [
    navItems[0], // Dashboard
    navItems[1], // Topic Explorer
    navItems[2], // Chapters
    navItems[4], // TOACS
    navItems[5], // FSRS
  ];

  const queueResume = topicQueue
    ? {
        title: topicQueue.title,
        position: topicQueue.index + 1,
        total: topicQueue.items.length,
        mastered: queueMasteredCount(topicQueue),
      }
    : null;

  return (
    <div className="min-h-screen overflow-x-clip bg-[var(--bg)] text-[var(--ink)] flex flex-col lg:flex-row">
      {/* Desktop Persistent Sidebar */}
      <aside
        className={`hidden lg:flex lg:flex-col lg:fixed lg:inset-y-0 border-r border-[var(--border)] bg-[var(--surface)] py-4 transition-all duration-200 ${
          collapsed ? "lg:w-16 px-2" : "lg:w-60 px-3"
        }`}
      >
        <div className={`flex items-center pb-4 border-b border-[var(--border)] ${collapsed ? "justify-center flex-col gap-2" : "justify-between gap-2 px-1"}`}>
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="h-9 w-9 rounded-xl bg-[var(--primary)] text-white flex items-center justify-center shrink-0">
              <Stethoscope className="h-5 w-5" />
            </div>
            {!collapsed && (
              <div className="min-w-0">
                <div className="text-sm font-bold truncate">Sutton 8e FCPS</div>
                <div className="text-[11px] text-[var(--ink-muted)] truncate">
                  {examDays !== null ? `${examDays}d to exam` : "Private Study Hub"}
                </div>
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={() => setCollapsed((v) => !v)}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            className="cursor-pointer rounded-lg p-1.5 text-[var(--ink-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)] transition shrink-0"
          >
            {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
          </button>
        </div>

        <button
          type="button"
          onClick={() => setSearchOpen(true)}
          title="Search Sutton (/)"
          className={`cursor-pointer mt-3 flex items-center rounded-xl border border-[var(--border)] bg-[var(--surface-2)] py-2 text-xs text-[var(--ink-muted)] hover:border-[var(--primary)] transition ${
            collapsed ? "justify-center px-2" : "justify-between px-3"
          }`}
        >
          <span className="flex items-center gap-2">
            <Search className="h-3.5 w-3.5 shrink-0" />
            {!collapsed && <span>Search Sutton...</span>}
          </span>
          {!collapsed && (
            <kbd className="font-mono-num text-[10px] px-1 rounded bg-[var(--surface)] border border-[var(--border)]">/</kbd>
          )}
        </button>

        <nav className="mt-4 flex-1 space-y-1" aria-label="Main">
          {navItems.map((it) => {
            const Icon = it.icon;
            const active = tab === it.id;
            return (
              <button
                key={it.id}
                type="button"
                title={it.label}
                aria-current={active ? "page" : undefined}
                onClick={() => switchTab(it.id)}
                className={`cursor-pointer w-full flex items-center rounded-xl py-2 text-xs font-semibold transition ${
                  collapsed ? "justify-center px-2" : "gap-2.5 px-3"
                } ${
                  active
                    ? "bg-[var(--primary-soft)] text-[var(--primary)]"
                    : "text-[var(--ink-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--ink)]"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" />
                {!collapsed && <span>{it.label}</span>}
              </button>
            );
          })}
        </nav>

        <div className="border-t border-[var(--border)] pt-3 space-y-1.5">
          <button
            type="button"
            title={dark ? "Clinical Light" : "PACS Dark"}
            onClick={toggleTheme}
            className={`cursor-pointer w-full flex items-center rounded-xl py-2 text-xs font-semibold text-[var(--ink-muted)] hover:bg-[var(--surface-2)] ${
              collapsed ? "justify-center px-2" : "gap-2.5 px-3"
            }`}
          >
            {dark ? <Sun className="h-4 w-4 shrink-0" /> : <Moon className="h-4 w-4 shrink-0" />}
            {!collapsed && <span>{dark ? "Clinical Light" : "PACS Dark"}</span>}
          </button>
          <button
            type="button"
            title="Sign Out"
            onClick={handleLogout}
            className={`cursor-pointer w-full flex items-center rounded-xl py-2 text-xs font-semibold text-[var(--danger)] hover:bg-[var(--danger-soft)] ${
              collapsed ? "justify-center px-2" : "gap-2.5 px-3"
            }`}
          >
            <LogOut className="h-4 w-4 shrink-0" />
            {!collapsed && <span>Sign Out</span>}
          </button>
        </div>
      </aside>

      {/* Mobile Compact Header */}
      <header className="lg:hidden sticky top-0 z-30 flex items-center justify-between border-b border-[var(--border)] bg-[var(--surface)]/95 backdrop-blur px-3.5 py-2.5">
        <div className="flex items-center gap-2">
          <div className="h-7 w-7 rounded-lg bg-[var(--primary)] text-white flex items-center justify-center">
            <Stethoscope className="h-4 w-4" />
          </div>
          <span className="text-sm font-bold">Sutton 8e</span>
          {examDays !== null && (
            <span className="font-mono-num text-[10px] font-bold rounded-full bg-[var(--primary-soft)] text-[var(--primary)] px-2 py-0.5">
              {examDays}d
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            aria-label="Search Sutton"
            onClick={() => setSearchOpen(true)}
            className="cursor-pointer rounded-lg p-1.5 bg-[var(--surface-2)] text-[var(--ink)]"
          >
            <Search className="h-4 w-4" />
          </button>
          <button
            type="button"
            aria-label="My Notebook"
            onClick={() => switchTab("notebook")}
            className={`cursor-pointer rounded-lg p-1.5 transition ${
              tab === "notebook"
                ? "bg-[var(--primary-soft)] text-[var(--primary)]"
                : "bg-[var(--surface-2)] text-[var(--ink)]"
            }`}
          >
            <StickyNote className="h-4 w-4" />
          </button>
          <button
            type="button"
            aria-label="Toggle dark mode"
            onClick={toggleTheme}
            className="cursor-pointer rounded-lg p-1.5 bg-[var(--surface-2)] text-[var(--ink)]"
          >
            {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
          <button
            type="button"
            aria-label="Profile & Admin"
            onClick={() => switchTab("settings")}
            className="cursor-pointer rounded-lg p-1.5 bg-[var(--surface-2)] text-[var(--ink)]"
          >
            <Settings className="h-4 w-4" />
          </button>
          <button
            type="button"
            aria-label="Sign out"
            onClick={handleLogout}
            className="cursor-pointer rounded-lg p-1.5 text-[var(--danger)]"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </header>

      {/* Main Content Workspace: visited views stay mounted and are hidden while inactive */}
      <main className={`flex-1 min-w-0 transition-all duration-200 ${collapsed ? "lg:pl-16" : "lg:pl-60"}`}>
        <div className="max-w-7xl mx-auto p-3.5 sm:p-6 pb-24 lg:pb-8">
          <Pane show={tab === "dashboard"}>
            {dashboard ? (
              <div className="space-y-3">
                {dashboardError && (
                  <ErrorNotice compact message={`The dashboard figures may be out of date: ${dashboardError}`} onRetry={loadDashboard} />
                )}
                <DashboardView
                  data={dashboard}
                  onOpenCard={openCard}
                  onNavigateTab={switchTab}
                  onStartDueQueue={() => launchFsrs({ cram: false })}
                  queueResume={queueResume}
                  onResumeQueue={resumeQueue}
                />
              </div>
            ) : dashboardError ? (
              <ErrorNotice message={dashboardError} onRetry={loadDashboard} />
            ) : (
              <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-10 text-center text-xs text-[var(--ink-muted)]" role="status">
                Loading dashboard...
              </div>
            )}
          </Pane>
          {visited.explorer && (
            <Pane show={tab === "explorer"}>
              <TopicExplorerView
                active={tab === "explorer"}
                launch={explorerLaunch}
                onLaunchConsumed={clearExplorerLaunch}
                progressOverrides={progressOverrides}
                onOpenCard={openCard}
                onOpenChapter={openChapter}
                onStartQueue={startQueue}
                onLaunchFsrs={launchFsrs}
                onLaunchToacs={launchToacs}
                onOpenFlowchart={openFlowchart}
              />
            </Pane>
          )}
          {visited.reader && (
            <Pane show={tab === "reader"}>
              <ReaderWorkspace
                active={tab === "reader"}
                selectedCardId={selectedCardId}
                onNavigate={navigateInReader}
                dedupDefault={user.dedup_ch91_92}
                topicQueue={topicQueue}
                previousQueues={previousQueues}
                queueNotice={queueNotice}
                onDismissQueueNotice={dismissQueueNotice}
                cardContext={cardContext}
                matchIntent={matchIntent}
                chapterRequest={chapterRequest}
                onQueueStep={stepQueue}
                onQueueJump={jumpQueue}
                onQueuePause={pauseQueue}
                onQueueResume={resumeQueue}
                onQueueEnd={endQueue}
                onResumePreviousQueue={resumePreviousQueue}
                onDismissPreviousQueue={dismissPreviousQueue}
                onProgress={handleProgress}
              />
            </Pane>
          )}
          {visited.correlator && (
            <Pane show={tab === "correlator"}>
              <CorrelatorView progressOverrides={progressOverrides} onOpenCard={openCard} onStartQueue={startQueue} />
            </Pane>
          )}
          {visited.toacs && (
            <Pane show={tab === "toacs"}>
              <ToacsView active={tab === "toacs"} onOpenInReader={openCard} launch={toacsLaunch} onLaunchConsumed={clearToacsLaunch} />
            </Pane>
          )}
          {visited.fsrs && (
            <Pane show={tab === "fsrs"}>
              <FsrsView active={tab === "fsrs"} onOpenCard={openCard} launch={fsrsLaunch} onLaunchConsumed={clearFsrsLaunch} />
            </Pane>
          )}
          {visited.notebook && (
            <Pane show={tab === "notebook"}>
              <NotebookView active={tab === "notebook"} onOpenCard={openCard} />
            </Pane>
          )}
          {visited.atlas && (
            <Pane show={tab === "atlas"}>
              <AtlasView active={tab === "atlas"} focus={atlasFocus} onOpenCard={openCard} />
            </Pane>
          )}
          {visited.settings && (
            <Pane show={tab === "settings"}>
              <AdminAndProfileView active={tab === "settings"} user={user} onUserUpdated={onUserChange} />
            </Pane>
          )}
        </div>
      </main>

      {/* Mobile Fixed 5-Tab Bottom Bar */}
      <nav className="lg:hidden fixed bottom-0 inset-x-0 z-30 border-t border-[var(--border)] bg-[var(--surface)]/95 backdrop-blur grid grid-cols-5" aria-label="Main">
        {mobileTabs.map((it) => {
          const Icon = it.icon;
          const active = tab === it.id;
          return (
            <button
              key={it.id}
              type="button"
              aria-current={active ? "page" : undefined}
              onClick={() => switchTab(it.id)}
              className={`cursor-pointer flex flex-col items-center justify-center py-2 text-[10px] font-semibold ${
                active ? "text-[var(--primary)]" : "text-[var(--ink-muted)]"
              }`}
            >
              <Icon className="h-4 w-4 mb-0.5" />
              <span>{it.label.split(" ")[0]}</span>
            </button>
          );
        })}
      </nav>

      <CommandSearchModal
        open={searchOpen}
        onClose={closeSearch}
        onSelectCard={openCard}
        onOpenFlowchart={openFlowchart}
        onOpenExplorer={openExplorer}
        onStartQueue={startQueue}
      />
    </div>
  );
}
