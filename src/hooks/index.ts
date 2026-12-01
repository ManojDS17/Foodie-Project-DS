import { createContext, useContext } from 'react';
import type { User } from '../types';
import type { LoginResponseData } from '../services/api';

export { useSilentRefresh } from './useSilentRefresh';
export type { SilentRefreshOptions } from './useSilentRefresh';

export interface AuthContextType {
  user: User | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  login: (
    email: string,
    password: string,
    trustDeviceToken?: string,
    rememberMe?: boolean
  ) => Promise<LoginResponseData>;
  setSession: (user: User, expiresAt?: string | null) => Promise<void> | void;
  logout: (reason?: 'manual' | 'session_expired') => void;
  updateUser: (updatedFields: Partial<User>) => void;
}

export const AuthContext = createContext<AuthContextType | undefined>(undefined);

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
