/** Pure helpers for keeping keyboard focus inside a modal dialog (no imports, so they can be tested with node). */

export const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Where Tab (or Shift+Tab) lands in a dialog with `count` focusable controls while focus is on control `index`
 * (-1 = outside the dialog or on the dialog itself).
 * Returns the index to focus, -1 for the dialog itself when it has no control, or null to let the browser move on.
 */
export function tabWrapTarget(count: number, index: number, shift: boolean): number | null {
  if (count <= 0) return -1;
  if (index < 0) return shift ? count - 1 : 0;
  if (shift) return index === 0 ? count - 1 : null;
  return index === count - 1 ? 0 : null;
}
