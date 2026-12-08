"""
Reusable Cryptographic OTP & Password Reset Service for WorthIQ.
Handles generation, salted HMAC-SHA256 hashing, constant-time verification,
attempt limiting, resend cooldowns, rate limiting, and atomic state transitions.

External Brevo HTTP calls intentionally execute outside PostgreSQL database
transactions so slow network requests never hold DB locks and email failures leave
pending accounts cleanly recoverable.
"""

import hashlib
import hmac
import logging
import secrets
from datetime import timedelta
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken, BlacklistedToken

from apps.accounts.models import User, EmailOTP
from .brevo_service import (
    BrevoConfigurationError,
    BrevoDeliveryError,
    build_password_reset_otp_email,
    build_registration_otp_email,
    send_transactional_email,
)

logger = logging.getLogger('accounts.otp')


class OTPServiceError(Exception):
    """Structured domain exception for OTP workflow failures."""

    def __init__(self, message: str, code: str = 'otp_error', http_status: int = 400, extra: dict | None = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status
        self.extra = extra or {}


def generate_six_digit_otp() -> str:
    """
    Generates a cryptographically secure 6-digit numeric OTP supporting leading zeros.
    """
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_secret_value(raw_value: str) -> str:
    """
    Computes a salted HMAC-SHA256 digest keyed with Django SECRET_KEY.
    Format: '<salt_hex>$<hmac_hexdigest>'
    """
    salt = secrets.token_hex(16)
    key = settings.SECRET_KEY.encode('utf-8')
    msg = f"{salt}:{raw_value}".encode('utf-8')
    digest = hmac.new(key, msg, hashlib.sha256).hexdigest()
    return f"{salt}${digest}"


def verify_secret_value(raw_value: str, stored_hash: str) -> bool:
    """
    Constant-time verification against a stored '<salt_hex>$<hmac_hexdigest>' value.
    """
    if not raw_value or not stored_hash or '$' not in stored_hash:
        return False
    try:
        salt, expected_digest = stored_hash.split('$', 1)
    except ValueError:
        return False

    key = settings.SECRET_KEY.encode('utf-8')
    msg = f"{salt}:{raw_value}".encode('utf-8')
    computed_digest = hmac.new(key, msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(computed_digest, expected_digest)


def mask_email(email: str) -> str:
    """Masks local part of email address for safe UI feedback."""
    if not email or '@' not in email:
        return email or ''
    local, domain = email.split('@', 1)
    if len(local) <= 2:
        masked_local = local[0] + '*' * max(1, len(local) - 1)
    else:
        masked_local = local[0] + '*' * min(5, len(local) - 2) + local[-1]
    return f"{masked_local}@{domain}"


def get_client_ip(request) -> str | None:
    """Extracts client IP cleanly for rate-limit accounting."""
    if request is None:
        return None
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def _check_ip_rate_limit(client_ip: str | None) -> None:
    if not client_ip:
        return
    max_per_hour = int(getattr(settings, 'OTP_IP_MAX_REQUESTS_PER_HOUR', 20))
    one_hour_ago = timezone.now() - timedelta(hours=1)
    recent_ip_count = EmailOTP.objects.filter(
        requested_ip=client_ip,
        created_at__gte=one_hour_ago,
    ).count()
    if recent_ip_count >= max_per_hour:
        raise OTPServiceError(
            "Too many verification requests from this network. Please try again later.",
            code='ip_rate_limited',
            http_status=429,
        )


def _send_otp_email_for_purpose(user: User, purpose: str, otp_code: str, expiry_minutes: int) -> dict:
    if purpose == EmailOTP.PURPOSE_REGISTRATION:
        subject, html_body, text_body = build_registration_otp_email(otp_code, expiry_minutes)
    elif purpose == EmailOTP.PURPOSE_PASSWORD_RESET:
        subject, html_body, text_body = build_password_reset_otp_email(otp_code, expiry_minutes)
    else:
        raise OTPServiceError("Unsupported OTP purpose.", code='invalid_purpose', http_status=400)

    return send_transactional_email(
        recipient_email=user.email,
        recipient_name=user.full_name,
        subject=subject,
        html_content=html_body,
        text_content=text_body,
    )


def issue_otp(
    *,
    user: User,
    purpose: str,
    client_ip: str | None = None,
    enforce_cooldown: bool = True,
) -> EmailOTP:
    """
    Issues a new 6-digit OTP for `user` and `purpose`:
    1. Persists the new hashed OTP in a short atomic DB transaction.
    2. Dispatches via Brevo API OUTSIDE the DB transaction.
    3. On Brevo acceptance, invalidates older unused OTPs in an atomic DB update.
    4. On Brevo failure, removes the unsent OTP record cleanly so prior active OTPs
       and cooldown windows are not corrupted and the pending user can retry safely.
    """
    now = timezone.now()
    cooldown_seconds = int(getattr(settings, 'OTP_RESEND_COOLDOWN_SECONDS', 60))
    expiry_minutes = int(getattr(settings, 'OTP_EXPIRY_MINUTES', 5))
    max_attempts = int(getattr(settings, 'OTP_MAX_ATTEMPTS', 5))
    max_resends_per_hour = int(getattr(settings, 'OTP_MAX_RESENDS_PER_HOUR', 5))

    _check_ip_rate_limit(client_ip)

    one_hour_ago = now - timedelta(hours=1)
    recent_otps = EmailOTP.objects.filter(
        user=user,
        email=user.email.lower(),
        purpose=purpose,
        created_at__gte=one_hour_ago,
    ).order_by('-created_at')

    latest_otp = recent_otps.first()
    if enforce_cooldown and latest_otp is not None:
        elapsed = (now - latest_otp.created_at).total_seconds()
        if elapsed < cooldown_seconds:
            retry_after = max(1, int(cooldown_seconds - elapsed))
            raise OTPServiceError(
                f"Please wait {retry_after} seconds before requesting another verification code.",
                code='cooldown_active',
                http_status=429,
                extra={'retry_after_seconds': retry_after},
            )

    if recent_otps.count() >= max_resends_per_hour:
        raise OTPServiceError(
            "Maximum OTP requests reached for this hour. Please wait before trying again.",
            code='resend_limit_exceeded',
            http_status=429,
        )

    raw_otp = generate_six_digit_otp()
    otp_hash = hash_secret_value(raw_otp)
    next_resend_count = (latest_otp.resend_count + 1) if latest_otp else 1

    # Stage 1: Commit new OTP record in a fast local transaction
    with transaction.atomic():
        otp_record = EmailOTP.objects.create(
            user=user,
            email=user.email.lower(),
            purpose=purpose,
            otp_hash=otp_hash,
            expires_at=now + timedelta(minutes=expiry_minutes),
            max_attempts=max_attempts,
            resend_count=next_resend_count,
            requested_ip=client_ip,
        )

    # Stage 2: Execute external Brevo HTTP call outside DB transaction
    try:
        delivery_result = _send_otp_email_for_purpose(user, purpose, raw_otp, expiry_minutes)
        if not delivery_result or not delivery_result.get('accepted'):
            raise BrevoDeliveryError(
                "Email provider did not confirm acceptance of the verification email.",
                error_code='brevo_not_accepted',
                http_status=503,
            )
    except (BrevoConfigurationError, BrevoDeliveryError) as exc:
        # Clean up the unsent OTP record so prior active OTPs & retry flows stay intact
        EmailOTP.objects.filter(id=otp_record.id).delete()
        raise OTPServiceError(
            str(exc),
            code=exc.error_code,
            http_status=exc.http_status,
            extra={'retryable': True},
        ) from exc

    # Stage 3: Invalidate any older unused OTPs once Brevo accepted the replacement
    with transaction.atomic():
        EmailOTP.objects.filter(
            user=user,
            purpose=purpose,
            is_used=False,
        ).exclude(id=otp_record.id).update(is_used=True)

    logger.info("Issued %s OTP record #%s for user_id=%s.", purpose, otp_record.id, user.id)
    return otp_record


def _increment_otp_attempt(otp_id: int) -> tuple[int, int]:
    """
    Persists failed attempt counter outside the validation rollback boundary.
    Marks the OTP used if maximum attempts have now been reached.
    """
    with transaction.atomic():
        locked = EmailOTP.objects.select_for_update().get(id=otp_id)
        locked.attempt_count += 1
        if locked.attempt_count >= locked.max_attempts:
            locked.is_used = True
        locked.save(update_fields=['attempt_count', 'is_used'])
        return locked.attempt_count, locked.max_attempts


def verify_registration_otp(*, email: str, otp_code: str) -> User:
    """
    Atomically verifies a REGISTRATION OTP for `email`, activates the account,
    marks the email verified, and invalidates all outstanding registration OTPs.
    """
    normalized_email = email.strip().lower()
    now = timezone.now()

    with transaction.atomic():
        user = User.objects.select_for_update().filter(email__iexact=normalized_email).first()
        if not user:
            raise OTPServiceError("Invalid or expired verification code.", code='invalid_otp', http_status=400)

        if user.is_email_verified and user.is_active:
            raise OTPServiceError(
                "This email address is already verified. Please sign in.",
                code='already_verified',
                http_status=400,
            )

        otp_record = (
            EmailOTP.objects.select_for_update()
            .filter(
                user=user,
                email=normalized_email,
                purpose=EmailOTP.PURPOSE_REGISTRATION,
                is_used=False,
            )
            .order_by('-created_at')
            .first()
        )

        if not otp_record:
            raise OTPServiceError(
                "No active verification code found. Please request a new code.",
                code='otp_not_found',
                http_status=400,
            )

        if otp_record.expires_at <= now:
            otp_record.is_used = True
            otp_record.save(update_fields=['is_used'])
            raise OTPServiceError(
                "Verification code has expired. Please request a new code.",
                code='otp_expired',
                http_status=400,
            )

        if otp_record.attempt_count >= otp_record.max_attempts:
            otp_record.is_used = True
            otp_record.save(update_fields=['is_used'])
            raise OTPServiceError(
                "Maximum verification attempts exceeded. Please request a new code.",
                code='max_attempts_exceeded',
                http_status=400,
            )

        is_valid = verify_secret_value(otp_code.strip(), otp_record.otp_hash)
        if not is_valid:
            otp_id = otp_record.id
        else:
            otp_record.is_used = True
            otp_record.verified_at = now
            otp_record.save(update_fields=['is_used', 'verified_at'])

            EmailOTP.objects.filter(
                user=user,
                purpose=EmailOTP.PURPOSE_REGISTRATION,
                is_used=False,
            ).exclude(id=otp_record.id).update(is_used=True)

            user.is_active = True
            user.is_email_verified = True
            user.email_verified_at = now
            user.save(update_fields=['is_active', 'is_email_verified', 'email_verified_at'])
            logger.info("Verified registration email for user_id=%s.", user.id)
            return user

    attempts, max_attempts = _increment_otp_attempt(otp_id)
    remaining = max(0, max_attempts - attempts)
    if remaining == 0:
        raise OTPServiceError(
            "Maximum verification attempts exceeded. Please request a new verification code.",
            code='max_attempts_exceeded',
            http_status=400,
        )
    raise OTPServiceError(
        f"Invalid verification code. {remaining} attempt(s) remaining.",
        code='invalid_otp',
        http_status=400,
        extra={'attempts_remaining': remaining},
    )


def verify_password_reset_otp(*, email: str, otp_code: str) -> str:
    """
    Atomically verifies a PASSWORD_RESET OTP and returns a short-lived, single-use
    reset authorization token (does NOT issue JWT auth tokens).
    """
    normalized_email = email.strip().lower()
    now = timezone.now()
    reset_expiry_minutes = int(getattr(settings, 'PASSWORD_RESET_TOKEN_EXPIRY_MINUTES', 10))

    with transaction.atomic():
        user = User.objects.filter(email__iexact=normalized_email).first()
        if not user or not user.is_active or not user.is_email_verified:
            raise OTPServiceError("Invalid or expired verification code.", code='invalid_otp', http_status=400)

        otp_record = (
            EmailOTP.objects.select_for_update()
            .filter(
                user=user,
                email=normalized_email,
                purpose=EmailOTP.PURPOSE_PASSWORD_RESET,
                is_used=False,
            )
            .order_by('-created_at')
            .first()
        )

        if not otp_record:
            raise OTPServiceError(
                "Invalid or expired password reset code. Please request a new one.",
                code='otp_not_found',
                http_status=400,
            )

        if otp_record.expires_at <= now:
            otp_record.is_used = True
            otp_record.save(update_fields=['is_used'])
            raise OTPServiceError(
                "Password reset code has expired. Please request a new code.",
                code='otp_expired',
                http_status=400,
            )

        if otp_record.attempt_count >= otp_record.max_attempts:
            otp_record.is_used = True
            otp_record.save(update_fields=['is_used'])
            raise OTPServiceError(
                "Maximum verification attempts exceeded. Please request a new code.",
                code='max_attempts_exceeded',
                http_status=400,
            )

        if verify_secret_value(otp_code.strip(), otp_record.otp_hash):
            raw_reset_token = secrets.token_urlsafe(32)
            otp_record.is_used = True
            otp_record.verified_at = now
            otp_record.reset_token_hash = hash_secret_value(raw_reset_token)
            otp_record.reset_token_expires_at = now + timedelta(minutes=reset_expiry_minutes)
            otp_record.reset_token_used = False
            otp_record.save(
                update_fields=[
                    'is_used',
                    'verified_at',
                    'reset_token_hash',
                    'reset_token_expires_at',
                    'reset_token_used',
                ]
            )
            EmailOTP.objects.filter(
                user=user,
                purpose=EmailOTP.PURPOSE_PASSWORD_RESET,
            ).exclude(id=otp_record.id).update(is_used=True, reset_token_used=True)

            logger.info("Verified password reset OTP for user_id=%s.", user.id)
            return raw_reset_token

        otp_id = otp_record.id

    attempts, max_attempts = _increment_otp_attempt(otp_id)
    remaining = max(0, max_attempts - attempts)
    if remaining == 0:
        raise OTPServiceError(
            "Maximum verification attempts exceeded. Please request a new password reset code.",
            code='max_attempts_exceeded',
            http_status=400,
        )
    raise OTPServiceError(
        f"Invalid verification code. {remaining} attempt(s) remaining.",
        code='invalid_otp',
        http_status=400,
        extra={'attempts_remaining': remaining},
    )


def complete_password_reset(*, email: str, reset_token: str, new_password: str) -> None:
    """
    Atomically consumes a single-use reset authorization token, validates and updates
    the user's password, invalidates all password reset OTPs, and blacklists all
    outstanding JWT refresh tokens for the user.
    """
    normalized_email = email.strip().lower()
    now = timezone.now()

    with transaction.atomic():
        user = User.objects.select_for_update().filter(email__iexact=normalized_email).first()
        if not user or not user.is_active or not user.is_email_verified:
            raise OTPServiceError(
                "Invalid or expired password reset session.",
                code='invalid_reset_token',
                http_status=400,
            )

        otp_record = (
            EmailOTP.objects.select_for_update()
            .filter(
                user=user,
                email=normalized_email,
                purpose=EmailOTP.PURPOSE_PASSWORD_RESET,
                is_used=True,
                reset_token_used=False,
            )
            .exclude(reset_token_hash='')
            .order_by('-verified_at', '-created_at')
            .first()
        )

        if (
            not otp_record
            or not otp_record.reset_token_expires_at
            or otp_record.reset_token_expires_at <= now
            or not verify_secret_value(reset_token.strip(), otp_record.reset_token_hash)
        ):
            raise OTPServiceError(
                "Invalid or expired password reset authorization. Please verify a new OTP.",
                code='invalid_reset_token',
                http_status=400,
            )

        try:
            validate_password(new_password, user=user)
        except DjangoValidationError as exc:
            raise OTPServiceError(
                " ".join(exc.messages),
                code='invalid_password',
                http_status=400,
            ) from exc

        user.set_password(new_password)
        user.save(update_fields=['password'])

        otp_record.reset_token_used = True
        otp_record.reset_token_hash = ''
        otp_record.save(update_fields=['reset_token_used', 'reset_token_hash'])

        EmailOTP.objects.filter(
            user=user,
            purpose=EmailOTP.PURPOSE_PASSWORD_RESET,
        ).update(is_used=True, reset_token_used=True, reset_token_hash='')

        for token in OutstandingToken.objects.filter(user=user):
            BlacklistedToken.objects.get_or_create(token=token)

    logger.info("Password reset completed for user_id=%s.", user.id)
