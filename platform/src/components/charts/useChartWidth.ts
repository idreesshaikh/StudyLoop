import { useLayoutEffect, useState } from "react";

/* The width a chart actually has, so it draws one unit per CSS pixel: text
 * keeps its size on a phone and at 400% zoom, and only the number of ticks
 * changes. */
export function useChartWidth<T extends HTMLElement>(fallback = 640) {
  // A callback ref, so a chart that appears later (Table back to Chart) is
  // measured too.
  const [element, setElement] = useState<T | null>(null);
  const [width, setWidth] = useState(fallback);
  useLayoutEffect(() => {
    if (!element) return;
    const measure = () => {
      const next = Math.floor(element.clientWidth);
      if (next > 0) setWidth((prior) => (prior === next ? prior : next));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);
  return { ref: setElement, width };
}

/** Below this width a chart puts labels above their row and uses fewer ticks. */
export const NARROW_CHART = 480;
