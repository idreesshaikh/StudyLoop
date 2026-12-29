import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { ApiError } from "./http.ts";

interface AsyncState<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  /** The server says there is no such thing, so trying again won't help. */
  missing: boolean;
  reload: () => void;
  setData: Dispatch<SetStateAction<T | null>>;
  /** When the data on screen last arrived (ISO), so a failed refresh can say how old it is. */
  updatedAt: string | null;
}

/* Run an async loader, tracking loading/error and exposing a reload. Keeps
 * the pages free of repeated try/catch/useEffect boilerplate. */
export function useAsync<T>(load: () => Promise<T>, deps: unknown[]): AsyncState<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [failure, setFailure] = useState<Error | null>(null);
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);
  const generation = useRef(0);

  // `deps` is the caller's declared dependency list for `load`.
  const run = useCallback(load, deps);

  const reload = useCallback(() => {
    const request = ++generation.current;
    setLoading(true);
    setFailure(null);
    run()
      .then((d) => {
        if (request !== generation.current) return;
        setData(d);
        setUpdatedAt(new Date().toISOString());
      })
      .catch((e: Error) => request === generation.current && setFailure(e))
      .finally(() => request === generation.current && setLoading(false));
    return () => {
      generation.current++;
    };
  }, [run]);

  useEffect(reload, [reload]);

  return {
    data, loading, error: failure && failure.message, missing: failure instanceof ApiError && failure.status === 404, reload, setData, updatedAt,
  };
}
