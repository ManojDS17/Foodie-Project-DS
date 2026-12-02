import React, { useState, useEffect } from 'react';
import { Lock, Loader2, AlertCircle, Copy, Check } from 'lucide-react';
import { OtpCodeInput } from './OtpCodeInput';
import { authApi } from '../../services/api';
import { BRAND_ASSETS } from '../../config/brandConfig';

interface SetupTwoFactorViewProps {
  onSuccess: () => void;
}

export const SetupTwoFactorView: React.FC<SetupTwoFactorViewProps> = ({
  onSuccess,
}) => {
  const [qrCode, setQrCode] = useState<string>('');
  const [secretKey, setSecretKey] = useState<string>('');
  const [code, setCode] = useState<string>('');
  const [isLoadingSetup, setIsLoadingSetup] = useState<boolean>(true);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState<boolean>(false);

  useEffect(() => {
    let isMounted = true;
    authApi.get2FASetup()
      .then((res) => {
        if (isMounted) {
          setQrCode(res.qr_code);
          setSecretKey(res.secret_key);
        }
      })
      .catch((err) => {
        if (isMounted) {
          setError(err.message || 'Failed to load 2FA setup. Please try again.');
        }
      })
      .finally(() => {
        if (isMounted) {
          setIsLoadingSetup(false);
        }
      });

    return () => {
      isMounted = false;
    };
  }, []);

  const handleCopyKey = () => {
    if (!secretKey) return;
    navigator.clipboard.writeText(secretKey.replace(/\s+/g, ''));
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    if (code.length !== 6) {
      setError('Please enter the full 6-digit code shown in your authenticator app.');
      return;
    }

    setIsSubmitting(true);
    setError(null);

    try {
      const res = await authApi.verify2FASetup(code);
      if (res.device_trust_token) {
        try {
          localStorage.setItem('foodie:device_trust_token', res.device_trust_token);
        } catch {
          // Ignore storage errors in restricted browser contexts.
        }
      }
      onSuccess();
    } catch (err: any) {
      setError(err.message || 'Invalid verification code. Please check your authenticator app.');
    } finally {
      setIsSubmitting(false);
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
      <div className="text-center mb-5">
        <h1 className="text-xl font-bold text-gray-900 tracking-tight">Set up two-factor authentication</h1>
        <p className="text-xs text-gray-500 mt-1.5 leading-relaxed max-w-xs mx-auto">
          Add an extra layer of security to your account. You'll enter a code from your authenticator app each time you sign in.
        </p>
      </div>

      {/* Error Alert */}
      {error && (
        <div
          id="two-factor-setup-error"
          role="alert"
          className="mb-4 p-3 bg-red-50 border border-red-200 rounded-lg flex items-start gap-2.5 text-xs text-red-700"
        >
          <AlertCircle className="w-4 h-4 shrink-0 text-red-600 mt-0.5" />
          <span className="leading-relaxed">{error}</span>
        </div>
      )}

      {/* QR Code & Steps Box */}
      <div className="bg-white border border-gray-200 rounded-xl p-3.5 sm:p-4 mb-3 shadow-2xs">
        {isLoadingSetup ? (
          <div className="flex flex-col items-center justify-center py-8 text-gray-400 gap-2">
            <Loader2 className="w-6 h-6 animate-spin text-[#E32032]" />
            <span className="text-xs">Generating secure authenticator key...</span>
          </div>
        ) : (
          <div className="flex flex-col sm:flex-row items-center gap-4">
            {/* QR Code */}
            <div className="shrink-0 p-1.5 bg-white border border-gray-100 rounded-lg shadow-2xs">
              {qrCode ? (
                <img
                  src={qrCode}
                  alt="2FA QR Code"
                  className="w-28 h-28 object-contain rounded"
                />
              ) : (
                <div className="w-28 h-28 bg-gray-50 flex items-center justify-center text-xs text-gray-400">
                  QR unavailable
                </div>
              )}
            </div>

            {/* Numbered Steps */}
            <div className="space-y-2 text-[11px] sm:text-xs text-gray-600 leading-snug">
              <div className="flex items-start gap-2">
                <span className="font-semibold text-gray-900 shrink-0">1.</span>
                <span>Open an authenticator app such as Google Authenticator or Microsoft Authenticator.</span>
              </div>
              <div className="flex items-start gap-2">
                <span className="font-semibold text-gray-900 shrink-0">2.</span>
                <span>Scan this QR code.</span>
              </div>
              <div className="flex items-start gap-2">
                <span className="font-semibold text-gray-900 shrink-0">3.</span>
                <span>Enter the 6-digit code the app shows.</span>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Manual Key Fallback */}
      {secretKey && (
        <div className="text-center mb-4">
          <p className="text-[11px] sm:text-xs text-gray-500 inline-flex items-center justify-center flex-wrap gap-1">
            <span>Can't scan? Enter this key:</span>
            <span className="font-mono font-bold text-gray-900 tracking-wide select-all">
              {secretKey}
            </span>
            <button
              type="button"
              onClick={handleCopyKey}
              title="Copy key"
              className="ml-1 p-1 text-gray-400 hover:text-gray-700 transition"
            >
              {copied ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
            </button>
          </p>
        </div>
      )}

      {/* Verification Form */}
      <form onSubmit={handleVerify} className="space-y-4">
        <OtpCodeInput
          value={code}
          onChange={(val) => {
            setCode(val);
            if (error) setError(null);
          }}
          disabled={isLoadingSetup || isSubmitting}
          isInvalid={Boolean(error)}
          ariaDescribedBy={error ? 'two-factor-setup-error' : undefined}
        />

        <div className="pt-2">
          {/* Primary Submit Button */}
          <button
            type="submit"
            disabled={code.length !== 6 || isSubmitting || isLoadingSetup}
            className="w-full py-2.5 sm:py-3 px-4 bg-[#E32032] hover:bg-[#C91A2A] text-white text-xs sm:text-sm font-semibold rounded-lg shadow-xs transition duration-150 disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2"
          >
            {isSubmitting ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                <span>Verifying code...</span>
              </>
            ) : (
              <span>Verify and turn on</span>
            )}
          </button>
        </div>
      </form>

      {/* Footer Notes */}
      <div className="mt-5 text-center">
        <div className="mt-5 pt-3 flex items-center justify-center gap-1.5 text-[11px] text-gray-400 font-medium">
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

