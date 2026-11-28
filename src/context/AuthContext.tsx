import React, { createContext, useContext, useState, useEffect } from 'react';
import type { User } from '../types';
import { authApi, tokenStorage, type LoginResponseData } from '../services/api';

interface AuthContextType {
  user: User | null;
  token: string | null;
  isAuthenticated: boolean;
  login: (email: string, password: string, trustDeviceToken?: string, keepSignedIn?: boolean) => Promise<LoginResponseData>;
  setSession: (token: string, user: User, keepSignedIn?: boolean) => void;
  logout: (reason?: 'manual' | 'session_expired') => Promise<void>;
  updateUser: (updatedFields: Partial<User>) => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

const AUTH_USER_KEY = 'foodie_auth_user_v4';

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [token, setToken] = useState<string | null>(() => tokenStorage.get());

  const [user, setUser] = useState<User | null>(() => {
    try {
      const saved = localStorage.getItem(AUTH_USER_KEY) || sessionStorage.getItem(AUTH_USER_KEY);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed?.must_change_password || parsed?.two_factor_setup_required) {
          return null;
        }
        return parsed;
      }
      return null;
    } catch {
      return null;
    }
  });

  useEffect(() => {
    if (user && !user.must_change_password && !user.two_factor_setup_required) {
      const serialized = JSON.stringify(user);
      if (tokenStorage.isPersistent()) {
        localStorage.setItem(AUTH_USER_KEY, serialized);
        sessionStorage.removeItem(AUTH_USER_KEY);
      } else {
        sessionStorage.setItem(AUTH_USER_KEY, serialized);
        localStorage.removeItem(AUTH_USER_KEY);
      }
    } else {
      localStorage.removeItem(AUTH_USER_KEY);
      sessionStorage.removeItem(AUTH_USER_KEY);
    }
  }, [user]);

  useEffect(() => {
    const syncProfile = () => {
      if (!tokenStorage.get()) return;
      authApi.getMe().then((freshUser) => {
        if (!freshUser.must_change_password && !freshUser.two_factor_setup_required) {
          setUser(freshUser);
        } else {
          setUser(null);
          setToken(null);
          tokenStorage.clear();
          localStorage.removeItem(AUTH_USER_KEY);
          sessionStorage.removeItem(AUTH_USER_KEY);
        }
      }).catch(() => {});
    };

    if (token) {
      syncProfile();
    }

    const handleFocus = () => syncProfile();
    window.addEventListener('focus', handleFocus);
    return () => {
      window.removeEventListener('focus', handleFocus);
    };
  }, [token]);

  const login = async (
    email: string,
    password: string,
    trustDeviceToken?: string,
    keepSignedIn: boolean = true
  ): Promise<LoginResponseData> => {
    try {
      const res = await authApi.login(email, password, trustDeviceToken, keepSignedIn);
      if (res.user && res.token && !res.must_change_password && !res.requires_2fa && !res.requires_2fa_setup) {
        setUser(res.user);
        setToken(res.token);
      } else {
        setUser(null);
        setToken(null);
        tokenStorage.clear();
        localStorage.removeItem(AUTH_USER_KEY);
        sessionStorage.removeItem(AUTH_USER_KEY);
      }
      return res;
    } catch (err: any) {
      console.error('Login error:', err.message);
      throw err;
    }
  };

  const setSession = (newToken: string, newUser: User, keepSignedIn: boolean = true) => {
    const finalUser = { ...newUser, must_change_password: false, two_factor_setup_required: false };
    tokenStorage.set(newToken, keepSignedIn);
    setToken(newToken);
    setUser(finalUser);
  };

  const logout = async (reason?: 'manual' | 'session_expired') => {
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
    setToken(null);
    setUser(null);
    await authApi.logout();
  };

  const updateUser = (updatedFields: Partial<User>) => {
    if (user) {
      setUser({ ...user, ...updatedFields });
    }
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        token,
        isAuthenticated: Boolean(user && !user.must_change_password && !user.two_factor_setup_required && token),
        login,
        setSession,
        logout,
        updateUser,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = (): AuthContextType => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};

export const useOptionalAuth = (): AuthContextType | undefined => {
  return useContext(AuthContext);
};
