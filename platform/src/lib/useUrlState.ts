import { useCallback } from "react";
import { useSearchParams } from "react-router-dom";

/** A view choice kept in the address, so a reload or a shared link comes back to it. An unknown value reads as
 * the fallback, and the fallback itself is left out of the address. Other parameters (the tab) are kept, and the
 * history entry is replaced: choosing a view isn't a step Back undoes. */
export function useUrlState<T extends string>(key: string, fallback: T, allowed?: readonly T[]): [T, (next: T) => void] {
  const [params, setParams] = useSearchParams();
  const raw = params.get(key);
  const value = raw !== null && raw !== "" && (!allowed || (allowed as readonly string[]).includes(raw)) ? (raw as T) : fallback;
  const set = useCallback(
    (next: T) =>
      setParams(
        (prev) => {
          const updated = new URLSearchParams(prev);
          if (next === fallback) updated.delete(key);
          else updated.set(key, next);
          return updated;
        },
        { replace: true },
      ),
    [key, fallback, setParams],
  );
  return [value, set];
}
