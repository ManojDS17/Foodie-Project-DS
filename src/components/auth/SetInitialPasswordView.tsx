import React, { useState } from 'react';
import { Lock, Eye, EyeOff, Loader2, AlertCircle } from 'lucide-react';
import { PasswordRequirementChecklist } from './PasswordRequirementChecklist';
import { BRAND_ASSETS } from '../../config/brandConfig';
import { getPasswordChecks } from '../../services/api';

interface SetInitialPasswordViewProps {
  email: string;
  firstName?: string;
  onSubmit: (newPassword: string, confirmPassword: string) => Promise<void>;
  isLoading: boolean;
}

export const SetInitialPasswordView: React.FC<SetInitialPasswordViewProps> = ({
  email,
  firstName = 'User',
  onSubmit,
  isLoading,
}) => {
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showNewPassword, setShowNewPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const pwdChecks = getPasswordChecks(newPassword, confirmPassword);
  const isFormValid = pwdChecks.isPolicyMet && pwdChecks.passwordsMatch;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!isFormValid) {
      setError('Please satisfy all password security requirements before continuing.');
      return;
    }

    try {
      await onSubmit(newPassword, confirmPassword);
    } catch (err: any) {
      setError(err.message || 'Failed to update password. Please try again.');
    }
  };

  return (
    <div className="w-full max-w-sm mx-auto">
      {/* Icon Badge */}
      <div className="flex justify-center mb-3">
        <div className="w-12 h-12 rounded-full bg-rose-50 border border-rose-100 flex items-center justify-center text-[#E32032] shadow-xs">
          <Lock className="w-5 h-5 stroke-[2.2]" />
        </div>
      </div>

      {/* Header */}
      <div className="text-center mb-6">
        <h1 className="text-xl font-bold text-gray-900 tracking-tight">Set your password</h1>
        <p className="text-xs text-gray-500 mt-1.5 leading-relaxed">
          Welcome, {firstName || 'User'}. You signed in with a temporary password. Choose your own password to continue.
        </p>
      </div>

      {/* Error Alert */}
      {error && (
        <div
          id="initial-password-error"
          role="alert"
          className="mb-4 p-3 bg-red-50 border border-red-200 rounded-lg flex items-start gap-2.5 text-xs text-red-700"
        >
          <AlertCircle className="w-4 h-4 shrink-0 text-red-600 mt-0.5" />
          <span className="leading-relaxed">{error}</span>
        </div>
      )}

      {/* Form */}
      <form onSubmit={handleSubmit} className="space-y-4">
        {/* Email Field (Read-only) */}
        <div>
          <label htmlFor="initial-email-field" className="block text-xs font-semibold text-gray-700 mb-1.5">
            Email
          </label>
          <input
            id="initial-email-field"
            type="email"
            value={email}
            disabled
            readOnly
            className="w-full px-3.5 py-2.5 bg-gray-50 text-gray-700 border border-gray-200 rounded-lg text-xs sm:text-sm font-medium cursor-not-allowed select-none"
          />
        </div>

        {/* New Password */}
        <div>
          <label htmlFor="initial-new-password" className="block text-xs font-semibold text-gray-700 mb-1.5">
            New password
          </label>
          <div className="relative">
            <input
              id="initial-new-password"
              type={showNewPassword ? 'text' : 'password'}
              value={newPassword}
              onChange={(e) => {
                setNewPassword(e.target.value);
                if (error) setError(null);
              }}
              required
              disabled={isLoading}
              aria-invalid={Boolean(error)}
              aria-describedby={error ? 'initial-password-error' : undefined}
              placeholder="••••••••••••"
              className="w-full px-3.5 py-2.5 pr-10 bg-white border border-gray-200 rounded-lg text-sm text-gray-900 placeholder:text-gray-400 focus:outline-none focus:border-[#E32032] focus:ring-2 focus:ring-red-100 transition"
            />
            <button
              type="button"
              onClick={() => setShowNewPassword(!showNewPassword)}
              aria-label={showNewPassword ? 'Hide new password' : 'Show new password'}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-600 p-0.5"
            >
              {showNewPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
            </button>
          </div>
        </div>

        {/* Confirm New Password */}
        <div>
          <label htmlFor="initial-confirm-password" className="block text-xs font-semibold text-gray-700 mb-1.5">
            Confirm new password
          </label>
          <div className="relative">
            <input
              id="initial-confirm-password"
              type={showConfirmPassword ? 'text' : 'password'}
              value={confirmPassword}
              onChange={(e) => {
                setConfirmPassword(e.target.value);
                if (error) setError(null);
              }}
              required
              disabled={isLoading}
              aria-invalid={Boolean(error)}
              aria-describedby={error ? 'initial-password-error' : undefined}
              placeholder="••••••••••••"
              className="w-full px-3.5 py-2.5 pr-10 bg-white border border-gray-200 rounded-lg text-sm text-gray-900 placeholder:text-gray-400 focus:outline-none focus:border-[#E32032] focus:ring-2 focus:ring-red-100 transition"
            />
            <button
              type="button"
              onClick={() => setShowConfirmPassword(!showConfirmPassword)}
              aria-label={showConfirmPassword ? 'Hide confirm password' : 'Show confirm password'}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-600 p-0.5"
            >
              {showConfirmPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
            </button>
          </div>
        </div>

        {/* Dynamic Checklist */}
        <PasswordRequirementChecklist
          password={newPassword}
          confirmPassword={confirmPassword}
          showMatchCheck={true}
        />

        {/* Submit Button */}
        <button
          type="submit"
          disabled={!isFormValid || isLoading}
          className="w-full py-2.5 sm:py-3 px-4 bg-[#E32032] hover:bg-[#C91A2A] text-white text-xs sm:text-sm font-semibold rounded-lg shadow-xs transition duration-150 disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2"
        >
          {isLoading ? (
            <>
              <Loader2 className="w-4 h-4 animate-spin" />
              <span>Updating password...</span>
            </>
          ) : (
            <span>Set password and continue</span>
          )}
        </button>
      </form>

      {/* Footer Notes */}
      <div className="mt-6 text-center">
        <p className="text-[11px] sm:text-xs text-gray-400">
          Next, you can set up two-factor authentication.
        </p>

        <div className="mt-6 pt-4 flex items-center justify-center gap-1.5 text-[11px] text-gray-400 font-medium">
          <span>by</span>
          <img
            src={BRAND_ASSETS.powertechFullLogo}
            alt="PowerTech Energy"
            className="h-3.5 w-auto object-contain opacity-80"
          />
        </div>
      </div>
    </div>
  );
};

