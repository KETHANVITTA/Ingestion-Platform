import { useCallback, useEffect, useRef, useState } from "react";

export function errorMessage(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

interface AsyncOptions<T> {
  /** Poll interval while `pollWhile(data)` is true (default: always, when pollMs is set). */
  pollMs?: number;
  pollWhile?: (data: T) => boolean;
}

export interface AsyncState<T> {
  data: T | undefined;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

/** Fetch on mount / when deps change, optionally polling. Stale data stays visible while reloading. */
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[], opts: AsyncOptions<T> = {}): AsyncState<T> {
  const [data, setData] = useState<T | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const fnRef = useRef(fn);
  const optsRef = useRef(opts);
  fnRef.current = fn;
  optsRef.current = opts;

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const run = async () => {
      const { pollMs, pollWhile } = optsRef.current;
      try {
        const d = await fnRef.current();
        if (cancelled) return;
        setData(d);
        setError(null);
        setLoading(false);
        if (pollMs && (!pollWhile || pollWhile(d))) timer = setTimeout(run, pollMs);
      } catch (e) {
        if (cancelled) return;
        setError(errorMessage(e));
        setLoading(false);
        if (pollMs) timer = setTimeout(run, pollMs * 3);
      }
    };
    setLoading(true);
    void run();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload };
}

export function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}
