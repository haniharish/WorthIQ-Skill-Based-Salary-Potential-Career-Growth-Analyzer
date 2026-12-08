import React, { useRef, useEffect } from 'react';

export const OtpInput = ({
  length = 6,
  value = '',
  onChange,
  disabled = false,
  error = false,
  autoFocus = true,
}) => {
  const inputRefs = useRef([]);

  const digits = Array.from({ length }, (_, idx) => value[idx] || '');

  useEffect(() => {
    if (autoFocus && inputRefs.current[0]) {
      inputRefs.current[0].focus();
    }
  }, [autoFocus]);

  const updateValue = (nextDigits) => {
    onChange(nextDigits.join('').slice(0, length));
  };

  const handleChange = (index, e) => {
    const raw = e.target.value.replace(/\D/g, '');
    if (!raw) {
      const next = [...digits];
      next[index] = '';
      updateValue(next);
      return;
    }

    // Handle multi-digit autofill / paste into single cell
    if (raw.length > 1) {
      const next = [...digits];
      for (let i = 0; i < raw.length && index + i < length; i += 1) {
        next[index + i] = raw[i];
      }
      updateValue(next);
      const focusIdx = Math.min(length - 1, index + raw.length);
      inputRefs.current[focusIdx]?.focus();
      return;
    }

    const next = [...digits];
    next[index] = raw[0];
    updateValue(next);

    if (index < length - 1) {
      inputRefs.current[index + 1]?.focus();
    }
  };

  const handleKeyDown = (index, e) => {
    if (e.key === 'Backspace') {
      if (digits[index]) {
        const next = [...digits];
        next[index] = '';
        updateValue(next);
      } else if (index > 0) {
        const next = [...digits];
        next[index - 1] = '';
        updateValue(next);
        inputRefs.current[index - 1]?.focus();
      }
    } else if (e.key === 'ArrowLeft' && index > 0) {
      e.preventDefault();
      inputRefs.current[index - 1]?.focus();
    } else if (e.key === 'ArrowRight' && index < length - 1) {
      e.preventDefault();
      inputRefs.current[index + 1]?.focus();
    }
  };

  const handlePaste = (e) => {
    e.preventDefault();
    const pasted = (e.clipboardData?.getData('text') || '').replace(/\D/g, '').slice(0, length);
    if (!pasted) return;
    const next = Array.from({ length }, (_, idx) => pasted[idx] || '');
    updateValue(next);
    const focusIdx = Math.min(length - 1, pasted.length - 1);
    inputRefs.current[Math.max(0, focusIdx)]?.focus();
  };

  return (
    <div className="flex items-center justify-between gap-2 sm:gap-3" onPaste={handlePaste}>
      {digits.map((digit, index) => (
        <input
          key={index}
          ref={(el) => {
            inputRefs.current[index] = el;
          }}
          type="text"
          inputMode="numeric"
          pattern="[0-9]*"
          maxLength={length}
          autoComplete={index === 0 ? 'one-time-code' : 'off'}
          aria-label={`Verification digit ${index + 1}`}
          value={digit}
          disabled={disabled}
          onChange={(e) => handleChange(index, e)}
          onKeyDown={(e) => handleKeyDown(index, e)}
          onFocus={(e) => e.target.select()}
          className={`
            w-11 h-12 sm:w-12 sm:h-13 text-center text-lg font-bold text-slate-900 bg-white
            rounded-xl border transition-all duration-150 outline-none shadow-xs
            ${error
              ? 'border-rose-300 focus:border-rose-500 focus:ring-3 focus:ring-rose-500/10'
              : 'border-slate-300 hover:border-slate-400 focus:border-indigo-600 focus:ring-3 focus:ring-indigo-600/15'
            }
            disabled:bg-slate-50 disabled:text-slate-400 disabled:cursor-not-allowed
          `}
        />
      ))}
    </div>
  );
};

export default OtpInput;
