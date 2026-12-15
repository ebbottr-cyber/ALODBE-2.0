import { useCallback, useEffect, useRef, useState } from "react";

export interface ApiState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

export function useApi<T>(fn: () => Promise<T>, intervalMs?: number): ApiState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const request = useRef(fn);
  request.current = fn;
  const trigger = useRef<() => void>(() => undefined);
  const reload = useCallback(() => trigger.current(), []);

  useEffect(() => {
    let alive = true;
    let inFlight = false;
    let rerun = false;
    let timer: number | undefined;

    function clearTimer() {
      if (timer !== undefined) window.clearTimeout(timer);
      timer = undefined;
    }

    function schedule() {
      clearTimer();
      if (!alive || !intervalMs) return;
      timer = window.setTimeout(() => {
        if (document.visibilityState === "hidden") schedule();
        else void run();
      }, intervalMs);
    }

    async function run(manual = false) {
      if (!alive) return;
      if (inFlight) {
        if (manual) rerun = true;
        return;
      }
      clearTimer();
      inFlight = true;
      setLoading(true);
      try {
        const response = await request.current();
        if (alive) {
          setData(response);
          setError(null);
        }
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : String(e));
      } finally {
        inFlight = false;
        if (alive) {
          setLoading(false);
          if (rerun) {
            rerun = false;
            void run();
          } else schedule();
        }
      }
    }

    function visibilityChanged() {
      if (intervalMs && document.visibilityState === "visible" && !inFlight) void run();
    }

    trigger.current = () => { void run(true); };
    document.addEventListener("visibilitychange", visibilityChanged);
    void run();
    return () => {
      alive = false;
      clearTimer();
      trigger.current = () => undefined;
      document.removeEventListener("visibilitychange", visibilityChanged);
    };
  }, [intervalMs]);

  return { data, error, loading, reload };
}
