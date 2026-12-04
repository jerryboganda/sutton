"use client";

import React, { useRef } from "react";
import { X } from "lucide-react";
import { useDialogFocus } from "@/lib/hooks";

/**
 * Full-size view of one image (a figure, or an image inside a table cell). Rendered only while it is open.
 * Focus starts on the close button, Tab stays inside, Escape or a click on the backdrop closes it, and focus
 * returns to the thumbnail that opened it.
 */
export function ImageLightbox({
  label,
  caption,
  mediaRel,
  alt,
  onClose,
}: {
  label: string;
  caption: string;
  mediaRel: string;
  /** Defaults to the caption. */
  alt?: string;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  useDialogFocus(dialogRef, true, { onEscape: onClose, initialFocus: closeRef });

  return (
    <div
      ref={dialogRef}
      tabIndex={-1}
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/85 p-4 outline-none"
      role="dialog"
      aria-modal="true"
      aria-label={`Image: ${label}`}
      onClick={onClose}
    >
      <div className="max-w-4xl w-full rounded-2xl border border-slate-700 bg-slate-950 p-4 space-y-3" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between gap-2 text-slate-200">
          <span className="text-sm font-bold break-words min-w-0">{label}</span>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Close image"
            title="Close [Esc]"
            className="cursor-pointer rounded-lg p-1 hover:text-white shrink-0"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
        <img src={`/media/${mediaRel}`} alt={alt || caption} className="w-full max-h-[75vh] object-contain mx-auto rounded-lg" />
        {caption && <p className="text-xs text-slate-300 leading-relaxed">{caption}</p>}
      </div>
    </div>
  );
}
