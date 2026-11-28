import React, { useState } from 'react';
import { Lock, Loader2, AlertCircle } from 'lucide-react';
import { OtpCodeInput } from './OtpCodeInput';
import { BRAND_ASSETS } from '../../config/brandConfig';

interface EnterTwoFactorCodeViewProps {
  onSubmit: (code: string, trustDevice: boolean) => Promise<void>;
  onBackToSignIn: () => void;
  isLoading: boolean;
}

export const EnterTwoFactorCodeView: React.FC<EnterTwoFactorCodeViewProps> = ({
  onSubmit,
  onBackToSignIn,
  isLoading,
}) => {
  const [code, setCode] = useState<string>('');
  const [trustDevice, setTrustDevice] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (code.length !== 6) {
      setError('Please enter the 6-digit code from your authenticator app.');
      return;
    }

    setError(null);
    try {
      await onSubmit(code, trustDevice);
    } catch (err: any) {
      setError(err.message || 'Invalid verification code. Please check your app and try again.');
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
        <h1 className="text-xl font-bold text-gray-900 tracking-tight">Enter verification code</h1>
        <p className="text-xs text-gray-500 mt-1.5 leading-relaxed max-w-xs mx-auto">
          Open your authenticator app and enter the 6-digit code for Foodie.
        </p>
      </div>

      {/* Error Alert */}
      {error && (
        <div
          id="two-factor-login-error"
          role="alert"
          className="mb-4 p-3 bg-red-50 border border-red-200 rounded-lg flex items-start gap-2.5 text-xs text-red-700"
        >
          <AlertCircle className="w-4 h-4 shrink-0 text-red-600 mt-0.5" />
          <span className="leading-relaxed">{error}</span>
        </div>
      )}

      {/* Verification Form */}
      <form onSubmit={handleSubmit} className="space-y-4">
        <OtpCodeInput
          value={code}
          onChange={(val) => {
            setCode(val);
            if (error) setError(null);
          }}
          disabled={isLoading}
          isInvalid={Boolean(error)}
          ariaDescribedBy={error ? 'two-factor-login-error' : undefined}
        />

        {/* Trust Device Checkbox */}
        <label className="flex items-center gap-2.5 pt-1 text-xs text-gray-600 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={trustDevice}
            onChange={(e) => setTrustDevice(e.target.checked)}
            disabled={isLoading}
            className="w-4 h-4 rounded border-gray-300 text-[#E32032] focus:ring-red-200 accent-[#E32032]"
          />
          <span>Trust this device for 30 days</span>
        </label>

        {/* Submit Button */}
        <button
          type="submit"
          disabled={code.length !== 6 || isLoading}
          className="w-full py-2.5 sm:py-3 px-4 bg-[#E32032] hover:bg-[#C91A2A] text-white text-xs sm:text-sm font-semibold rounded-lg shadow-xs transition duration-150 disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2 mt-4"
        >
          {isLoading ? (
            <>
              <Loader2 className="w-4 h-4 animate-spin" />
              <span>Verifying code...</span>
            </>
          ) : (
            <span>Verify</span>
          )}
        </button>
      </form>

      {/* Lost Access & Back to Sign In */}
      <div className="mt-6 text-center">
        <p className="text-[11px] sm:text-xs text-gray-500">
          Lost access to your app? Contact your Site Admin.{' '}
          <button
            type="button"
            onClick={onBackToSignIn}
            className="text-[#E32032] font-semibold hover:underline inline"
          >
            Back to sign in
          </button>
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

