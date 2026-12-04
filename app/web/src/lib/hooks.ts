import { useCallback, useEffect, useRef, type RefObject } from "react";
import { FOCUSABLE_SELECTOR, tabWrapTarget } from "./focus";

/** A ref that always holds the latest value, for async continuations and long-lived listeners. */
export function useLatestRef<T>(value: T) {
  const ref = useRef(value);
  ref.current = value;
  return ref;
}

/** A function with a stable identity that always calls the latest implementation (keeps memoized views from re-rendering). */
export function useStableCallback<A extends unknown[], R>(fn: (...args: A) => R): (...args: A) => R {
  const ref = useRef(fn);
  ref.current = fn;
  return useCallback((...args: A) => ref.current(...args), []);
}

/** True when the event target is a field the user types into, so single-key shortcuts must not fire. */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement ||
    target.isContentEditable
  );
}

function visibleDialogs(): HTMLElement[] {
  if (typeof document === "undefined") return [];
  const all = Array.from(document.querySelectorAll<HTMLElement>('[role="dialog"][aria-modal="true"]'));
  // Dialogs inside a hidden (kept-mounted) view have no layout boxes and must not count.
  return all.filter((el) => el.getClientRects().length > 0);
}

/** Number of modal overlays (drawers, lightboxes, the search modal) currently on screen. */
export function visibleDialogCount(): number {
  return visibleDialogs().length;
}

/** True when `el` is the last visible modal dialog in the document, i.e. nothing is stacked above it. */
export function isTopmostDialog(el: HTMLElement | null): boolean {
  if (!el) return false;
  const dialogs = visibleDialogs();
  return dialogs.length > 0 && dialogs[dialogs.length - 1] === el;
}

export function hasModifierKey(e: KeyboardEvent): boolean {
  return e.ctrlKey || e.metaKey || e.altKey;
}

function focusableIn(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter((el) => el.getClientRects().length > 0);
}

/**
 * Keyboard focus for a modal dialog (drawer, lightbox, search modal), shared by all of them:
 * focus moves into the dialog when it opens, Tab and Shift+Tab stay inside it while it is the topmost dialog,
 * Escape closes it (also from a text field), and focus returns to the control that opened it.
 * The dialog element needs tabIndex={-1} so it can take focus when it has no control of its own.
 */
export function useDialogFocus(
  dialogRef: RefObject<HTMLElement | null>,
  open: boolean,
  options: { onEscape?: () => void; initialFocus?: RefObject<HTMLElement | null> } = {}
): void {
  const optionsRef = useLatestRef(options);

  useEffect(() => {
    if (!open) return;
    const dialog = dialogRef.current;
    if (!dialog) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (!dialog.contains(document.activeElement)) {
      const target = optionsRef.current.initialFocus?.current || dialog;
      target.focus({ preventScroll: true });
    }

    function onKey(e: KeyboardEvent) {
      const root = dialogRef.current;
      // Only the dialog on top reacts: one Escape closes one layer, and a dialog in a hidden view does nothing.
      if (!root || !isTopmostDialog(root)) return;
      if (e.key === "Escape") {
        const close = optionsRef.current.onEscape;
        if (!close || e.defaultPrevented || e.isComposing) return;
        e.preventDefault();
        close();
        return;
      }
      if (e.key !== "Tab" || hasModifierKey(e)) return;
      const controls = focusableIn(root);
      const current = document.activeElement instanceof HTMLElement ? controls.indexOf(document.activeElement) : -1;
      const target = tabWrapTarget(controls.length, current, e.shiftKey);
      if (target === null) return;
      e.preventDefault();
      (target < 0 ? root : controls[target]).focus();
    }

    // Capture phase: the dialog decides before any handler of the page underneath sees the key.
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      const now = document.activeElement;
      const focusLost = !now || now === document.body || dialog.contains(now);
      if (focusLost && opener && opener.isConnected && opener.getClientRects().length > 0) opener.focus({ preventScroll: true });
    };
  }, [open]);
}
