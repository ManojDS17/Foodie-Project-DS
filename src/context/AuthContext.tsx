import React, { useState, useEffect, useCallback, useRef } from 'react';
import type { User } from '../types';
import { authApi, clearLegacyAuthStorage } from '../services/api';
import { AuthContext } from '../hooks';
import { clearClientCache } from '../utils/clientCache';

const isExpiryValid = (expiresAt: string | null | undefined): boolean => {
  if (!expiresAt) return false;
  const parsed = Date.parse(expiresAt);
  return Number.isFinite(parsed) && parsed > Date.now();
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
        if (!isExpiryValid(expires_at)) {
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
    const gen = sessionGenRef.current;
    clearLegacyAuthStorage();

    authApi
      .getMe(controller.signal)
      .then((me) => {
        if (controller.signal.aborted || gen !== sessionGenRef.current) return;
        const { expires_at, ...userData } = me;
        if (!isExpiryValid(expires_at)) {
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

  const login = async (email: string, password: string, rememberMe = true): Promise<boolean> => {
    sessionGenRef.current += 1;
    verifyAbortRef.current?.abort();
    verifyAbortRef.current = null;
    const res = await authApi.login(email, password, rememberMe);
    if (!isExpiryValid(res.expires_at)) {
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
    return true;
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
      }
      authApi.logout();
      try {
        localStorage.setItem('foodie_auth_sync', String(Date.now()));
      } catch {
        // Ignore storage access errors in restricted browser contexts.
      }
      clearSessionState();
    },
    [clearSessionState]
  );

  const updateUser = (updatedFields: Partial<User>) => {
    if (user) {
      setUser({ ...user, ...updatedFields });
    }
  };

  const isAuthenticated = Boolean(user && isExpiryValid(expiresAt));
  const isLoginRoute = typeof window !== 'undefined' && window.location.pathname.includes('/login');

  return (
    <AuthContext.Provider
      value={{
        user,
        isAuthenticated,
        isLoading,
        login,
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
