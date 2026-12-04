"use client";

import React from "react";
import { CheckCircle2 } from "lucide-react";

/** Marks an item that is verbatim source text, or whose match lies in its verbatim source. */
export const VERBATIM_BADGE = "rounded border border-cyan-500/35 bg-cyan-500/10 text-cyan-700 dark:text-cyan-300 px-1.5 py-0.5 text-[10px] font-bold";

export function MasteredTick() {
  return (
    <span className="shrink-0" title="Mastered">
      <CheckCircle2 className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
      <span className="sr-only">Mastered</span>
    </span>
  );
}
