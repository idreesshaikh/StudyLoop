/** Smallest and largest finite value, or null when there is none. Loops
 * instead of spreading into Math.min: a study can hold more values than a
 * function call can take arguments. */
export function extent(values: Iterable<number>): [number, number] | null {
  let low = Infinity;
  let high = -Infinity;
  for (const value of values) {
    if (!Number.isFinite(value)) continue;
    if (value < low) low = value;
    if (value > high) high = value;
  }
  return low <= high ? [low, high] : null;
}
