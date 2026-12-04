"use client";

import React from "react";
import {
  ArrowRight,
  BookOpen,
  CalendarClock,
  CheckCircle2,
  Compass,
  GitBranch,
  Image as ImageIcon,
  Layers,
  ListOrdered,
  Play,
  Stethoscope,
  Timer,
} from "lucide-react";
import { daysToExam } from "@/lib/format";
import type { UserProfile } from "@/lib/types";

export interface DashboardData {
  user: UserProfile;
  kb: {
    total_chapters: number;
    total_cards: number;
    tier1_cards: number;
    total_figures: number;
    total_tables: number;
    total_flowcharts: number;
    total_flashcards: number;
    cross_volume_entities: number;
  };
  tier_breakdown: { tier: number; card_count: number }[];
  last_card: { card_id: string; chapter_id: string; topic_title: string; tier: number } | null;
  user_progress: {
    mastered_count: number;
    bookmarked_count: number;
    viewed_count: number;
    fsrs_due_count: number;
    /** Flashcards not studied yet and not hidden: what the queue serves after the due ones. */
    fsrs_new_count?: number;
    reviewed_today: number;
    toacs_recent: { card_id: string; grade: string; elapsed_sec: number; created_at: string }[];
  };
}

export interface DashboardQueueResume {
  title: string;
  position: number;
  total: number;
  mastered: number;
}

export function DashboardView({
  data,
  onOpenCard,
  onNavigateTab,
  onStartDueQueue,
  queueResume = null,
  onResumeQueue,
}: {
  data: DashboardData;
  onOpenCard: (cardId: string) => void;
  onNavigateTab: (tab: string) => void;
  /** Opens the plain due queue, clearing any topic/cram scope left in the FSRS view. */
  onStartDueQueue: () => void;
  /** A topic queue kept from earlier (also across a page reload). */
  queueResume?: DashboardQueueResume | null;
  onResumeQueue?: () => void;
}) {
  const { user, kb, user_progress } = data;
  const examDays = daysToExam(user.exam_date, user.days_to_exam);
  const pct = kb.total_cards > 0 ? Math.round((user_progress.mastered_count / kb.total_cards) * 100) : 0;

  return (
    <div className="space-y-6 pb-8">
      {/* Top Hero Card */}
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 sm:p-6 shadow-sm">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <div className="inline-flex items-center gap-1.5 rounded-full bg-[var(--primary-soft)] px-2.5 py-1 text-xs font-semibold text-[var(--primary)]">
              <Stethoscope className="h-3.5 w-3.5" />
              <span>{user.exam_profile}</span>
            </div>
            <h1 className="text-xl sm:text-2xl font-bold tracking-tight mt-2">
              Welcome back, {user.full_name}
            </h1>
            <p className="text-xs sm:text-sm text-[var(--ink-muted)] mt-1">
              Sutton 8th Edition · Strict 1-Screen Study Deck · Gate-1 & Cross-Family Verified
            </p>
          </div>

          <div className="flex flex-wrap gap-2.5">
            {queueResume && onResumeQueue && (
              <button
                type="button"
                onClick={onResumeQueue}
                className="cursor-pointer inline-flex items-center gap-2 rounded-xl border border-[var(--primary)]/40 bg-[var(--primary-soft)] hover:border-[var(--primary)] px-4 py-2.5 text-xs font-semibold text-[var(--primary)] transition"
              >
                <ListOrdered className="h-3.5 w-3.5 shrink-0" />
                <span>
                  Return to queue: {queueResume.title} ({queueResume.position}/{queueResume.total} · {queueResume.mastered} mastered)
                </span>
              </button>
            )}
            {data.last_card && (
              <button
                type="button"
                onClick={() => onOpenCard(data.last_card!.card_id)}
                className="cursor-pointer inline-flex items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-4 py-2.5 text-xs font-semibold transition"
              >
                <Play className="h-3.5 w-3.5 text-[var(--primary)]" />
                <span>Resume: {data.last_card.topic_title}</span>
              </button>
            )}
            <button
              type="button"
              onClick={onStartDueQueue}
              className="cursor-pointer inline-flex items-center gap-2 rounded-xl bg-[var(--primary)] px-4 py-2.5 text-xs font-semibold text-white hover:opacity-95 transition"
            >
              <span>
                Start FSRS Queue ({user_progress.fsrs_due_count} due
                {typeof user_progress.fsrs_new_count === "number" ? ` · ${user_progress.fsrs_new_count} new` : ""})
              </span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* KPI Metrics Grid */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
          <div className="flex items-center justify-between text-xs text-[var(--ink-muted)]">
            <span>Exam Countdown</span>
            <CalendarClock className="h-4 w-4 text-[var(--primary)]" />
          </div>
          <div className="font-mono-num text-2xl font-bold mt-2">
            {examDays !== null ? `${examDays}d` : "Not set"}
          </div>
          <button
            type="button"
            onClick={() => onNavigateTab("settings")}
            className="cursor-pointer text-[11px] font-semibold text-[var(--primary)] hover:underline mt-1"
          >
            {user.exam_date ? `Target: ${user.exam_date}` : "Set FCPS exam date"}
          </button>
        </div>

        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
          <div className="flex items-center justify-between text-xs text-[var(--ink-muted)]">
            <span>Cards Mastered</span>
            <CheckCircle2 className="h-4 w-4 text-[var(--accent)]" />
          </div>
          <div className="font-mono-num text-2xl font-bold mt-2">
            {user_progress.mastered_count} / {kb.total_cards}
          </div>
          <div className="text-[11px] text-[var(--ink-muted)] mt-1">{pct}% of active deck</div>
        </div>

        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
          <div className="flex items-center justify-between text-xs text-[var(--ink-muted)]">
            <span>Daily Recall Target</span>
            <Layers className="h-4 w-4 text-[var(--amber)]" />
          </div>
          <div className="font-mono-num text-2xl font-bold mt-2">
            {user_progress.reviewed_today} / {user.daily_goal}
          </div>
          <div className="text-[11px] text-[var(--ink-muted)] mt-1">{kb.total_flashcards} flashcards indexed</div>
        </div>

        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
          <div className="flex items-center justify-between text-xs text-[var(--ink-muted)]">
            <span>Cross-Volume Links</span>
            <GitBranch className="h-4 w-4 text-[var(--primary)]" />
          </div>
          <div className="font-mono-num text-2xl font-bold mt-2">{kb.cross_volume_entities}</div>
          <div className="text-[11px] text-[var(--ink-muted)] mt-1">
            {kb.total_figures} figures · {kb.total_tables} tables
          </div>
        </div>
      </div>

      {/* Quick Mode Launchers */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-4">
        <button
          type="button"
          onClick={() => onNavigateTab("explorer")}
          className="cursor-pointer rounded-2xl border border-[var(--primary)]/35 bg-[var(--primary-soft)]/50 hover:border-[var(--primary)] p-5 text-left transition"
        >
          <Compass className="h-5 w-5 text-[var(--primary)] mb-2.5" />
          <div className="text-sm font-bold">Topic Explorer &amp; Sets</div>
          <p className="text-xs text-[var(--ink-muted)] mt-1">
            Full cross-volume alias search across cards, raw prose, tables &amp; figures with one-click Study Queues.
          </p>
        </button>

        <button
          type="button"
          onClick={() => onNavigateTab("reader")}
          className="cursor-pointer rounded-2xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] p-5 text-left transition"
        >
          <BookOpen className="h-5 w-5 text-[var(--primary)] mb-2.5" />
          <div className="text-sm font-bold">Chapter Reader</div>
          <p className="text-xs text-[var(--ink-muted)] mt-1">
            Tier-ordered Strict 1-Screen cards, verbatim tables, and instant [Source] EPUB verification across {kb.total_chapters} chapters.
          </p>
        </button>

        <button
          type="button"
          onClick={() => onNavigateTab("toacs")}
          className="cursor-pointer rounded-2xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] p-5 text-left transition"
        >
          <Timer className="h-5 w-5 text-[var(--amber)] mb-2.5" />
          <div className="text-sm font-bold">Blind TOACS Viva Spotter</div>
          <p className="text-xs text-[var(--ink-muted)] mt-1">
            Timed 3-min or 5-min blinded figure cases with full diagnosis withheld until self-graded reveal.
          </p>
        </button>

        <button
          type="button"
          onClick={() => onNavigateTab("correlator")}
          className="cursor-pointer rounded-2xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] p-5 text-left transition"
        >
          <GitBranch className="h-5 w-5 text-[var(--accent)] mb-2.5" />
          <div className="text-sm font-bold">Vol 1 ↔ Vol 2 Correlator</div>
          <p className="text-xs text-[var(--ink-muted)] mt-1">
            Track shared diseases, radiologic signs, and staging lexicons across systems plus Ch 91–92 emergency deduplication.
          </p>
        </button>

        <button
          type="button"
          onClick={() => onNavigateTab("atlas")}
          className="cursor-pointer rounded-2xl border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--primary)] p-5 text-left transition"
        >
          <ImageIcon className="h-5 w-5 text-[var(--primary)] mb-2.5" />
          <div className="text-sm font-bold">Flowcharts & Figures Atlas</div>
          <p className="text-xs text-[var(--ink-muted)] mt-1">
            Browse all {kb.total_flowcharts} verified decision-tree flowcharts and {kb.total_figures} Sutton diagnostic figures.
          </p>
        </button>
      </div>
    </div>
  );
}
