/* A button's words that change in place: the button keeps the width of the
 * longest of them, so nothing beside it moves. */
export function StableLabel({ children, widest }: { children: string; widest: string }) {
  return (
    <span className="inline-grid">
      <span className="[grid-area:1/1]">{children}</span>
      <span aria-hidden className="invisible [grid-area:1/1]">{widest}</span>
    </span>
  );
}
