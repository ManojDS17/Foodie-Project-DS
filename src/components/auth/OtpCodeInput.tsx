import React, { useRef, useEffect, useState } from 'react';

interface OtpCodeInputProps {
  value: string;
  onChange: (val: string) => void;
  disabled?: boolean;
  autoFocus?: boolean;
  isInvalid?: boolean;
  ariaDescribedBy?: string;
}

export const OtpCodeInput: React.FC<OtpCodeInputProps> = ({
  value,
  onChange,
  disabled = false,
  autoFocus = true,
  isInvalid = false,
  ariaDescribedBy,
}) => {
  const inputRefs = useRef<(HTMLInputElement | null)[]>([]);

  // Fixed 6-slot state preserving individual slot positions during middle-digit edits
  const [slots, setSlots] = useState<string[]>(() => {
    const arr = Array(6).fill('');
    for (let i = 0; i < Math.min(value.length, 6); i++) {
      arr[i] = value[i];
    }
    return arr;
  });

  // Sync external value updates (e.g. paste, reset) without collapsing empty middle slots
  useEffect(() => {
    setSlots((prev) => {
      if (prev.join('').trim() === value.trim()) return prev;
      const arr = Array(6).fill('');
      for (let i = 0; i < Math.min(value.length, 6); i++) {
        arr[i] = value[i];
      }
      return arr;
    });
  }, [value]);

  useEffect(() => {
    if (autoFocus && inputRefs.current[0]) {
      inputRefs.current[0].focus();
    }
  }, [autoFocus]);

  const handleInputChange = (index: number, e: React.ChangeEvent<HTMLInputElement>) => {
    const rawVal = e.target.value;
    const cleanDigits = rawVal.replace(/\D/g, '');

    const nextSlots = [...slots];
    if (!cleanDigits) {
      nextSlots[index] = '';
      setSlots(nextSlots);
      onChange(nextSlots.join('').trim());
      return;
    }

    if (cleanDigits.length > 1) {
      // Pasted content into input slot
      for (let j = 0; j < cleanDigits.length && index + j < 6; j++) {
        nextSlots[index + j] = cleanDigits[j];
      }
      setSlots(nextSlots);
      onChange(nextSlots.join('').trim());
      const nextIdx = Math.min(index + cleanDigits.length, 5);
      inputRefs.current[nextIdx]?.focus();
      return;
    }

    nextSlots[index] = cleanDigits;
    setSlots(nextSlots);
    onChange(nextSlots.join('').trim());

    if (index < 5) {
      inputRefs.current[index + 1]?.focus();
    }
  };

  const handleKeyDown = (index: number, e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Backspace') {
      if (!slots[index] && index > 0) {
        const nextSlots = [...slots];
        nextSlots[index - 1] = '';
        setSlots(nextSlots);
        onChange(nextSlots.join('').trim());
        inputRefs.current[index - 1]?.focus();
      } else {
        const nextSlots = [...slots];
        nextSlots[index] = '';
        setSlots(nextSlots);
        onChange(nextSlots.join('').trim());
      }
    } else if (e.key === 'ArrowLeft' && index > 0) {
      e.preventDefault();
      inputRefs.current[index - 1]?.focus();
    } else if (e.key === 'ArrowRight' && index < 5) {
      e.preventDefault();
      inputRefs.current[index + 1]?.focus();
    }
  };

  const handlePaste = (e: React.ClipboardEvent) => {
    e.preventDefault();
    const pasteData = e.clipboardData.getData('text').replace(/\D/g, '').slice(0, 6);
    if (pasteData) {
      const arr = Array(6).fill('');
      for (let i = 0; i < pasteData.length; i++) {
        arr[i] = pasteData[i];
      }
      setSlots(arr);
      onChange(pasteData);
      const targetIdx = Math.min(pasteData.length, 5);
      inputRefs.current[targetIdx]?.focus();
    }
  };

  return (
    <div className="w-full">
      <label className="block text-xs font-semibold text-gray-700 mb-2">
        6-digit code
      </label>
      <div
        role="group"
        aria-label="6-digit verification code"
        className="grid grid-cols-6 gap-2 sm:gap-2.5"
        onPaste={handlePaste}
      >
        {Array.from({ length: 6 }).map((_, i) => {
          const isFilled = Boolean(slots[i]);
          return (
            <input
              key={i}
              ref={(el) => { inputRefs.current[i] = el; }}
              type="text"
              inputMode="numeric"
              pattern="[0-9]*"
              maxLength={1}
              value={slots[i]}
              disabled={disabled}
              aria-label={`Digit ${i + 1} of 6`}
              aria-invalid={isInvalid}
              aria-describedby={ariaDescribedBy}
              onChange={(e) => handleInputChange(i, e)}
              onKeyDown={(e) => handleKeyDown(i, e)}
              className={`w-full aspect-square text-center text-lg sm:text-xl font-bold rounded-lg border transition-all duration-150 outline-none select-none ${
                isInvalid
                  ? 'border-red-400 bg-red-50 text-red-900 focus:border-red-500 focus:ring-2 focus:ring-red-100'
                  : isFilled
                  ? 'border-gray-300 bg-white text-gray-900 focus:border-[#E32032] focus:ring-2 focus:ring-red-100'
                  : 'border-gray-200 bg-white text-gray-900 focus:border-[#E32032] focus:ring-2 focus:ring-red-100'
              } disabled:bg-gray-100 disabled:cursor-not-allowed`}
            />
          );
        })}
      </div>
    </div>
  );
};

