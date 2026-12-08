import hashlib
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from .models import EmailOTP
from .serializers import (
    ForgotPasswordSerializer,
    LogoutSerializer,
    OTPVerificationSerializer,
    ResendOTPSerializer,
    ResetPasswordSerializer,
    UserDetailSerializer,
    UserLoginSerializer,
    UserRegistrationSerializer,
)
from .services.otp_service import (
    OTPServiceError,
    complete_password_reset,
    get_client_ip,
    issue_otp,
    mask_email,
    verify_password_reset_otp,
    verify_registration_otp,
)

User = get_user_model()


def get_tokens_for_user(user):
    """Generate SimpleJWT access and refresh tokens for verified, active user."""
    refresh = RefreshToken.for_user(user)
    return {
        'refresh': str(refresh),
        'access': str(refresh.access_token),
    }


def _check_synthetic_cooldown(purpose: str, email: str) -> None:
    """
    Applies the same cooldown window for non-existent/ineligible emails so callers
    cannot enumerate accounts by comparing 200 vs 429 cooldown timing/responses.
    """
    cooldown_seconds = int(getattr(settings, 'OTP_RESEND_COOLDOWN_SECONDS', 60))
    email_digest = hashlib.sha256(email.encode('utf-8')).hexdigest()
    cache_key = f"worthiq_otp_cooldown:{purpose}:{email_digest}"
    if cache.get(cache_key):
        raise OTPServiceError(
            f"Please wait {cooldown_seconds} seconds before requesting another verification code.",
            code='cooldown_active',
            http_status=429,
            extra={'retry_after_seconds': cooldown_seconds},
        )
    cache.set(cache_key, True, timeout=cooldown_seconds)


class RegisterView(APIView):
    """
    POST /api/auth/register/
    Creates an inactive, unverified account and dispatches a 6-digit OTP via Brevo.
    Does NOT issue JWT authentication tokens before email verification succeeds.
    Preserves pending unverified accounts if email delivery fails so users can retry
    or request a new OTP without duplicate-account deadlocks.
    """

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'otp_request'

    def post(self, request):
        serializer = UserRegistrationSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        full_name = serializer.validated_data['full_name']
        password = serializer.validated_data['password']
        client_ip = get_client_ip(request)
        now = timezone.now()

        with transaction.atomic():
            existing_user = User.objects.select_for_update().filter(email__iexact=email).first()
            if existing_user is not None:
                if existing_user.is_email_verified:
                    return Response(
                        {'email': ['An account with this email already exists.']},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                has_active_otp = EmailOTP.objects.filter(
                    user=existing_user,
                    purpose=EmailOTP.PURPOSE_REGISTRATION,
                    is_used=False,
                    expires_at__gt=now,
                ).exists()
                if has_active_otp:
                    return Response(
                        {
                            'email': [
                                'An account with this email already exists and is awaiting verification. '
                                'Please verify your email or request a new code.'
                            ],
                            'code': 'pending_verification_exists',
                            'requires_verification': True,
                            'verification_required': True,
                            'email_masked': mask_email(existing_user.email),
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                # Safe recovery for an unverified pending user whose prior OTP failed or expired
                existing_user.full_name = full_name
                existing_user.set_password(password)
                existing_user.is_active = False
                existing_user.is_email_verified = False
                existing_user.save(update_fields=['full_name', 'password', 'is_active', 'is_email_verified'])
                user = existing_user
            else:
                user = serializer.save()

        # Dispatch OTP email OUTSIDE database transaction so pending account persists safely
        try:
            issue_otp(
                user=user,
                purpose=EmailOTP.PURPOSE_REGISTRATION,
                client_ip=client_ip,
                enforce_cooldown=False,
            )
        except OTPServiceError as exc:
            payload = {
                'success': False,
                'detail': exc.message,
                'code': exc.code,
                'requires_verification': True,
                'verification_required': True,
                'can_retry': True,
                'email': mask_email(user.email),
                **exc.extra,
            }
            return Response(payload, status=exc.http_status)

        return Response(
            {
                'success': True,
                'message': 'Verification code sent successfully.',
                'requires_verification': True,
                'verification_required': True,
                'email': mask_email(user.email),
                'expires_in_minutes': int(getattr(settings, 'OTP_EXPIRY_MINUTES', 5)),
                'cooldown_seconds': int(getattr(settings, 'OTP_RESEND_COOLDOWN_SECONDS', 60)),
            },
            status=status.HTTP_201_CREATED,
        )


class VerifyOTPView(APIView):
    """
    POST /api/auth/verify-otp/
    Verifies a 6-digit registration OTP, activates the user account, and marks email verified.
    """

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'otp_verify'

    def post(self, request):
        serializer = OTPVerificationSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        otp_code = serializer.validated_data['otp']

        try:
            user = verify_registration_otp(email=email, otp_code=otp_code)
        except OTPServiceError as exc:
            payload = {'detail': exc.message, 'code': exc.code, **exc.extra}
            return Response(payload, status=exc.http_status)

        return Response(
            {
                'message': 'Email verified successfully. You can now sign in to your account.',
                'verified': True,
                'email': mask_email(user.email),
            },
            status=status.HTTP_200_OK,
        )


class ResendOTPView(APIView):
    """
    POST /api/auth/resend-otp/
    Re-issues a fresh 6-digit OTP subject to cooldown and hourly rate limits.
    """

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'otp_request'

    def post(self, request):
        serializer = ResendOTPSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        purpose = serializer.validated_data.get('purpose', EmailOTP.PURPOSE_REGISTRATION)
        client_ip = get_client_ip(request)
        cooldown_seconds = int(getattr(settings, 'OTP_RESEND_COOLDOWN_SECONDS', 60))

        user = User.objects.filter(email__iexact=email).first()
        eligible = (
            user is not None
            and (
                (purpose == EmailOTP.PURPOSE_REGISTRATION and not user.is_email_verified)
                or (purpose == EmailOTP.PURPOSE_PASSWORD_RESET and user.is_active and user.is_email_verified)
            )
        )

        try:
            if eligible:
                issue_otp(
                    user=user,
                    purpose=purpose,
                    client_ip=client_ip,
                    enforce_cooldown=True,
                )
            else:
                _check_synthetic_cooldown(purpose, email)
        except OTPServiceError as exc:
            payload = {'detail': exc.message, 'code': exc.code, **exc.extra}
            return Response(payload, status=exc.http_status)

        return Response(
            {
                'message': 'If an eligible verification request exists for this email, a new 6-digit code has been sent.',
                'cooldown_seconds': cooldown_seconds,
                'expires_in_minutes': int(getattr(settings, 'OTP_EXPIRY_MINUTES', 5)),
            },
            status=status.HTTP_200_OK,
        )


class LoginView(APIView):
    """
    POST /api/auth/login/
    Authenticates verified, active users and returns SimpleJWT tokens.
    Unverified accounts are rejected without issuing JWT tokens.
    """

    permission_classes = [AllowAny]

    def post(self, request):
        serializer = UserLoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        unverified_user = serializer.validated_data.get('unverified_user')
        if unverified_user is not None:
            return Response(
                {
                    'detail': 'Please verify your email address before signing in. Enter the 6-digit code sent to your email or request a new one.',
                    'code': 'email_not_verified',
                    'verification_required': True,
                    'email': mask_email(unverified_user.email),
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        user = serializer.validated_data['user']
        tokens = get_tokens_for_user(user)
        user_data = UserDetailSerializer(user).data
        return Response(
            {
                'message': 'Logged in successfully.',
                'user': user_data,
                'tokens': tokens,
            },
            status=status.HTTP_200_OK,
        )


class ForgotPasswordView(APIView):
    """
    POST /api/auth/forgot-password/
    Initiates a password reset OTP without revealing account existence.
    """

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'otp_request'

    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        client_ip = get_client_ip(request)
        cooldown_seconds = int(getattr(settings, 'OTP_RESEND_COOLDOWN_SECONDS', 60))

        user = User.objects.filter(email__iexact=email, is_active=True, is_email_verified=True).first()
        try:
            if user is not None:
                issue_otp(
                    user=user,
                    purpose=EmailOTP.PURPOSE_PASSWORD_RESET,
                    client_ip=client_ip,
                    enforce_cooldown=True,
                )
            else:
                _check_synthetic_cooldown(EmailOTP.PURPOSE_PASSWORD_RESET, email)
        except OTPServiceError as exc:
            payload = {'detail': exc.message, 'code': exc.code, **exc.extra}
            return Response(payload, status=exc.http_status)

        return Response(
            {
                'message': 'If an eligible account exists for this email, a password reset code has been sent.',
                'cooldown_seconds': cooldown_seconds,
                'expires_in_minutes': int(getattr(settings, 'OTP_EXPIRY_MINUTES', 5)),
            },
            status=status.HTTP_200_OK,
        )


class VerifyResetOTPView(APIView):
    """
    POST /api/auth/verify-reset-otp/
    Verifies a PASSWORD_RESET OTP and returns a short-lived, single-use reset_token.
    Does NOT issue JWT authentication tokens.
    """

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'otp_verify'

    def post(self, request):
        serializer = OTPVerificationSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        otp_code = serializer.validated_data['otp']

        try:
            reset_token = verify_password_reset_otp(email=email, otp_code=otp_code)
        except OTPServiceError as exc:
            payload = {'detail': exc.message, 'code': exc.code, **exc.extra}
            return Response(payload, status=exc.http_status)

        return Response(
            {
                'message': 'Verification code confirmed. You may now set a new password.',
                'verified': True,
                'reset_token': reset_token,
            },
            status=status.HTTP_200_OK,
        )


class ResetPasswordView(APIView):
    """
    POST /api/auth/reset-password/
    Completes password reset using the single-use reset_token and blacklists active tokens.
    """

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'otp_verify'

    def post(self, request):
        serializer = ResetPasswordSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        reset_token = serializer.validated_data['reset_token']
        new_password = serializer.validated_data['new_password']

        try:
            complete_password_reset(
                email=email,
                reset_token=reset_token,
                new_password=new_password,
            )
        except OTPServiceError as exc:
            payload = {'detail': exc.message, 'code': exc.code, **exc.extra}
            return Response(payload, status=exc.http_status)

        return Response(
            {
                'message': 'Password reset successful. Please sign in with your new password.',
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response({'message': 'Logged out successfully.'}, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class CurrentUserView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        serializer = UserDetailSerializer(request.user)
        return Response(serializer.data, status=status.HTTP_200_OK)
