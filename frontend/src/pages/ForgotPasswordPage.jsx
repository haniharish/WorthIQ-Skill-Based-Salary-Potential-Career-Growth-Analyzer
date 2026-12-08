import React, { useState, useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { authService } from '../services/authService';
import { useToast } from '../context/ToastContext';
import { Logo } from '../components/common/Logo';
import { Button } from '../components/ui/Button';
import { Input } from '../components/ui/Input';
import { OtpInput } from '../components/ui/OtpInput';
import { Mail, Lock, KeyRound, AlertCircle, CheckCircle2, ArrowRight, ArrowLeft, RefreshCw } from 'lucide-react';

const extractError = (err, fallback) => {
  if (!err.response) {
    return 'Cannot connect to WorthIQ backend server. Please verify the service is active.';
  }
  const data = err.response.data;
  if (!data) return fallback;
  if (typeof data === 'string') return data;
  if (data.detail) return data.detail;
  if (data.new_password) return Array.isArray(data.new_password) ? data.new_password.join(' ') : data.new_password;
  if (data.confirm_password) return Array.isArray(data.confirm_password) ? data.confirm_password.join(' ') : data.confirm_password;
  if (data.otp) return Array.isArray(data.otp) ? data.otp.join(' ') : data.otp;
  if (data.email) return Array.isArray(data.email) ? data.email.join(' ') : data.email;
  return fallback;
};

export const ForgotPasswordPage = () => {
  const navigate = useNavigate();
  const toast = useToast();

  // Steps: 'request' -> 'verify' -> 'reset' -> 'success'
  const [step, setStep] = useState('request');
  const [email, setEmail] = useState('');
  const [otp, setOtp] = useState('');
  const [resetToken, setResetToken] = useState('');
  const [passwords, setPasswords] = useState({ new_password: '', confirm_password: '' });
  const [serverError, setServerError] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [isResending, setIsResending] = useState(false);
  const [cooldown, setCooldown] = useState(0);

  useEffect(() => {
    if (cooldown <= 0) return undefined;
    const timer = setInterval(() => {
      setCooldown((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => clearInterval(timer);
  }, [cooldown]);

  const handleRequestSubmit = async (e) => {
    e.preventDefault();
    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail || !/\S+@\S+\.\S+/.test(cleanEmail)) {
      setServerError('Please enter a valid email address.');
      return;
    }

    setIsLoading(true);
    setServerError('');

    try {
      const resp = await authService.forgotPassword({ email: cleanEmail });
      setEmail(cleanEmail);
      setCooldown(Number(resp.cooldown_seconds ?? 60));
      setStep('verify');
      toast.info('If your email is registered and verified, a reset code has been sent.');
    } catch (err) {
      const retryAfter = err.response?.data?.retry_after_seconds;
      if (retryAfter) setCooldown(Number(retryAfter));
      const msg = extractError(err, 'Unable to send password reset code right now.');
      setServerError(msg);
      toast.error(msg);
    } finally {
      setIsLoading(false);
    }
  };

  const handleVerifyOtp = async (e) => {
    e.preventDefault();
    if (!/^\d{6}$/.test(otp)) {
      setServerError('Please enter the 6-digit password reset code.');
      return;
    }

    setIsLoading(true);
    setServerError('');

    try {
      const resp = await authService.verifyResetOtp({ email, otp });
      setResetToken(resp.reset_token);
      setStep('reset');
      toast.success('Code verified. Please choose a new password.');
    } catch (err) {
      const msg = extractError(err, 'Invalid or expired verification code.');
      setServerError(msg);
      toast.error(msg);
    } finally {
      setIsLoading(false);
    }
  };

  const handleResendResetOtp = async () => {
    if (cooldown > 0 || isResending) return;
    setIsResending(true);
    setServerError('');

    try {
      const resp = await authService.resendOtp({ email, purpose: 'PASSWORD_RESET' });
      setCooldown(Number(resp.cooldown_seconds ?? 60));
      setOtp('');
      toast.success('If eligible, a new password reset code has been sent.');
    } catch (err) {
      const retryAfter = err.response?.data?.retry_after_seconds;
      if (retryAfter) setCooldown(Number(retryAfter));
      const msg = extractError(err, 'Please wait before requesting another code.');
      setServerError(msg);
      toast.error(msg);
    } finally {
      setIsResending(false);
    }
  };

  const handleResetPassword = async (e) => {
    e.preventDefault();
    if (!passwords.new_password || passwords.new_password.length < 6) {
      setServerError('Password must be at least 6 characters.');
      return;
    }
    if (passwords.new_password !== passwords.confirm_password) {
      setServerError('Passwords do not match.');
      return;
    }

    setIsLoading(true);
    setServerError('');

    try {
      const resp = await authService.resetPassword({
        email,
        reset_token: resetToken,
        new_password: passwords.new_password,
        confirm_password: passwords.confirm_password,
      });
      setStep('success');
      toast.success(resp.message || 'Password updated successfully.');
    } catch (err) {
      const msg = extractError(err, 'Failed to reset password. Please check password requirements.');
      setServerError(msg);
      toast.error(msg);
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col justify-center py-12 sm:px-6 lg:px-8 antialiased">
      <div className="sm:mx-auto sm:w-full sm:max-w-md text-center px-4">
        <Logo size="lg" to="/" />
        <div className="mt-5 mx-auto w-12 h-12 rounded-2xl bg-indigo-50 border border-indigo-100 flex items-center justify-center text-indigo-600">
          {step === 'success' ? <CheckCircle2 className="w-6 h-6 text-emerald-600" /> : <KeyRound className="w-6 h-6" />}
        </div>
        <h2 className="mt-4 text-2xl font-extrabold text-slate-900 tracking-tight">
          {step === 'request' && 'Reset your password'}
          {step === 'verify' && 'Enter verification code'}
          {step === 'reset' && 'Set a new password'}
          {step === 'success' && 'Password reset complete'}
        </h2>
        <p className="mt-2 text-xs text-slate-500">
          {step === 'request' && 'Enter your registered email address and we will send you a 6-digit code.'}
          {step === 'verify' && 'Check your email inbox for the 6-digit password reset code.'}
          {step === 'reset' && 'Create a strong password that you have not used previously.'}
          {step === 'success' && 'Your password has been updated and active sessions have been secured.'}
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

          {step === 'request' && (
            <form className="space-y-5" onSubmit={handleRequestSubmit} noValidate>
              <Input
                label="Registered Email Address"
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
                autoFocus
              />
              <Button
                type="submit"
                variant="primary"
                size="md"
                className="w-full"
                isLoading={isLoading}
                iconRight={ArrowRight}
              >
                Send Reset Code
              </Button>
            </form>
          )}

          {step === 'verify' && (
            <form className="space-y-5" onSubmit={handleVerifyOtp} noValidate>
              <div>
                <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-2.5">
                  6-Digit Reset Code <span className="text-rose-500">*</span>
                </label>
                <OtpInput
                  value={otp}
                  onChange={(val) => {
                    setOtp(val);
                    if (serverError) setServerError('');
                  }}
                  disabled={isLoading}
                  error={Boolean(serverError)}
                />
              </div>

              <Button
                type="submit"
                variant="primary"
                size="md"
                className="w-full"
                isLoading={isLoading}
                disabled={otp.length !== 6}
                iconRight={ArrowRight}
              >
                Verify Reset Code
              </Button>

              <div className="text-center pt-1">
                <button
                  type="button"
                  onClick={handleResendResetOtp}
                  disabled={cooldown > 0 || isResending}
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-600 hover:text-indigo-700 disabled:text-slate-400 disabled:cursor-not-allowed cursor-pointer"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${isResending ? 'animate-spin' : ''}`} />
                  {cooldown > 0 ? `Resend code in ${cooldown}s` : 'Resend code'}
                </button>
              </div>
            </form>
          )}

          {step === 'reset' && (
            <form className="space-y-4" onSubmit={handleResetPassword} noValidate>
              <Input
                label="New Password"
                name="new_password"
                type="password"
                placeholder="Minimum 6 characters"
                icon={Lock}
                value={passwords.new_password}
                onChange={(e) => {
                  setPasswords((prev) => ({ ...prev, new_password: e.target.value }));
                  setServerError('');
                }}
                required
                autoFocus
              />
              <Input
                label="Confirm New Password"
                name="confirm_password"
                type="password"
                placeholder="Re-enter your new password"
                icon={Lock}
                value={passwords.confirm_password}
                onChange={(e) => {
                  setPasswords((prev) => ({ ...prev, confirm_password: e.target.value }));
                  setServerError('');
                }}
                required
              />
              <Button
                type="submit"
                variant="primary"
                size="md"
                className="w-full mt-2"
                isLoading={isLoading}
                iconRight={ArrowRight}
              >
                Update Password
              </Button>
            </form>
          )}

          {step === 'success' && (
            <div className="text-center space-y-5">
              <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs leading-relaxed">
                Your password has been updated. Please sign in with your new credentials.
              </div>
              <Button
                type="button"
                variant="primary"
                size="md"
                className="w-full"
                onClick={() => navigate('/login', { replace: true, state: { verifiedEmail: email } })}
                iconRight={ArrowRight}
              >
                Continue to Sign In
              </Button>
            </div>
          )}

          {step !== 'success' && (
            <div className="mt-6 pt-5 border-t border-slate-100 text-center">
              <Link
                to="/login"
                className="inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-600 hover:text-indigo-700"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                Back to Sign In
              </Link>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default ForgotPasswordPage;
