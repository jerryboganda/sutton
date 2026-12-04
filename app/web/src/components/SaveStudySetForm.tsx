"use client";

import React, { useEffect, useId, useRef, useState } from "react";
import { errorMessage } from "@/lib/api";
import { STUDY_SET_NAME_MAX } from "@/lib/format";
import { listStudySets, saveStudySet } from "@/lib/studySets";
import type { StudySetSummary } from "@/lib/types";
import { ErrorNotice } from "./ErrorNotice";

export interface SaveVariant {
  key: string;
  label: string;
  getItemIds: () => Promise<string[]>;
}

export interface SaveOutcome {
  name: string;
  /** Ids sent to the server. */
  requested: number;
  /** Items in the set after the save. */
  itemCount: number;
  /** Ids the server skipped because they do not exist. */
  skipped: number;
  mode: "created" | "merged" | "replaced";
}

/**
 * Name + save for a study set. Saving under an existing name never overwrites silently:
 * the user chooses Merge (default, keeps existing items), Replace, or Rename.
 */
export function SaveStudySetForm({
  defaultName,
  query,
  variants,
  onSaved,
  onCancel,
}: {
  defaultName: string;
  /** Stored with the set so a later queue can highlight the same search terms. */
  query: string;
  variants: SaveVariant[];
  onSaved: (outcome: SaveOutcome) => void;
  onCancel?: () => void;
}) {
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const touched = useRef(false);
  const [name, setName] = useState(defaultName);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState<{ variant: SaveVariant; existing: StudySetSummary } | null>(null);

  // Follow the suggested name (it reflects the active filters) until the user types their own.
  useEffect(() => {
    if (!touched.current) setName(defaultName);
  }, [defaultName]);

  async function submit(variant: SaveVariant, decision?: "merge" | "replace") {
    const clean = name.trim();
    if (!clean || busy) return;
    setBusy(true);
    setError("");
    try {
      if (!decision) {
        const existing = (await listStudySets()).find((s) => s.name === clean);
        if (existing) {
          setConflict({ variant, existing });
          return;
        }
      }
      const ids = await variant.getItemIds();
      if (ids.length === 0) throw new Error("There are no items to save for this selection.");
      const result = await saveStudySet({ name: clean, query, itemIds: ids, replace: decision === "replace" });
      setConflict(null);
      onSaved({
        name: clean,
        requested: ids.length,
        itemCount: result.itemCount,
        skipped: result.skippedIds.length,
        mode: decision === "replace" ? "replaced" : decision === "merge" ? "merged" : "created",
      });
    } catch (err) {
      setError(errorMessage(err, "Could not save the study set."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (variants[0]) void submit(variants[0]);
      }}
      className="rounded-xl border border-[var(--primary)]/30 bg-[var(--primary-soft)] p-3 text-xs space-y-2.5"
    >
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={inputId} className="sr-only">
          Study set name
        </label>
        <input
          id={inputId}
          ref={inputRef}
          value={name}
          maxLength={STUDY_SET_NAME_MAX}
          onChange={(e) => {
            touched.current = true;
            setName(e.target.value);
            setConflict(null);
            setError("");
          }}
          placeholder="Study set name (e.g. HRCT Complete)..."
          className="flex-1 min-w-[160px] rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 outline-none focus:ring-2 focus:ring-[var(--primary)]"
        />
        {variants.map((v, i) =>
          i === 0 ? (
            <button
              key={v.key}
              type="submit"
              disabled={busy || !name.trim() || !!conflict}
              className="cursor-pointer rounded-lg bg-[var(--primary)] px-3 py-1.5 font-semibold text-white disabled:opacity-50"
            >
              {busy && !conflict ? "Saving..." : v.label}
            </button>
          ) : (
            <button
              key={v.key}
              type="button"
              disabled={busy || !name.trim() || !!conflict}
              onClick={() => void submit(v)}
              className="cursor-pointer rounded-lg border border-[var(--primary)] bg-[var(--surface)] px-3 py-1.5 font-semibold text-[var(--primary)] disabled:opacity-50"
            >
              {v.label}
            </button>
          )
        )}
        {onCancel && (
          <button
            type="button"
            onClick={onCancel}
            className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 font-semibold text-[var(--ink-muted)]"
          >
            Cancel
          </button>
        )}
      </div>

      {conflict && (
        <div
          role="group"
          aria-label="A study set with this name already exists"
          className="rounded-lg border border-amber-500/40 bg-[var(--surface)] p-2.5 space-y-2"
        >
          <p role="alert" className="font-semibold text-[var(--ink)]">
            &ldquo;{conflict.existing.name}&rdquo; already exists with {conflict.existing.item_count} items. Nothing has been
            changed yet.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              autoFocus
              disabled={busy}
              onClick={() => void submit(conflict.variant, "merge")}
              className="cursor-pointer rounded-lg bg-[var(--primary)] px-3 py-1.5 font-semibold text-white disabled:opacity-50"
            >
              {busy ? "Saving..." : "Merge (keep existing items, add new)"}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void submit(conflict.variant, "replace")}
              className="cursor-pointer rounded-lg border border-red-500/40 bg-[var(--danger-soft)] px-3 py-1.5 font-semibold text-[var(--danger)] disabled:opacity-50"
            >
              Replace its {conflict.existing.item_count} items
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setConflict(null);
                inputRef.current?.focus();
                inputRef.current?.select();
              }}
              className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 font-semibold disabled:opacity-50"
            >
              Rename
            </button>
          </div>
        </div>
      )}

      {error && <ErrorNotice compact message={error} />}
    </form>
  );
}
