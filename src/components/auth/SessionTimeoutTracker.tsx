import React, { useEffect, useRef, useCallback } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { useOptionalAuth } from '../../context/AuthContext';
import { authApi, settingsApi } from '../../services/api';

export const DEFAULT_TIMEOUT_MS = 15 * 60 * 1000;
const LAST_ACTIVE_KEY = 'foodie_last_active_time';
const THROTTLE_INTERVAL_MS = 2000;
const POLICY_SYNC_INTERVAL_MS = 15000;
const SERVER_HEARTBEAT_INTERVAL_MS = 20000;

const safeGetItem = (key: string): string | null => {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
};

const safeSetItem = (key: string, value: string): void => {
  try {
    localStorage.setItem(key, value);
  } catch {}
};

export const SessionTimeoutTracker: React.FC = () => {
  const auth = useOptionalAuth();
  const navigate = useNavigate();
  const location = useLocation();

  const isAuthenticated = auth?.isAuthenticated ?? false;
  const user = auth?.user ?? null;
  const logout = auth?.logout;

  const lastWriteRef = useRef<number>(Date.now());
  const lastHeartbeatRef = useRef<number>(Date.now());
  const timeoutLimitMsRef = useRef<number>(DEFAULT_TIMEOUT_MS);
  const requestIdRef = useRef<number>(0);
  const isExpiringRef = useRef<boolean>(false);
  const locationRef = useRef<string>(location.pathname + location.search);

  useEffect(() => {
    locationRef.current = location.pathname + location.search;
  }, [location.pathname, location.search]);

  const handleExpire = useCallback(() => {
    if (isExpiringRef.current) return;
    isExpiringRef.current = true;

    const userEmail = user?.email || '';
    const currentPath = locationRef.current;
    if (currentPath && !currentPath.startsWith('/login')) {
      try {
        sessionStorage.setItem('foodie_redirect_after_login', currentPath);
      } catch {}
    }
    try {
      sessionStorage.setItem('foodie_session_expired', 'true');
      sessionStorage.removeItem('foodie_signed_out');
      if (userEmail) {
        sessionStorage.setItem('foodie_expired_email', userEmail);
      }
      localStorage.removeItem(LAST_ACTIVE_KEY);
    } catch {}

    if (logout) logout('session_expired');
    navigate(`/login?view=expired${userEmail ? `&email=${encodeURIComponent(userEmail)}` : ''}`, {
      replace: true,
    });
  }, [user?.email, logout, navigate]);

  const applyEffectiveMinutes = useCallback(
    (minutes: number) => {
      if (!Number.isFinite(minutes) || minutes <= 0) return;
      const ms = minutes * 60 * 1000;
      timeoutLimitMsRef.current = ms;

      const storedTimeStr = safeGetItem(LAST_ACTIVE_KEY);
      const lastActive = storedTimeStr ? Number(storedTimeStr) : lastWriteRef.current;
      const elapsedMs = Date.now() - (isNaN(lastActive) ? lastWriteRef.current : lastActive);
      if (elapsedMs >= ms) {
        handleExpire();
      }
    },
    [handleExpire]
  );

  // Fetch effective session timeout dynamically from server without bumping idle activity
  const fetchEffectiveTimeout = useCallback(async () => {
    if (!isAuthenticated) return;
    const currentReqId = ++requestIdRef.current;
    try {
      const res = await settingsApi.getEffectiveTimeout();
      if (currentReqId === requestIdRef.current && res && res.effective_timeout_minutes > 0) {
        applyEffectiveMinutes(res.effective_timeout_minutes);
      }
    } catch {
      // Preserve confirmed timeout on transient network error
    }
  }, [isAuthenticated, applyEffectiveMinutes]);

  useEffect(() => {
    if (!isAuthenticated) {
      isExpiringRef.current = false;
      requestIdRef.current += 1;
      timeoutLimitMsRef.current = DEFAULT_TIMEOUT_MS;
      return;
    }

    isExpiringRef.current = false;
    fetchEffectiveTimeout();

    const initialNow = Date.now();
    lastWriteRef.current = initialNow;
    lastHeartbeatRef.current = initialNow;
    safeSetItem(LAST_ACTIVE_KEY, initialNow.toString());

    const handleSettingsUpdated = () => {
      const now = Date.now();
      lastWriteRef.current = now;
      lastHeartbeatRef.current = now;
      safeSetItem(LAST_ACTIVE_KEY, now.toString());
      fetchEffectiveTimeout();
    };
    window.addEventListener('foodie:settings-updated', handleSettingsUpdated);

    const getLimitMs = (): number => {
      const devOverride = (window as any).__FOODIE_SESSION_TIMEOUT_MS__;
      if (typeof devOverride === 'number' && devOverride > 0) {
        return devOverride;
      }
      return timeoutLimitMsRef.current;
    };

    const checkInactivity = () => {
      const storedTimeStr = safeGetItem(LAST_ACTIVE_KEY);
      const lastActive = storedTimeStr ? Number(storedTimeStr) : lastWriteRef.current;
      const elapsedMs = Date.now() - (isNaN(lastActive) ? lastWriteRef.current : lastActive);
      const currentLimit = getLimitMs();

      if (elapsedMs >= currentLimit) {
        handleExpire();
      }
    };

    const recordUserActivity = () => {
      if (isExpiringRef.current) return;
      const now = Date.now();
      if (now - lastWriteRef.current > THROTTLE_INTERVAL_MS) {
        lastWriteRef.current = now;
        safeSetItem(LAST_ACTIVE_KEY, now.toString());
      }
      if (now - lastHeartbeatRef.current >= SERVER_HEARTBEAT_INTERVAL_MS) {
        lastHeartbeatRef.current = now;
        authApi
          .heartbeat()
          .then((res) => {
            if (res && res.effective_timeout_minutes > 0) {
              applyEffectiveMinutes(res.effective_timeout_minutes);
            }
          })
          .catch(() => {});
      }
    };

    const activityEvents = ['mousedown', 'mousemove', 'keydown', 'scroll', 'touchstart', 'click'];
    activityEvents.forEach((event) => {
      window.addEventListener(event, recordUserActivity, { passive: true });
    });

    const intervalId = window.setInterval(checkInactivity, 1000);
    const policySyncId = window.setInterval(fetchEffectiveTimeout, POLICY_SYNC_INTERVAL_MS);

    const handleStorageChange = (e: StorageEvent) => {
      if (e.key === LAST_ACTIVE_KEY && e.newValue) {
        const remoteTime = Number(e.newValue);
        if (!isNaN(remoteTime) && remoteTime > lastWriteRef.current) {
          lastWriteRef.current = remoteTime;
          lastHeartbeatRef.current = Math.max(lastHeartbeatRef.current, remoteTime);
        }
      }
      // Cross-tab synchronization when settings are updated in another tab/window
      if (e.key === 'foodie:settings_updated_at') {
        fetchEffectiveTimeout();
      }
    };
    window.addEventListener('storage', handleStorageChange);

    const handleVisibilityOrFocus = () => {
      if (document.visibilityState === 'visible') {
        checkInactivity();
        if (!isExpiringRef.current) {
          fetchEffectiveTimeout();
        }
      }
    };
    document.addEventListener('visibilitychange', handleVisibilityOrFocus);
    window.addEventListener('focus', handleVisibilityOrFocus);

    return () => {
      activityEvents.forEach((event) => {
        window.removeEventListener(event, recordUserActivity);
      });
      window.clearInterval(intervalId);
      window.clearInterval(policySyncId);
      window.removeEventListener('storage', handleStorageChange);
      window.removeEventListener('foodie:settings-updated', handleSettingsUpdated);
      document.removeEventListener('visibilitychange', handleVisibilityOrFocus);
      window.removeEventListener('focus', handleVisibilityOrFocus);
    };
  }, [isAuthenticated, fetchEffectiveTimeout, applyEffectiveMinutes, handleExpire]);

  return null;
};
