"use client";

import React, { useId } from "react";
import { ChevronDown, ChevronUp, FileText } from "lucide-react";
import { tierBadgeClass } from "@/lib/api";
import type { LooseGroups } from "@/lib/format";
import { isSourceOnlyMatch } from "@/lib/queue";
import type { LooseMatch, ProgressFlags } from "@/lib/types";
import { ErrorNotice } from "../../ErrorNotice";
import { MasteredTick, VERBATIM_BADGE } from "./badges";

function LooseGroup({
  title,
  note,
  showKind = false,
  rows,
  total,
  progressOverrides,
  onOpen,
}: {
  title: string;
  /** One line under the heading saying what kind of mention this is. */
  note?: string;
  /** Print each row's own closeness value (for kinds this version does not know). */
  showKind?: boolean;
  rows: LooseMatch[];
  total: number;
  progressOverrides: Record<string, ProgressFlags>;
  onOpen: (match: LooseMatch) => void;
}) {
  const labelId = useId();
  // A kind without any mention is not listed at all.
  if (rows.length === 0 && total === 0) return null;
  if (rows.length === 0) {
    // Counted by the server but not listed: said here, never shown as an empty or complete group.
    return (
      <div className="space-y-1">
        <div className="text-[11px] font-bold text-[var(--ink-muted)] uppercase">
          {title} (showing 0 of {total})
        </div>
        {note && <p className="text-[11px] text-[var(--ink-muted)]">{note}</p>}
        <p className="text-[11px] text-[var(--ink-muted)]">Not listed by the server.</p>
      </div>
    );
  }
  return (
    <div className="space-y-2">
      <div>
        <div id={labelId} className="text-[11px] font-bold text-[var(--ink-muted)] uppercase">
          {title} ({rows.length < total ? `showing ${rows.length} of ${total}` : total})
        </div>
        {note && <p className="text-[11px] text-[var(--ink-muted)] mt-0.5">{note}</p>}
      </div>
      <ul aria-labelledby={labelId} className="space-y-2">
        {rows.map((lm, i) => (
          <li key={`${lm.card_id}-${i}`}>
            <button
              type="button"
              onClick={() => onOpen(lm)}
              className="cursor-pointer w-full text-left rounded-xl border border-[var(--border)] bg-[var(--surface-2)] hover:border-[var(--primary)] px-3 py-2 text-xs"
            >
              <span className="flex flex-wrap items-center justify-between gap-2">
                <span className="flex flex-wrap items-center gap-2 min-w-0">
                  <span className="font-semibold text-[var(--ink)] break-words min-w-0">{lm.topic_title}</span>
                  {(progressOverrides[lm.card_id]?.mastered ?? !!lm.mastered) && <MasteredTick />}
                  {lm.is_raw_fallback && <span className={VERBATIM_BADGE}>Verbatim Source</span>}
                  {isSourceOnlyMatch(lm) && <span className={VERBATIM_BADGE}>Matched in Verbatim Source</span>}
                </span>
                <span className="flex flex-wrap items-center gap-1.5 shrink-0">
                  <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded border ${tierBadgeClass(lm.tier)}`}>T{lm.tier}</span>
                  <span className="font-mono-num text-[11px] font-semibold text-[var(--primary)]">
                    Vol {lm.volume} · {lm.chapter_id}
                  </span>
                </span>
              </span>
              <span className="block text-[11px] text-[var(--ink-muted)] mt-0.5">
                {lm.chapter_title}
                {showKind ? ` · kind: ${lm.closeness || "not given"}` : ""}
              </span>
              {/* Shown in full: the matched words can sit far apart, and they are the reason the row is listed. */}
              {lm.snippet_text && <span className="block text-xs text-[var(--ink-muted)] mt-1.5 break-words">{lm.snippet_text}</span>}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * Study items that are not hits but must not vanish: they contain the words of a multi-word search term without the
 * term itself, or only an acronym of it used in another sense. They are listed in full, yet stay outside the queue,
 * cram, TOACS and dossier.
 */
export function LooseMatchesPanel({
  open,
  onToggle,
  toggleRef,
  groups,
  progressOverrides,
  onOpen,
}: {
  open: boolean;
  onToggle: () => void;
  toggleRef?: React.Ref<HTMLButtonElement>;
  groups: LooseGroups<LooseMatch>;
  progressOverrides: Record<string, ProgressFlags>;
  onOpen: (match: LooseMatch) => void;
}) {
  const regionId = useId();
  const listed = groups.nearby.length + groups.apart.length + groups.otherSense.length + groups.other.length;
  return (
    <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-3">
      <button
        ref={toggleRef}
        type="button"
        aria-expanded={open}
        aria-controls={open ? regionId : undefined}
        onClick={onToggle}
        className="cursor-pointer w-full flex items-center justify-between gap-2 text-left"
      >
        <span className="block min-w-0">
          <span className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)] flex flex-wrap items-center gap-1.5">
            <FileText className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            Looser mentions ({groups.unlisted > 0 ? `showing ${listed} of ${groups.total}` : groups.total})
          </span>
          <span className="block text-[11px] text-[var(--ink-muted)] mt-0.5">
            {groups.otherSenseTotal > 0
              ? "These sections contain the words of your search, or only an acronym of it, but not the term itself, so they are usually about something else."
              : "These sections contain the words of your search, but not as the term itself, so they are usually about something else."}{" "}
            They are not part of your queue, cram, TOACS or dossier.
          </span>
        </span>
        {open ? <ChevronUp className="h-4 w-4 shrink-0" aria-hidden="true" /> : <ChevronDown className="h-4 w-4 shrink-0" aria-hidden="true" />}
      </button>

      {open && (
        <div id={regionId} className="space-y-4 pt-2 border-t border-[var(--border)]">
          {groups.unlisted > 0 && (
            <ErrorNotice
              compact
              message={`The server counted ${groups.total} looser mentions but listed ${listed}: ${groups.unlisted} are not shown here.`}
            />
          )}
          <LooseGroup
            title="Words close together"
            rows={groups.nearby}
            total={groups.nearbyTotal}
            progressOverrides={progressOverrides}
            onOpen={onOpen}
          />
          <LooseGroup title="Words apart" rows={groups.apart} total={groups.apartTotal} progressOverrides={progressOverrides} onOpen={onOpen} />
          <LooseGroup
            title="Acronym only, in a chapter that uses it for something else"
            note="These sections print only an acronym of your search, in a chapter that defines that acronym as something else and never spells your search term out. They are probably another meaning."
            rows={groups.otherSense}
            total={groups.otherSenseTotal}
            progressOverrides={progressOverrides}
            onOpen={onOpen}
          />
          {/* A kind of looser mention added on the server after this version: listed as sent, never dropped. */}
          {groups.otherTotal > 0 && (
            <LooseGroup
              title="Other looser mentions"
              note="The server marked these with a kind this version of the app does not know. They are listed so that nothing is dropped."
              showKind
              rows={groups.other}
              total={groups.otherTotal}
              progressOverrides={progressOverrides}
              onOpen={onOpen}
            />
          )}
        </div>
      )}
    </div>
  );
}
