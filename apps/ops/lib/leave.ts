/** Leaves with a full page load, so nothing an operator saw stays in memory. */
export function leaveTo(path: string): void {
  window.location.replace(path);
}
