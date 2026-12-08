import React, { useState, useEffect } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { authService } from '../services/authService';
import { useToast } from '../context/ToastContext';
import { Logo } from '../components/common/Logo';
import { Button } from '../components/ui/Button';
import { Input } from '../components/ui/Input';
import { OtpInput } from '../components/ui/OtpInput';
import { Mail, ShieldCheck, AlertCircle, RefreshCw, ArrowLeft } from 'lucide-react';

const maskEmailFallback = (email) => {
  if (!email || !email.includes('@')) return email || '';
  const [local, domain] = email.split('@');
  if (local.length <= 2) return `${local[0]}*@${domain}`;
  return `${local[0]}${'*'.repeat(Math.min(5, local.length - 2))}${local[local.length - 1]}@${domain}`;
};

const extractApiError = (err, fallbackMsg) => {
  if (!err.response) {
    return 'Cannot connect to WorthIQ backend server. Please verify the service is active.';
  }
  const data = err.response.data;
  if (!data) return fallbackMsg;
  if (typeof data === 'string') return data;
  if (data.detail) return data.detail;
  if (data.otp) return Array.isArray(data.otp) ? data.otp.join(' ') : data.otp;
  if (data.email) return Array.isArray(data.email) ? data.email.join(' ') : data.email;
  if (data.non_field_errors) return data.non_field_errors.join(' ');
  return fallbackMsg;
};

export const VerifyOtpPage = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const toast = useToast();

  const stateEmail = location.state?.email || '';
  const stateMasked = location.state?.maskedEmail || '';
  const initialCooldown = Number(location.state?.cooldownSeconds ?? 60);
  const expiresInMinutes = Number(location.state?.expiresInMinutes ?? 5);

  const [email, setEmail] = useState(stateEmail);
  const [otp, setOtp] = useState('');
  const [serverError, setServerError] = useState('');
  const [feedbackMsg, setFeedbackMsg] = useState('');
  const [isVerifying, setIsVerifying] = useState(false);
  const [isResending, setIsResending] = useState(false);
  const [cooldown, setCooldown] = useState(stateEmail ? initialCooldown : 0);

  useEffect(() => {
    setServerError('');
    setFeedbackMsg('');
  }, []);

  useEffect(() => {
    if (cooldown <= 0) return undefined;
    const timer = setInterval(() => {
      setCooldown((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => clearInterval(timer);
  }, [cooldown]);

  const handleVerify = async (e) => {
    e.preventDefault();
    const cleanEmail = email.trim().toLowerCase();

    if (!cleanEmail || !/\S+@\S+\.\S+/.test(cleanEmail)) {
      setServerError('Please enter your registered email address.');
      return;
    }
    if (!/^\d{6}$/.test(otp)) {
      setServerError('Please enter the complete 6-digit verification code.');
      return;
    }

    setIsVerifying(true);
    setServerError('');
    setFeedbackMsg('');

    try {
      const resp = await authService.verifyOtp({ email: cleanEmail, otp });
      toast.success(resp.message || 'Email verified successfully! You can now sign in.');
      navigate('/login', {
        replace: true,
        state: { verifiedEmail: cleanEmail, justVerified: true },
      });
    } catch (err) {
      const msg = extractApiError(err, 'Verification failed. Please check the code and try again.');
      setServerError(msg);
      toast.error(msg);
    } finally {
      setIsVerifying(false);
    }
  };

  const handleResend = async () => {
    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail || !/\S+@\S+\.\S+/.test(cleanEmail)) {
      setServerError('Please enter a valid email address before requesting a new code.');
      return;
    }
    if (cooldown > 0 || isResending) return;

    setIsResending(true);
    setServerError('');
    setFeedbackMsg('');

    try {
      const resp = await authService.resendOtp({ email: cleanEmail, purpose: 'REGISTRATION' });
      const nextCooldown = Number(resp.cooldown_seconds ?? 60);
      setCooldown(nextCooldown);
      setOtp('');
      const okMsg = 'A new 6-digit verification code has been sent to your email.';
      setFeedbackMsg(okMsg);
      toast.success(okMsg);
    } catch (err) {
      const retryAfter = err.response?.data?.retry_after_seconds;
      if (retryAfter) {
        setCooldown(Number(retryAfter));
      }
      const msg = extractApiError(err, 'Unable to resend verification code. Please try again later.');
      setServerError(msg);
      toast.error(msg);
    } finally {
      setIsResending(false);
    }
  };

  const displayedEmail = stateMasked || (stateEmail ? maskEmailFallback(stateEmail) : '');

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col justify-center py-12 sm:px-6 lg:px-8 antialiased">
      <div className="sm:mx-auto sm:w-full sm:max-w-md text-center px-4">
        <Logo size="lg" to="/" />
        <div className="mt-5 mx-auto w-12 h-12 rounded-2xl bg-indigo-50 border border-indigo-100 flex items-center justify-center text-indigo-600">
          <ShieldCheck className="w-6 h-6" />
        </div>
        <h2 className="mt-4 text-2xl font-extrabold text-slate-900 tracking-tight">
          Verify your email
        </h2>
        <p className="mt-2 text-xs text-slate-600 leading-relaxed">
          {displayedEmail ? (
            <>
              We sent a 6-digit verification code to{' '}
              <span className="font-semibold text-slate-900">{displayedEmail}</span>. Enter it below within{' '}
              {expiresInMinutes} minutes to activate your account.
            </>
          ) : (
            'Enter your email address and the 6-digit verification code sent to your inbox.'
          )}
        </p>
      </div>

      <div className="mt-8 sm:mx-auto sm:w-full sm:max-w-md px-4 sm:px-0">
        <div className="bg-white py-8 px-6 sm:px-10 shadow-sm border border-slate-200/90 rounded-2xl">
          {serverError && (
            <div className="mb-5 p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs flex items-start gap-2.5">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-rose-500" />
              <span>{serverError}</span>
            </div>
          )}

          {feedbackMsg && (
            <div className="mb-5 p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-700 text-xs flex items-start gap-2.5">
              <ShieldCheck className="w-4 h-4 shrink-0 mt-0.5 text-emerald-600" />
              <span>{feedbackMsg}</span>
            </div>
          )}

          <form className="space-y-5" onSubmit={handleVerify} noValidate>
            {!stateEmail && (
              <Input
                label="Email Address"
                name="email"
                type="email"
                placeholder="you@example.com"
                icon={Mail}
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  setServerError('');
                }}
                required
              />
            )}

            <div>
              <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-2.5">
                6-Digit Verification Code <span className="text-rose-500">*</span>
              </label>
              <OtpInput
                value={otp}
                onChange={(val) => {
                  setOtp(val);
                  if (serverError) setServerError('');
                }}
                disabled={isVerifying}
                error={Boolean(serverError)}
              />
              <p className="mt-2 text-[11px] text-slate-500">
                Tip: You can paste all 6 digits directly from your email.
              </p>
            </div>

            <Button
              type="submit"
              variant="primary"
              size="md"
              className="w-full"
              isLoading={isVerifying}
              disabled={otp.length !== 6}
            >
              Verify Email
            </Button>
          </form>

          <div className="mt-6 pt-5 border-t border-slate-100 flex flex-col items-center gap-3">
            <div className="text-xs text-slate-600 flex items-center gap-2">
              <span>Didn&apos;t receive the code?</span>
              <button
                type="button"
                onClick={handleResend}
                disabled={cooldown > 0 || isResending}
                className="inline-flex items-center gap-1 font-semibold text-indigo-600 hover:text-indigo-700 disabled:text-slate-400 disabled:cursor-not-allowed cursor-pointer"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${isResending ? 'animate-spin' : ''}`} />
                {cooldown > 0 ? `Resend in ${cooldown}s` : 'Resend OTP'}
              </button>
            </div>

            <div className="flex items-center justify-center gap-4 text-xs text-slate-500">
              <Link
                to="/register"
                className="inline-flex items-center gap-1 font-medium hover:text-slate-800"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                Back to registration
              </Link>
              <span>•</span>
              <Link to="/login" className="font-medium text-indigo-600 hover:text-indigo-700">
                Sign in
              </Link>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default VerifyOtpPage;
