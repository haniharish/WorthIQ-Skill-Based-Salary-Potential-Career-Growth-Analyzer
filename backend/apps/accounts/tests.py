import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import EmailOTP
from apps.accounts.services.brevo_service import (
    BrevoConfigurationError,
    BrevoDeliveryError,
    is_brevo_configured,
    send_transactional_email,
)
from apps.accounts.services.otp_service import (
    generate_six_digit_otp,
    hash_secret_value,
    verify_secret_value,
)

User = get_user_model()

TEST_BREVO_SETTINGS = {
    'BREVO_API_KEY': 'test-brevo-secret-key-not-real',
    'BREVO_SENDER_EMAIL': 'noreply@worthiq.test',
    'BREVO_SENDER_NAME': 'WorthIQ',
    'OTP_EXPIRY_MINUTES': 5,
    'OTP_RESEND_COOLDOWN_SECONDS': 60,
    'OTP_MAX_ATTEMPTS': 5,
    'OTP_MAX_RESENDS_PER_HOUR': 5,
    'OTP_IP_MAX_REQUESTS_PER_HOUR': 20,
    'PASSWORD_RESET_TOKEN_EXPIRY_MINUTES': 10,
}


def _mock_brevo_success():
    resp = MagicMock()
    resp.status_code = 201
    resp.json.return_value = {'messageId': '<test-msg-123@brevo.test>'}
    return resp


def _extract_otp_from_payload(payload: dict) -> str:
    match = re.search(r'\b(\d{6})\b', payload.get('textContent', ''))
    if not match:
        raise AssertionError("6-digit OTP not found in email textContent")
    return match.group(1)


class BrevoServiceTests(TestCase):
    def setUp(self):
        cache.clear()

    @override_settings(**TEST_BREVO_SETTINGS)
    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_send_transactional_email_success_structure(self, mock_post):
        mock_post.return_value = _mock_brevo_success()
        self.assertTrue(is_brevo_configured())
        result = send_transactional_email(
            recipient_email='candidate@worthiq.test',
            recipient_name='Candidate User',
            subject='Your WorthIQ verification code',
            html_content='<p>123456</p>',
            text_content='123456',
        )
        self.assertTrue(result['accepted'])
        self.assertEqual(result['status_code'], 201)
        self.assertEqual(result['message_id'], '<test-msg-123@brevo.test>')
        mock_post.assert_called_once()
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs['headers']['api-key'], 'test-brevo-secret-key-not-real')
        self.assertEqual(kwargs['headers']['content-type'], 'application/json')
        self.assertEqual(kwargs['json']['sender'], {'name': 'WorthIQ', 'email': 'noreply@worthiq.test'})
        self.assertEqual(kwargs['json']['to'], [{'email': 'candidate@worthiq.test', 'name': 'Candidate User'}])
        self.assertEqual(kwargs['json']['subject'], 'Your WorthIQ verification code')

    @override_settings(BREVO_API_KEY='', BREVO_SENDER_EMAIL='')
    def test_missing_brevo_env_vars_raises_configuration_error(self):
        self.assertFalse(is_brevo_configured())
        with self.assertRaises(BrevoConfigurationError) as ctx:
            send_transactional_email(
                recipient_email='candidate@worthiq.test',
                recipient_name='Candidate',
                subject='Test',
                html_content='<p>000123</p>',
                text_content='000123',
            )
        self.assertEqual(ctx.exception.error_code, 'email_service_not_configured')

    @override_settings(BREVO_API_KEY='your-brevo-v3-api-key-here', BREVO_SENDER_EMAIL='noreply@yourdomain.com')
    def test_placeholder_brevo_env_vars_treated_as_unconfigured(self):
        self.assertFalse(is_brevo_configured())
        with self.assertRaises(BrevoConfigurationError):
            send_transactional_email(
                recipient_email='candidate@worthiq.test',
                recipient_name='Candidate',
                subject='Test',
                html_content='<p>000123</p>',
                text_content='000123',
            )

    @override_settings(**TEST_BREVO_SETTINGS)
    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_brevo_error_responses_handled_safely(self, mock_post):
        expected_codes = {
            400: 'brevo_sender_invalid',
            401: 'brevo_auth_failed',
            403: 'brevo_auth_failed',
            429: 'brevo_rate_limited',
            500: 'brevo_api_error',
        }
        for code, expected_err_code in expected_codes.items():
            resp = MagicMock()
            resp.status_code = code
            resp.json.return_value = {'code': 'invalid_parameter'}
            mock_post.return_value = resp
            with self.assertRaises(BrevoDeliveryError) as ctx:
                send_transactional_email(
                    recipient_email='candidate@worthiq.test',
                    recipient_name='Candidate',
                    subject='Test',
                    html_content='<p>123456</p>',
                    text_content='123456',
                )
            self.assertEqual(ctx.exception.error_code, expected_err_code)

    @override_settings(**TEST_BREVO_SETTINGS)
    @patch('apps.accounts.services.brevo_service.requests.post', side_effect=requests.Timeout('timed out'))
    def test_brevo_network_timeout_raises_delivery_error(self, _mock_post):
        with self.assertRaises(BrevoDeliveryError):
            send_transactional_email(
                recipient_email='candidate@worthiq.test',
                recipient_name='Candidate',
                subject='Test',
                html_content='<p>123456</p>',
                text_content='123456',
            )

    @override_settings(**TEST_BREVO_SETTINGS)
    @patch('apps.accounts.services.brevo_service.requests.post', side_effect=requests.ConnectionError('conn error'))
    def test_brevo_connection_error_raises_delivery_error(self, _mock_post):
        with self.assertRaises(BrevoDeliveryError):
            send_transactional_email(
                recipient_email='candidate@worthiq.test',
                recipient_name='Candidate',
                subject='Test',
                html_content='<p>123456</p>',
                text_content='123456',
            )


class OTPGenerationSecurityTests(TestCase):
    @patch('apps.accounts.services.otp_service.secrets.randbelow', return_value=42)
    def test_otp_supports_leading_zeros_and_uses_secrets(self, mock_randbelow):
        code = generate_six_digit_otp()
        mock_randbelow.assert_called_once_with(1_000_000)
        self.assertEqual(code, '000042')
        self.assertEqual(len(code), 6)
        self.assertTrue(code.isdigit())

    def test_otp_hash_and_constant_time_verification(self):
        raw_otp = '019283'
        hashed = hash_secret_value(raw_otp)
        self.assertNotIn(raw_otp, hashed)
        self.assertIn('$', hashed)
        self.assertTrue(verify_secret_value(raw_otp, hashed))
        self.assertFalse(verify_secret_value('019284', hashed))


@override_settings(**TEST_BREVO_SETTINGS)
class AuthenticationAndOTPFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.register_url = '/api/auth/register/'
        self.verify_otp_url = '/api/auth/verify-otp/'
        self.resend_otp_url = '/api/auth/resend-otp/'
        self.login_url = '/api/auth/login/'
        self.forgot_url = '/api/auth/forgot-password/'
        self.verify_reset_url = '/api/auth/verify-reset-otp/'
        self.reset_url = '/api/auth/reset-password/'
        self.refresh_url = '/api/auth/token/refresh/'
        self.logout_url = '/api/auth/logout/'
        self.me_url = '/api/auth/me/'

        self.user_data = {
            'full_name': 'Test Candidate',
            'email': 'candidate@worthiq.test',
            'password': 'StrongPassword!2026',
            'confirm_password': 'StrongPassword!2026',
        }

    def _register_and_capture_otp(self, mock_post, user_data=None):
        mock_post.return_value = _mock_brevo_success()
        payload = user_data or self.user_data
        resp = self.client.post(self.register_url, payload, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        sent_json = mock_post.call_args.kwargs['json']
        otp_code = _extract_otp_from_payload(sent_json)
        return resp, otp_code, sent_json

    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_registration_creates_pending_user_and_sends_otp_without_tokens_or_otp_leak(self, mock_post):
        with self.assertLogs('accounts', level=logging.INFO) as captured_logs:
            resp, otp_code, sent_json = self._register_and_capture_otp(mock_post)

        # Response must require verification and MUST NOT return JWTs or plaintext OTP
        self.assertTrue(resp.data.get('success'))
        self.assertTrue(resp.data.get('requires_verification'))
        self.assertTrue(resp.data.get('verification_required'))
        self.assertNotIn('tokens', resp.data)
        self.assertNotIn(otp_code, str(resp.data))
        self.assertNotIn(otp_code, "\n".join(captured_logs.output))
        self.assertNotIn(TEST_BREVO_SETTINGS['BREVO_API_KEY'], "\n".join(captured_logs.output))

        # Verify email content matches requirements
        self.assertEqual(sent_json['subject'], 'Your WorthIQ verification code')
        self.assertIn('This code expires in 5 minutes.', sent_json['textContent'])

        # Pending user must be inactive & unverified; OTP must be stored hashed only
        user = User.objects.get(email='candidate@worthiq.test')
        self.assertFalse(user.is_active)
        self.assertFalse(user.is_email_verified)
        otp_rec = EmailOTP.objects.get(user=user, purpose=EmailOTP.PURPOSE_REGISTRATION)
        self.assertNotEqual(otp_rec.otp_hash, otp_code)
        self.assertNotIn(otp_code, otp_rec.otp_hash)

    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_unverified_user_cannot_login_or_obtain_jwt_tokens(self, mock_post):
        self._register_and_capture_otp(mock_post)
        login_resp = self.client.post(
            self.login_url,
            {'email': self.user_data['email'], 'password': self.user_data['password']},
            format='json',
        )
        self.assertEqual(login_resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(login_resp.data.get('code'), 'email_not_verified')
        self.assertNotIn('tokens', login_resp.data)

    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_verify_otp_activates_account_and_allows_login_jwt_refresh_and_logout(self, mock_post):
        _, otp_code, _ = self._register_and_capture_otp(mock_post)

        verify_resp = self.client.post(
            self.verify_otp_url,
            {'email': self.user_data['email'], 'otp': otp_code},
            format='json',
        )
        self.assertEqual(verify_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(verify_resp.data.get('verified'))

        user = User.objects.get(email=self.user_data['email'])
        self.assertTrue(user.is_active)
        self.assertTrue(user.is_email_verified)
        self.assertIsNotNone(user.email_verified_at)

        # OTP cannot be reused once verified
        reuse_resp = self.client.post(
            self.verify_otp_url,
            {'email': self.user_data['email'], 'otp': otp_code},
            format='json',
        )
        self.assertEqual(reuse_resp.status_code, status.HTTP_400_BAD_REQUEST)

        # Verified user logs in cleanly and obtains JWT tokens
        login_resp = self.client.post(
            self.login_url,
            {'email': self.user_data['email'], 'password': self.user_data['password']},
            format='json',
        )
        self.assertEqual(login_resp.status_code, status.HTTP_200_OK)
        access_token = login_resp.data['tokens']['access']
        refresh_token = login_resp.data['tokens']['refresh']

        # /api/auth/me/ works
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access_token}')
        me_resp = self.client.get(self.me_url)
        self.assertEqual(me_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(me_resp.data['is_email_verified'])

        # Token refresh works
        self.client.credentials()
        ref_resp = self.client.post(self.refresh_url, {'refresh': refresh_token}, format='json')
        self.assertEqual(ref_resp.status_code, status.HTTP_200_OK)
        new_refresh = ref_resp.data.get('refresh', refresh_token)
        new_access = ref_resp.data['access']

        # Logout blacklists token
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {new_access}')
        logout_resp = self.client.post(self.logout_url, {'refresh': new_refresh}, format='json')
        self.assertEqual(logout_resp.status_code, status.HTTP_200_OK)

        self.client.credentials()
        refresh_after_logout = self.client.post(self.refresh_url, {'refresh': new_refresh}, format='json')
        self.assertEqual(refresh_after_logout.status_code, status.HTTP_401_UNAUTHORIZED)

    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_duplicate_registration_rejected_safely(self, mock_post):
        self._register_and_capture_otp(mock_post)
        dup_resp = self.client.post(self.register_url, self.user_data, format='json')
        self.assertEqual(dup_resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('email', dup_resp.data)

    def test_registration_password_mismatch_and_invalid_login(self):
        bad_data = {**self.user_data, 'confirm_password': 'MismatchPassword!2026'}
        resp = self.client.post(self.register_url, bad_data, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid login returns generic error (no enumeration)
        login_resp = self.client.post(
            self.login_url,
            {'email': 'unknown@worthiq.test', 'password': 'WrongPassword!'},
            format='json',
        )
        self.assertEqual(login_resp.status_code, status.HTTP_400_BAD_REQUEST)

    @patch('apps.accounts.services.brevo_service.requests.post', side_effect=requests.Timeout('timeout'))
    def test_brevo_failure_preserves_pending_account_and_allows_recovery(self, mock_post):
        resp = self.client.post(self.register_url, self.user_data, format='json')
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertFalse(resp.data.get('success'))
        self.assertTrue(resp.data.get('can_retry'))
        self.assertTrue(resp.data.get('requires_verification'))

        # Pending unverified account is preserved cleanly without unusable active OTPs
        pending_user = User.objects.get(email=self.user_data['email'])
        self.assertFalse(pending_user.is_active)
        self.assertFalse(pending_user.is_email_verified)
        self.assertEqual(EmailOTP.objects.count(), 0)

        # Once Brevo recovers, user can re-submit registration or resend OTP without duplicate error
        mock_post.side_effect = None
        mock_post.return_value = _mock_brevo_success()
        retry_resp = self.client.post(self.register_url, self.user_data, format='json')
        self.assertEqual(retry_resp.status_code, status.HTTP_201_CREATED)
        self.assertTrue(retry_resp.data.get('success'))
        otp_code = _extract_otp_from_payload(mock_post.call_args.kwargs['json'])

        verify_resp = self.client.post(
            self.verify_otp_url,
            {'email': self.user_data['email'], 'otp': otp_code},
            format='json',
        )
        self.assertEqual(verify_resp.status_code, status.HTTP_200_OK)
        pending_user.refresh_from_db()
        self.assertTrue(pending_user.is_active)
        self.assertTrue(pending_user.is_email_verified)

    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_invalid_otp_max_attempts_expired_and_wrong_account_or_purpose(self, mock_post):
        _, otp_code, _ = self._register_and_capture_otp(mock_post)
        wrong_otp = '999999' if otp_code != '999999' else '000000'

        # Wrong email fails
        other_resp = self.client.post(
            self.verify_otp_url,
            {'email': 'someoneelse@worthiq.test', 'otp': otp_code},
            format='json',
        )
        self.assertEqual(other_resp.status_code, status.HTTP_400_BAD_REQUEST)

        # Wrong purpose (registration OTP submitted to password reset verify) fails
        wrong_purpose_resp = self.client.post(
            self.verify_reset_url,
            {'email': self.user_data['email'], 'otp': otp_code},
            format='json',
        )
        self.assertEqual(wrong_purpose_resp.status_code, status.HTTP_400_BAD_REQUEST)

        # Exhaust max attempts (5)
        for attempt in range(5):
            r = self.client.post(
                self.verify_otp_url,
                {'email': self.user_data['email'], 'otp': wrong_otp},
                format='json',
            )
            self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
            if attempt == 4:
                self.assertEqual(r.data.get('code'), 'max_attempts_exceeded')

        # Even correct OTP now fails because max attempts exceeded & invalidated
        after_lock = self.client.post(
            self.verify_otp_url,
            {'email': self.user_data['email'], 'otp': otp_code},
            format='json',
        )
        self.assertEqual(after_lock.status_code, status.HTTP_400_BAD_REQUEST)
        user = User.objects.get(email=self.user_data['email'])
        self.assertFalse(user.is_active)

    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_expired_otp_rejected_and_does_not_activate(self, mock_post):
        _, otp_code, _ = self._register_and_capture_otp(mock_post)
        otp_rec = EmailOTP.objects.get(email=self.user_data['email'])
        otp_rec.expires_at = timezone.now() - timedelta(minutes=1)
        otp_rec.save(update_fields=['expires_at'])

        resp = self.client.post(
            self.verify_otp_url,
            {'email': self.user_data['email'], 'otp': otp_code},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get('code'), 'otp_expired')
        self.assertFalse(User.objects.get(email=self.user_data['email']).is_active)

    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_resend_otp_cooldown_invalidates_old_otp_and_hourly_limit(self, mock_post):
        _, first_otp, _ = self._register_and_capture_otp(mock_post)

        # Immediate resend hits 60s cooldown
        imm_resp = self.client.post(
            self.resend_otp_url,
            {'email': self.user_data['email'], 'purpose': 'REGISTRATION'},
            format='json',
        )
        self.assertEqual(imm_resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(imm_resp.data.get('code'), 'cooldown_active')

        # Move created_at back beyond cooldown window and resend
        latest = EmailOTP.objects.filter(email=self.user_data['email']).order_by('-created_at').first()
        EmailOTP.objects.filter(id=latest.id).update(created_at=timezone.now() - timedelta(seconds=65))

        resend_resp = self.client.post(
            self.resend_otp_url,
            {'email': self.user_data['email'], 'purpose': 'REGISTRATION'},
            format='json',
        )
        self.assertEqual(resend_resp.status_code, status.HTTP_200_OK)
        second_otp = _extract_otp_from_payload(mock_post.call_args.kwargs['json'])

        # If Brevo fails on subsequent resend, old active second_otp remains valid
        EmailOTP.objects.filter(email=self.user_data['email'], is_used=False).update(
            created_at=timezone.now() - timedelta(seconds=65)
        )
        mock_post.side_effect = requests.Timeout('timeout')
        fail_resend = self.client.post(
            self.resend_otp_url,
            {'email': self.user_data['email'], 'purpose': 'REGISTRATION'},
            format='json',
        )
        self.assertEqual(fail_resend.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)

        # First OTP must fail (invalidated by second OTP); second OTP must succeed
        mock_post.side_effect = None
        if first_otp != second_otp:
            old_resp = self.client.post(
                self.verify_otp_url,
                {'email': self.user_data['email'], 'otp': first_otp},
                format='json',
            )
            self.assertEqual(old_resp.status_code, status.HTTP_400_BAD_REQUEST)

        new_resp = self.client.post(
            self.verify_otp_url,
            {'email': self.user_data['email'], 'otp': second_otp},
            format='json',
        )
        self.assertEqual(new_resp.status_code, status.HTTP_200_OK)

    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_resend_hourly_cap_enforced(self, mock_post):
        self._register_and_capture_otp(mock_post)
        # Seed 4 additional recent OTP records (total 5 = OTP_MAX_RESENDS_PER_HOUR)
        user = User.objects.get(email=self.user_data['email'])
        past_ts = timezone.now() - timedelta(minutes=2)
        for _ in range(4):
            rec = EmailOTP.objects.create(
                user=user,
                email=user.email,
                purpose=EmailOTP.PURPOSE_REGISTRATION,
                otp_hash=hash_secret_value('123456'),
                expires_at=timezone.now() + timedelta(minutes=5),
                is_used=True,
            )
            EmailOTP.objects.filter(id=rec.id).update(created_at=past_ts)
        EmailOTP.objects.filter(user=user).update(created_at=past_ts)

        resp = self.client.post(
            self.resend_otp_url,
            {'email': self.user_data['email'], 'purpose': 'REGISTRATION'},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(resp.data.get('code'), 'resend_limit_exceeded')

    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_forgot_password_and_reset_flow_end_to_end(self, mock_post):
        # Create two verified accounts to test cross-user isolation
        _, otp_a, _ = self._register_and_capture_otp(mock_post)
        self.client.post(self.verify_otp_url, {'email': self.user_data['email'], 'otp': otp_a}, format='json')

        user_b_data = {
            'full_name': 'Other User',
            'email': 'other@worthiq.test',
            'password': 'OtherPassword!2026',
            'confirm_password': 'OtherPassword!2026',
        }
        _, otp_b, _ = self._register_and_capture_otp(mock_post, user_b_data)
        self.client.post(self.verify_otp_url, {'email': user_b_data['email'], 'otp': otp_b}, format='json')

        # Log in User A to generate an active refresh token
        login_resp = self.client.post(
            self.login_url,
            {'email': self.user_data['email'], 'password': self.user_data['password']},
            format='json',
        )
        old_refresh = login_resp.data['tokens']['refresh']

        # Unknown email receives identical generic 200 without sending email
        call_count_before = mock_post.call_count
        unknown_resp = self.client.post(self.forgot_url, {'email': 'doesnotexist@worthiq.test'}, format='json')
        self.assertEqual(unknown_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_post.call_count, call_count_before)

        # Valid email triggers PASSWORD_RESET OTP
        forgot_resp = self.client.post(self.forgot_url, {'email': self.user_data['email']}, format='json')
        self.assertEqual(forgot_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(forgot_resp.data['message'], unknown_resp.data['message'])
        reset_otp = _extract_otp_from_payload(mock_post.call_args.kwargs['json'])

        # Incorrect OTP rejected
        bad_otp = '888888' if reset_otp != '888888' else '111111'
        bad_verify = self.client.post(
            self.verify_reset_url,
            {'email': self.user_data['email'], 'otp': bad_otp},
            format='json',
        )
        self.assertEqual(bad_verify.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid OTP returns reset_token and NEVER returns JWT tokens
        verify_reset_resp = self.client.post(
            self.verify_reset_url,
            {'email': self.user_data['email'], 'otp': reset_otp},
            format='json',
        )
        self.assertEqual(verify_reset_resp.status_code, status.HTTP_200_OK)
        self.assertNotIn('tokens', verify_reset_resp.data)
        reset_token = verify_reset_resp.data['reset_token']

        # Cross-user reset attempt fails
        cross_resp = self.client.post(
            self.reset_url,
            {
                'email': user_b_data['email'],
                'reset_token': reset_token,
                'new_password': 'BrandNewPassword!2026',
                'confirm_password': 'BrandNewPassword!2026',
            },
            format='json',
        )
        self.assertEqual(cross_resp.status_code, status.HTTP_400_BAD_REQUEST)

        # Weak password rejected by Django password validators
        weak_resp = self.client.post(
            self.reset_url,
            {
                'email': self.user_data['email'],
                'reset_token': reset_token,
                'new_password': 'password',
                'confirm_password': 'password',
            },
            format='json',
        )
        self.assertEqual(weak_resp.status_code, status.HTTP_400_BAD_REQUEST)

        # Complete password reset for User A
        reset_resp = self.client.post(
            self.reset_url,
            {
                'email': self.user_data['email'],
                'reset_token': reset_token,
                'new_password': 'BrandNewPassword!2026',
                'confirm_password': 'BrandNewPassword!2026',
            },
            format='json',
        )
        self.assertEqual(reset_resp.status_code, status.HTTP_200_OK)

        # Reset token is single-use
        reuse_token_resp = self.client.post(
            self.reset_url,
            {
                'email': self.user_data['email'],
                'reset_token': reset_token,
                'new_password': 'AnotherPassword!2026',
                'confirm_password': 'AnotherPassword!2026',
            },
            format='json',
        )
        self.assertEqual(reuse_token_resp.status_code, status.HTTP_400_BAD_REQUEST)

        # Old refresh token was blacklisted
        old_refresh_resp = self.client.post(self.refresh_url, {'refresh': old_refresh}, format='json')
        self.assertEqual(old_refresh_resp.status_code, status.HTTP_401_UNAUTHORIZED)

        # Old password fails; new password succeeds
        old_login = self.client.post(
            self.login_url,
            {'email': self.user_data['email'], 'password': self.user_data['password']},
            format='json',
        )
        self.assertEqual(old_login.status_code, status.HTTP_400_BAD_REQUEST)

        new_login = self.client.post(
            self.login_url,
            {'email': self.user_data['email'], 'password': 'BrandNewPassword!2026'},
            format='json',
        )
        self.assertEqual(new_login.status_code, status.HTTP_200_OK)
        self.assertIn('tokens', new_login.data)

    def test_existing_superuser_can_still_login(self):
        User.objects.create_superuser(
            email='admin@worthiq.test',
            password='AdminPassword!2026',
            full_name='WorthIQ Admin',
        )
        resp = self.client.post(
            self.login_url,
            {'email': 'admin@worthiq.test', 'password': 'AdminPassword!2026'},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn('tokens', resp.data)

    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_ip_rate_limit_and_drf_throttle_enforced(self, mock_post):
        mock_post.return_value = _mock_brevo_success()
        user = User.objects.create_user(
            email='ratelimit@worthiq.test',
            password='StrongPassword!2026',
            full_name='Rate Limit User',
            is_active=False,
            is_email_verified=False,
        )
        # Seed IP requests equal to OTP_IP_MAX_REQUESTS_PER_HOUR (20)
        for _ in range(20):
            EmailOTP.objects.create(
                user=user,
                email=user.email,
                purpose=EmailOTP.PURPOSE_REGISTRATION,
                otp_hash=hash_secret_value('123456'),
                expires_at=timezone.now() + timedelta(minutes=5),
                is_used=True,
                requested_ip='203.0.113.55',
            )
        EmailOTP.objects.filter(user=user).update(created_at=timezone.now() - timedelta(minutes=2))

        resp = self.client.post(
            self.resend_otp_url,
            {'email': user.email, 'purpose': 'REGISTRATION'},
            format='json',
            REMOTE_ADDR='203.0.113.55',
        )
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(resp.data.get('code'), 'ip_rate_limited')

        # DRF ScopedRateThrottle triggers 429 after 10 otp_request calls per minute from same IP
        cache.clear()
        throttled_hit = False
        for idx in range(12):
            r = self.client.post(
                self.forgot_url,
                {'email': f'nobody{idx}@worthiq.test'},
                format='json',
                REMOTE_ADDR='198.51.100.10',
            )
            if r.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
                throttled_hit = True
                break
        self.assertTrue(throttled_hit)


@override_settings(**TEST_BREVO_SETTINGS)
class ConcurrentOTPVerificationTests(TransactionTestCase):
    def setUp(self):
        cache.clear()

    @patch('apps.accounts.services.brevo_service.requests.post')
    def test_concurrent_verification_allows_only_single_activation(self, mock_post):
        mock_post.return_value = _mock_brevo_success()
        client = APIClient()
        payload = {
            'full_name': 'Concurrent User',
            'email': 'concurrent@worthiq.test',
            'password': 'StrongPassword!2026',
            'confirm_password': 'StrongPassword!2026',
        }
        reg_resp = client.post('/api/auth/register/', payload, format='json')
        self.assertEqual(reg_resp.status_code, status.HTTP_201_CREATED)
        otp_code = _extract_otp_from_payload(mock_post.call_args.kwargs['json'])

        def attempt_verify():
            try:
                c = APIClient()
                return c.post(
                    '/api/auth/verify-otp/',
                    {'email': 'concurrent@worthiq.test', 'otp': otp_code},
                    format='json',
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(attempt_verify)
            f2 = pool.submit(attempt_verify)
            statuses = sorted([f1.result(), f2.result()])

        self.assertEqual(statuses, [200, 400])
        user = User.objects.get(email='concurrent@worthiq.test')
        self.assertTrue(user.is_active)
        self.assertTrue(user.is_email_verified)
        self.assertEqual(
            EmailOTP.objects.filter(user=user, is_used=True, verified_at__isnull=False).count(),
            1,
        )
