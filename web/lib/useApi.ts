"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export interface ApiState<T> {
  data: T | undefined;
  error: unknown;
  loading: boolean;
  /** Re-run the fetcher (e.g. after a mutation). */
  reload: () => void;
}

/**
 * Minimal data-fetching hook: runs `fetcher` on mount and whenever `deps`
 * change, optionally polling every `pollMs`. Stale responses (from an older
 * deps value) are ignored so fast toggling can't show the wrong data.
 *
 * Deliberately tiny instead of pulling in SWR/React Query - this app only
 * needs "fetch, show, refresh".
 */
export function useApi<T>(fetcher: () => Promise<T>, deps: unknown[], pollMs?: number): ApiState<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<unknown>();
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);

  // Keep the latest fetcher without making it a dependency (callers pass inline lambdas).
  const fetcherRef = useRef(fetcher);
  useEffect(() => {
    fetcherRef.current = fetcher;
  });

  useEffect(() => {
    let cancelled = false;
    const run = () =>
      fetcherRef.current().then(
        (d) => {
          if (cancelled) return;
          setData(d);
          setError(undefined);
          setLoading(false);
        },
        (e) => {
          if (cancelled) return;
          setError(e);
          setLoading(false);
        },
      );
    run();
    const timer = pollMs ? setInterval(run, pollMs) : undefined;
    return () => {
      cancelled = true;
      if (timer) clearInterval(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick, pollMs]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload };
}
