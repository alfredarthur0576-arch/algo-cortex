import { useState, useEffect, useCallback, useRef } from 'react';

/**
 * Small data hooks. Kept deliberately plain: no query library, no
 * cache layer. Every screen is a live view of the backend, and a
 * stale cache on a trading dashboard is worse than a refetch.
 */

/**
 * Poll an endpoint on an interval.
 *
 * Polling is paused while the tab is hidden, because a background
 * tab polling every few seconds hammers the data providers' rate
 * limits for nobody's benefit.
 */
export function usePoll(fn, interval = 5000, deps = []) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const result = await fn();

      if (!alive.current) return;

      setError(result?.error || null);
      setData(result);
    } catch (err) {
      if (alive.current) setError(String(err));
    } finally {
      if (alive.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  useEffect(() => {
    // alive must be set true on every mount, not just the first.
    //
    // React 18 StrictMode mounts, unmounts, and remounts every
    // component in development. With a plain `alive.current = true`
    // set once, the cleanup from the first mount set it false and
    // the remount never restored it, so every response was discarded
    // and the panel rendered permanently empty.
    alive.current = true;

    load();

    let timer = null;

    const tick = () => {
      if (!alive.current) return;

      if (document.hidden) {
        // Skip this tick while hidden, reschedule, check again.
        timer = setTimeout(tick, interval);
        return;
      }

      load();
      timer = setTimeout(tick, interval);
    };

    timer = setTimeout(tick, interval);

    return () => {
      alive.current = false;
      if (timer) clearTimeout(timer);
    };
  }, [load, interval]);

  return { data, loading, error, reload: load };
}

/** One-shot fetch that can be triggered manually. */
export function useFetch(fn, deps = []) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const alive = useRef(true);

  const load = useCallback(async () => {
    setLoading(true);

    try {
      const result = await fn();

      if (!alive.current) return;

      setError(result?.error || null);
      setData(result);
    } catch (err) {
      if (alive.current) setError(String(err));
    } finally {
      if (alive.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  useEffect(() => {
    // See the note in usePoll: StrictMode's double mount in
    // development would otherwise leave every response discarded.
    alive.current = true;
    load();
    return () => {
      alive.current = false;
    };
  }, [load]);

  return { data, loading, error, reload: load };
}

/** Transient toast messages. */
export function useToast() {
  const [toast, setToast] = useState({ text: '', kind: '', visible: false });
  const timer = useRef(null);

  const show = useCallback((text, kind = '') => {
    setToast({ text, kind, visible: true });
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      setToast((t) => ({ ...t, visible: false }));
    }, 4500);
  }, []);

  useEffect(() => () => timer.current && clearTimeout(timer.current), []);

  return [toast, show];
}