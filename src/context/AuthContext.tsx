import React, { useState, useEffect, useCallback, useRef } from 'react';
import type { User } from '../types';
import { authApi, clearLegacyAuthStorage, type LoginResponseData } from '../services/api';
import { AuthContext } from '../hooks';
import { clearClientCache } from '../utils/clientCache';

const isExpiryValid = (expiresAt: string | null | undefined): boolean => {
  if (!expiresAt) return false;
  const parsed = Date.parse(expiresAt);
  return Number.isFinite(parsed) && parsed > Date.now();
};

const isOnboardingComplete = (candidate: Partial<User> | null | undefined): boolean => {
  if (!candidate) return false;
  if (candidate.must_change_password) return false;
  if (candidate.two_factor_setup_required && !candidate.two_factor_enabled) return false;
  return true;
};

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [expiresAt, setExpiresAt] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const userRef = useRef<User | null>(null);
  const expiresAtRef = useRef<string | null>(null);
  const lastVerifiedAtRef = useRef<number>(0);
  const sessionGenRef = useRef<number>(0);
  const verifyAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    userRef.current = user;
    expiresAtRef.current = expiresAt;
  }, [user, expiresAt]);

  const clearSessionState = useCallback(() => {
    sessionGenRef.current += 1;
    verifyAbortRef.current?.abort();
    verifyAbortRef.current = null;
    clearLegacyAuthStorage();
    clearClientCache();
    lastVerifiedAtRef.current = 0;
    userRef.current = null;
    expiresAtRef.current = null;
    setUser(null);
    setExpiresAt(null);
    setIsLoading(false);
  }, []);

  const verifySession = useCallback(
    async (signal?: AbortSignal) => {
      verifyAbortRef.current?.abort();
      const controller = new AbortController();
      verifyAbortRef.current = controller;
      const gen = sessionGenRef.current;

      const onExternalAbort = () => controller.abort();
      signal?.addEventListener('abort', onExternalAbort, { once: true });

      try {
        const me = await authApi.getMe(controller.signal);
        if (controller.signal.aborted || gen !== sessionGenRef.current) return;
        const { expires_at, ...userData } = me;
        if (!isExpiryValid(expires_at) || !isOnboardingComplete(userData)) {
          clearSessionState();
          return;
        }
        lastVerifiedAtRef.current = Date.now();
        setUser(userData as User);
        setExpiresAt(expires_at || null);
      } catch (err: any) {
        if (
          err?.name === 'AbortError' ||
          controller.signal.aborted ||
          gen !== sessionGenRef.current
        ) {
          return;
        }
        clearSessionState();
      } finally {
        signal?.removeEventListener('abort', onExternalAbort);
        if (verifyAbortRef.current === controller) {
          verifyAbortRef.current = null;
        }
        if (!controller.signal.aborted && gen === sessionGenRef.current) {
          setIsLoading(false);
        }
      }
    },
    [clearSessionState]
  );

  useEffect(() => {
    const controller = new AbortController();
    verifyAbortRef.current?.abort();
    verifyAbortRef.current = controller;
    const gen = sessionGenRef.current;
    clearLegacyAuthStorage();

    authApi
      .getMe(controller.signal)
      .then((me) => {
        if (controller.signal.aborted || gen !== sessionGenRef.current) return;
        const { expires_at, ...userData } = me;
        if (!isExpiryValid(expires_at) || !isOnboardingComplete(userData)) {
          clearSessionState();
          return;
        }
        lastVerifiedAtRef.current = Date.now();
        setUser(userData as User);
        setExpiresAt(expires_at || null);
      })
      .catch((err: any) => {
        if (
          err?.name === 'AbortError' ||
          controller.signal.aborted ||
          gen !== sessionGenRef.current
        ) {
          return;
        }
        clearSessionState();
      })
      .finally(() => {
        if (verifyAbortRef.current === controller) {
          verifyAbortRef.current = null;
        }
        if (!controller.signal.aborted && gen === sessionGenRef.current) {
          setIsLoading(false);
        }
      });

    return () => {
      controller.abort();
    };
  }, [clearSessionState]);

  useEffect(() => {
    const handleFocus = () => {
      if (expiresAtRef.current && !isExpiryValid(expiresAtRef.current)) {
        clearSessionState();
        return;
      }
      if (userRef.current && Date.now() - lastVerifiedAtRef.current >= 60_000) {
        verifySession();
      }
    };

    const handleUnauthorized = () => {
      clearSessionState();
    };

    const handleStorage = (event: StorageEvent) => {
      if (event.key !== 'foodie_auth_sync') return;
      if (event.newValue) {
        try {
          const parsed = JSON.parse(event.newValue);
          if (parsed && parsed.type === 'logout') {
            clearSessionState();
            return;
          }
        } catch {}
      }
      lastVerifiedAtRef.current = 0;
      verifySession();
    };

    window.addEventListener('focus', handleFocus);
    window.addEventListener('foodie:unauthorized', handleUnauthorized);
    window.addEventListener('storage', handleStorage);
    return () => {
      window.removeEventListener('focus', handleFocus);
      window.removeEventListener('foodie:unauthorized', handleUnauthorized);
      window.removeEventListener('storage', handleStorage);
    };
  }, [clearSessionState, verifySession]);

  const setSession = useCallback(
    async (newUser: User, newExpiresAt?: string | null) => {
      const cleanUser: User = {
        ...newUser,
        must_change_password: false,
        two_factor_setup_required: false,
      };
      if (!isExpiryValid(newExpiresAt)) {
        await verifySession();
        return;
      }
      sessionGenRef.current += 1;
      lastVerifiedAtRef.current = Date.now();
      try {
        localStorage.setItem('foodie_auth_sync', String(Date.now()));
      } catch {
        // Ignore storage access errors in restricted browser contexts.
      }
      setUser(cleanUser);
      setExpiresAt(newExpiresAt || null);
      setIsLoading(false);
    },
    [verifySession]
  );

  const login = async (
    email: string,
    password: string,
    trustDeviceToken?: string,
    rememberMe = true
  ): Promise<LoginResponseData> => {
    sessionGenRef.current += 1;
    verifyAbortRef.current?.abort();
    verifyAbortRef.current = null;

    const res = await authApi.login(email, password, trustDeviceToken, rememberMe);
    if (res.must_change_password || res.requires_2fa || res.requires_2fa_setup) {
      userRef.current = null;
      expiresAtRef.current = null;
      setUser(null);
      setExpiresAt(null);
      setIsLoading(false);
      return res;
    }

    if (!res.user || !isExpiryValid(res.expires_at)) {
      clearSessionState();
      throw new Error('Authentication session did not return a valid expiration.');
    }

    sessionGenRef.current += 1;
    lastVerifiedAtRef.current = Date.now();
    try {
      localStorage.setItem('foodie_auth_sync', String(Date.now()));
    } catch {
      // Ignore storage access errors in restricted browser contexts.
    }
    setUser(res.user);
    setExpiresAt(res.expires_at || null);
    setIsLoading(false);
    return res;
  };

  const logout = useCallback(
    (reason?: 'manual' | 'session_expired') => {
      if (reason === 'session_expired' || sessionStorage.getItem('foodie_session_expired') === 'true') {
        sessionStorage.setItem('foodie_session_expired', 'true');
        sessionStorage.removeItem('foodie_signed_out');
      } else {
        sessionStorage.removeItem('foodie_session_expired');
        sessionStorage.removeItem('foodie_expired_email');
        sessionStorage.setItem('foodie_signed_out', 'true');
        try {
          localStorage.removeItem('foodie_last_active_time');
        } catch {}
      }
      Promise.resolve(authApi.logout())
        .catch(() => {})
        .finally(() => {
          try {
            localStorage.setItem('foodie_auth_sync', JSON.stringify({ type: 'logout', ts: Date.now() }));
          } catch {
            // Ignore storage access errors in restricted browser contexts.
          }
        });
      clearSessionState();
    },
    [clearSessionState]
  );

  const updateUser = (updatedFields: Partial<User>) => {
    if (user) {
      setUser({ ...user, ...updatedFields });
    }
  };

  const isAuthenticated = Boolean(user && isOnboardingComplete(user) && isExpiryValid(expiresAt));
  const isLoginRoute = typeof window !== 'undefined' && window.location.pathname.includes('/login');

  return (
    <AuthContext.Provider
      value={{
        user,
        isAuthenticated,
        isLoading,
        login,
        setSession,
        logout,
        updateUser,
      }}
    >
      {isLoading && !isLoginRoute ? (
        <div className="min-h-screen flex items-center justify-center bg-white text-sm text-foreground-muted">
          Verifying session...
        </div>
      ) : (
        children
      )}
    </AuthContext.Provider>
  );
};
