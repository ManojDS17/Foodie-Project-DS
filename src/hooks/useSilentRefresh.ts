import { useEffect, useRef, useState, useCallback } from 'react';

export interface SilentRefreshOptions {
  intervalMs?: number;
  enabled?: boolean;
}

export function useSilentRefresh(
  refreshFn: (signal: AbortSignal) => Promise<boolean | void> | boolean | void,
  options: SilentRefreshOptions = {}
) {
  const { intervalMs = 12000, enabled = true } = options;
  const isMountedRef = useRef(true);
  const isRefreshingRef = useRef(false);
  const activeControllerRef = useRef<AbortController | null>(null);
  const savedCallback = useRef(refreshFn);
  const lastSuccessAtRef = useRef<number>(0);
  const [lastUpdated, setLastUpdated] = useState<Date>(() => new Date());
  const [isRefreshing, setIsRefreshing] = useState(false);

  useEffect(() => {
    savedCallback.current = refreshFn;
  }, [refreshFn]);

  const executeRefresh = useCallback(async () => {
    if (document.hidden || !navigator.onLine || isRefreshingRef.current) {
      return;
    }

    try {
      const lastActiveStr = localStorage.getItem('foodie_last_active_time');
      if (lastActiveStr) {
        const lastActive = Number(lastActiveStr);
        if (!Number.isNaN(lastActive) && Date.now() - lastActive >= 60000) {
          return;
        }
      }
    } catch {}

    const controller = new AbortController();
    activeControllerRef.current = controller;

    try {
      isRefreshingRef.current = true;
      if (isMountedRef.current) setIsRefreshing(true);
      const result = await savedCallback.current(controller.signal);
      if (result !== false && !controller.signal.aborted && isMountedRef.current) {
        lastSuccessAtRef.current = Date.now();
        setLastUpdated(new Date());
      }
    } catch (err: any) {
      if (err?.name !== 'AbortError') {
        console.warn('Silent refresh deferred:', err);
      }
    } finally {
      isRefreshingRef.current = false;
      if (isMountedRef.current) setIsRefreshing(false);
      if (activeControllerRef.current === controller) {
        activeControllerRef.current = null;
      }
    }
  }, []);

  useEffect(() => {
    isMountedRef.current = true;
    if (!enabled) {
      activeControllerRef.current?.abort();
      activeControllerRef.current = null;
      return () => {
        isMountedRef.current = false;
      };
    }

    const intervalId = window.setInterval(executeRefresh, intervalMs);

    const handleVisibilityChange = () => {
      if (
        !document.hidden &&
        (lastSuccessAtRef.current === 0 ||
          Date.now() - lastSuccessAtRef.current >= Math.min(intervalMs, 5000))
      ) {
        executeRefresh();
      }
    };

    document.addEventListener('visibilitychange', handleVisibilityChange);

    return () => {
      isMountedRef.current = false;
      window.clearInterval(intervalId);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      activeControllerRef.current?.abort();
      activeControllerRef.current = null;
    };
  }, [intervalMs, enabled, executeRefresh]);

  return {
    lastUpdated,
    isRefreshing,
    triggerRefresh: executeRefresh,
  };
}
