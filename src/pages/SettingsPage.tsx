import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Settings as SettingsIcon,
  Clock,
  Save,
  RotateCcw,
  AlertCircle,
  Users,
} from 'lucide-react';
import { useAuth } from '../hooks';
import { settingsApi } from '../services/api';
import { Button } from '../components/common/ui/Button';
import { Toast } from '../components/common/Toast';

export const SettingsPage: React.FC = () => {
  const navigate = useNavigate();
  const { user } = useAuth();

  const isOem = user?.role === 'OEM_MANAGER';
  const isOperator = user?.role === 'OPERATOR';

  useEffect(() => {
    if (isOperator) {
      navigate('/', { replace: true });
    }
  }, [isOperator, navigate]);

  // Input states stored as strings to facilitate strict digit validation
  const [sessionTimeoutStr, setSessionTimeoutStr] = useState<string>('');
  const [fallbackTimeoutStr, setFallbackTimeoutStr] = useState<string>('');

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isLoadSuccess, setIsLoadSuccess] = useState<boolean>(false);
  const [isSaving, setIsSaving] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [toast, setToast] = useState<{ message: string; type: 'success' | 'error' } | null>(null);

  // Field validation error states
  const [sessionTimeoutError, setSessionTimeoutError] = useState<string | null>(null);
  const [fallbackTimeoutError, setFallbackTimeoutError] = useState<string | null>(null);

  const loadSettings = useCallback(async () => {
    if (isOperator) return;

    setIsLoading(true);
    setErrorMessage(null);
    try {
      const data = await settingsApi.get();
      setSessionTimeoutStr(
        data.session_timeout_minutes !== null && data.session_timeout_minutes !== undefined
          ? data.session_timeout_minutes.toString()
          : ''
      );
      if (isOem) {
        setFallbackTimeoutStr(
          data.fallback_session_timeout_minutes !== null && data.fallback_session_timeout_minutes !== undefined
            ? data.fallback_session_timeout_minutes.toString()
            : ''
        );
      }
      setIsLoadSuccess(true);
    } catch (err: any) {
      setIsLoadSuccess(false);
      setErrorMessage(err.message || 'Failed to load configuration settings.');
    } finally {
      setIsLoading(false);
    }
  }, [isOem, isOperator]);

  useEffect(() => {
    if (isOperator) return;
    let active = true;
    settingsApi
      .get()
      .then((data) => {
        if (!active) return;
        setSessionTimeoutStr(
          data.session_timeout_minutes !== null && data.session_timeout_minutes !== undefined
            ? data.session_timeout_minutes.toString()
            : ''
        );
        if (isOem) {
          setFallbackTimeoutStr(
            data.fallback_session_timeout_minutes !== null && data.fallback_session_timeout_minutes !== undefined
              ? data.fallback_session_timeout_minutes.toString()
              : ''
          );
        }
        setErrorMessage(null);
        setIsLoadSuccess(true);
      })
      .catch((err: any) => {
        if (!active) return;
        setIsLoadSuccess(false);
        setErrorMessage(err.message || 'Failed to load configuration settings.');
      })
      .finally(() => {
        if (active) setIsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [isOem, isOperator]);

  if (isOperator) {
    return null;
  }

  const handleTimeoutInput = (
    value: string,
    setter: (val: string) => void,
    errorSetter: (err: string | null) => void
  ) => {
    if (value === '') {
      setter('');
      errorSetter(null);
      return;
    }

    if (/[^0-9]/.test(value)) {
      setter(value);
      errorSetter('Only whole numbers are allowed. Decimal points, signs (+, -), and spaces are not permitted.');
      return;
    }

    const cleanDigits = value.replace(/^0+(?=\d)/, '');
    setter(cleanDigits);

    const parsed = parseInt(cleanDigits, 10);
    if (isNaN(parsed) || parsed <= 0) {
      errorSetter('Please enter a valid positive number of minutes (minimum 1).');
    } else if (parsed > 1440) {
      errorSetter('Maximum session timeout is 1440 minutes (24 hours).');
    } else {
      errorSetter(null);
    }
  };

  const handleReset = () => {
    setSessionTimeoutError(null);
    setFallbackTimeoutError(null);
    loadSettings();
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMessage(null);

    let hasError = false;

    if (sessionTimeoutStr) {
      if (/[^0-9]/.test(sessionTimeoutStr)) {
        setSessionTimeoutError('Only whole numbers are allowed. Decimal points, signs (+, -), and spaces are not permitted.');
        hasError = true;
      } else {
        const parsed = parseInt(sessionTimeoutStr, 10);
        if (isNaN(parsed) || parsed <= 0) {
          setSessionTimeoutError('Please enter a valid positive number of minutes (minimum 1).');
          hasError = true;
        } else if (parsed > 1440) {
          setSessionTimeoutError('Maximum session timeout is 1440 minutes (24 hours).');
          hasError = true;
        }
      }
    }

    if (isOem && fallbackTimeoutStr) {
      if (/[^0-9]/.test(fallbackTimeoutStr)) {
        setFallbackTimeoutError('Only whole numbers are allowed. Decimal points, signs (+, -), and spaces are not permitted.');
        hasError = true;
      } else {
        const parsedFallback = parseInt(fallbackTimeoutStr, 10);
        if (isNaN(parsedFallback) || parsedFallback <= 0) {
          setFallbackTimeoutError('Please enter a valid positive number of minutes (minimum 1).');
          hasError = true;
        } else if (parsedFallback > 1440) {
          setFallbackTimeoutError('Maximum session timeout is 1440 minutes (24 hours).');
          hasError = true;
        }
      }
    }

    if (hasError) return;

    setIsSaving(true);
    try {
      const payload = {
        session_timeout_minutes: sessionTimeoutStr ? parseInt(sessionTimeoutStr, 10) : null,
        ...(isOem
          ? { fallback_session_timeout_minutes: fallbackTimeoutStr ? parseInt(fallbackTimeoutStr, 10) : null }
          : {}),
      };

      await settingsApi.update(payload);

      // Trigger app-wide timer update and cross-tab storage sync
      window.dispatchEvent(new CustomEvent('foodie:settings-updated'));
      try {
        localStorage.setItem('foodie:settings_updated_at', Date.now().toString());
      } catch {}

      setToast({
        message: 'Security settings updated successfully!',
        type: 'success',
      });
    } catch (err: any) {
      setErrorMessage(err.message || 'Failed to save configuration settings.');
      setToast({
        message: err.message || 'Failed to save configuration settings.',
        type: 'error',
      });
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-6 max-w-4xl mx-auto select-none pb-12 animate-fade-in">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-border-strong">
        <div>
          <div className="flex items-center gap-2">
            <div className="w-8 h-8 rounded-lg bg-surface-subtle border border-border-strong flex items-center justify-center text-foreground">
              <SettingsIcon className="w-4 h-4" />
            </div>
            <h1 className="text-xl font-bold text-foreground">Settings & Security</h1>
          </div>
        </div>
      </div>

      {errorMessage && (
        <div className="p-3.5 bg-primary-light border border-primary rounded-xl flex items-start justify-between gap-2.5 text-xs text-status-fault-text">
          <div className="flex items-start gap-2.5">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{errorMessage}</span>
          </div>
          {!isLoadSuccess && (
            <button
              type="button"
              onClick={loadSettings}
              className="font-bold underline text-status-fault-text hover:opacity-80 shrink-0 ml-2"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {isLoading ? (
        <div className="bg-white rounded-2xl border border-border-strong p-8 flex flex-col items-center justify-center gap-3">
          <div className="w-6 h-6 border-2 border-primary border-t-transparent rounded-full animate-spin" />
          <p className="text-xs text-foreground-muted">Loading settings...</p>
        </div>
      ) : !isLoadSuccess ? (
        <div className="bg-white rounded-2xl border border-border-strong p-8 flex flex-col items-center justify-center gap-4 text-center">
          <AlertCircle className="w-8 h-8 text-status-fault-text" />
          <p className="text-xs font-medium text-foreground-muted">Unable to load settings at this time.</p>
          <Button type="button" variant="secondary" onClick={loadSettings} className="text-xs">
            <RotateCcw className="w-3.5 h-3.5 mr-1.5" />
            Retry loading
          </Button>
        </div>
      ) : (
        /* OEM and Site Admin Settings Form */
        <form onSubmit={handleSave} className="flex flex-col gap-6">
          <div className="bg-white rounded-2xl border border-border-strong p-5 sm:p-6 shadow-xs space-y-6">
            <div className="flex items-start gap-3">
              <div className="w-10 h-10 rounded-xl bg-surface-subtle border border-border-strong flex items-center justify-center shrink-0 text-foreground">
                <Clock className="w-5 h-5" />
              </div>
              <div className="flex-1">
                <h2 className="text-sm font-bold text-foreground">
                  Session timeout
                </h2>
              </div>
            </div>

            {/* Field: Session Timeout */}
            <div className="pt-2 border-t border-border-subtle max-w-lg">
              <label
                htmlFor="session-timeout-input"
                className="block text-xs font-semibold text-foreground mb-1.5"
              >
                Session timeout
              </label>

              <div className="relative">
                <input
                  id="session-timeout-input"
                  type="text"
                  inputMode="numeric"
                  pattern="[0-9]*"
                  value={sessionTimeoutStr}
                  disabled={isSaving}
                  onChange={(e) =>
                    handleTimeoutInput(e.target.value, setSessionTimeoutStr, setSessionTimeoutError)
                  }
                  placeholder="e.g. 15"
                  className={`w-full px-3.5 py-2.5 pr-20 rounded-xl border text-xs font-medium transition-colors disabled:bg-surface-hover disabled:cursor-not-allowed ${
                    sessionTimeoutError
                      ? 'border-primary bg-primary-light text-status-fault-text focus:outline-none focus:border-primary focus:ring-1 focus:ring-primary'
                      : 'border-border-strong bg-white text-foreground focus:outline-none focus:border-foreground'
                  }`}
                />
                <div className="absolute inset-y-0 right-0 flex items-center pr-3 pointer-events-none text-xs text-foreground-subtle font-medium">
                  minutes
                </div>
              </div>

              {sessionTimeoutError ? (
                <p className="text-[11px] text-status-fault-text mt-1.5 flex items-start gap-1 font-medium leading-tight">
                  <AlertCircle className="w-3.5 h-3.5 shrink-0 mt-0.5 text-status-fault-text" />
                  <span>{sessionTimeoutError}</span>
                </p>
              ) : (
                <p className="text-[11px] text-foreground-muted mt-1">
                  Input the time in minutes
                </p>
              )}
            </div>

            {/* OEM-Only Box: Fallback for All Users */}
            {isOem && (
              <div className="pt-6 border-t border-border-subtle space-y-4">
                <div className="flex items-start gap-3">
                  <div className="w-10 h-10 rounded-xl bg-surface-subtle border border-border-strong flex items-center justify-center shrink-0 text-foreground">
                    <Users className="w-5 h-5" />
                  </div>
                  <div className="flex-1">
                    <h2 className="text-sm font-bold text-foreground">Fallback for All users</h2>
                  </div>
                </div>

                <div className="max-w-lg">
                  <label
                    htmlFor="fallback-timeout-input"
                    className="block text-xs font-semibold text-foreground mb-1.5"
                  >
                    Fallback for All users
                  </label>

                  <div className="relative">
                    <input
                      id="fallback-timeout-input"
                      type="text"
                      inputMode="numeric"
                      pattern="[0-9]*"
                      value={fallbackTimeoutStr}
                      disabled={isSaving}
                      onChange={(e) =>
                        handleTimeoutInput(e.target.value, setFallbackTimeoutStr, setFallbackTimeoutError)
                      }
                      placeholder="e.g. 30"
                      className={`w-full px-3.5 py-2.5 pr-20 rounded-xl border text-xs font-medium transition-colors disabled:bg-surface-hover disabled:cursor-not-allowed ${
                        fallbackTimeoutError
                          ? 'border-primary bg-primary-light text-status-fault-text focus:outline-none focus:border-primary focus:ring-1 focus:ring-primary'
                          : 'border-border-strong bg-white text-foreground focus:outline-none focus:border-foreground'
                      }`}
                    />
                    <div className="absolute inset-y-0 right-0 flex items-center pr-3 pointer-events-none text-xs text-foreground-subtle font-medium">
                      minutes
                    </div>
                  </div>

                  {fallbackTimeoutError ? (
                    <p className="text-[11px] text-status-fault-text mt-1.5 flex items-start gap-1 font-medium leading-tight">
                      <AlertCircle className="w-3.5 h-3.5 shrink-0 mt-0.5 text-status-fault-text" />
                      <span>{fallbackTimeoutError}</span>
                    </p>
                  ) : (
                    <p className="text-[11px] text-foreground-muted mt-1">
                      Input the time in minutes
                    </p>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Form Actions */}
          <div className="flex items-center justify-end gap-3 pt-2">
            <Button
              type="button"
              variant="secondary"
              onClick={handleReset}
              disabled={isSaving}
              className="px-4 py-2 text-xs font-semibold"
            >
              <RotateCcw className="w-3.5 h-3.5 mr-1.5" />
              Reset
            </Button>

            <Button
              type="submit"
              variant="primary"
              disabled={isSaving || !isLoadSuccess}
              className="px-5 py-2 text-xs font-semibold shadow-xs"
            >
              {isSaving ? (
                <>
                  <div className="w-3.5 h-3.5 border-2 border-white border-t-transparent rounded-full animate-spin mr-1.5" />
                  Saving...
                </>
              ) : (
                <>
                  <Save className="w-3.5 h-3.5 mr-1.5" />
                  Save Settings
                </>
              )}
            </Button>
          </div>
        </form>
      )}

      {toast && (
        <Toast
          message={toast.message}
          type={toast.type}
          onClose={() => setToast(null)}
        />
      )}
    </div>
  );
};
