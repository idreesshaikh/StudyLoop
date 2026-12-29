/* StudyLoop's mark: an open loop with one point running on it. The study
 * framework's tools share its line style and its rule of one accent per mark
 * (brand/README.md); here the line takes the ink token and the point the
 * accent, so the mark follows light and dark mode. Geometry matches
 * brand/studyloop-glyph.svg and public/favicon.svg. */

export function StudyLoopMark({
  size = 32,
  className,
}: {
  size?: number;
  className?: string;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      aria-hidden
      className={className}
    >
      <path
        d="M23.61 13.53A8 8 0 1 1 18.47 8.39"
        fill="none"
        stroke="var(--ink)"
        strokeWidth="2.25"
        strokeLinecap="round"
      />
      <circle cx="21.66" cy="10.34" r="2.6" fill="var(--accent)" />
    </svg>
  );
}
