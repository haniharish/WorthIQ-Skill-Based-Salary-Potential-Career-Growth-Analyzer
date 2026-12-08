"""
Brevo Transactional Email Service for WorthIQ.
Communicates exclusively with Brevo v3 REST API from the Django backend.
Never logs API keys, sender credentials, or plaintext OTP values.
"""

import html
import logging
import requests
from django.conf import settings

logger = logging.getLogger('accounts.brevo')

PLACEHOLDER_API_KEYS = {'', 'your-brevo-v3-api-key-here', 'changeme'}
PLACEHOLDER_SENDERS = {'', 'noreply@yourdomain.com', 'your-verified-sender@example.com'}


class BrevoConfigurationError(Exception):
    """Raised when required Brevo environment settings are missing or invalid."""

    def __init__(self, message: str, error_code: str = 'email_service_not_configured', http_status: int = 503):
        super().__init__(message)
        self.error_code = error_code
        self.http_status = http_status


class BrevoDeliveryError(Exception):
    """Raised when Brevo transactional email delivery fails."""

    def __init__(self, message: str, error_code: str = 'email_delivery_failed', http_status: int = 503):
        super().__init__(message)
        self.error_code = error_code
        self.http_status = http_status


def _clean_setting(name: str, default: str = '') -> str:
    raw = str(getattr(settings, name, default) or default).strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        raw = raw[1:-1].strip()
    return raw


def is_brevo_configured() -> bool:
    """Checks without exposing secrets whether Brevo API credentials & sender are configured."""
    api_key = _clean_setting('BREVO_API_KEY')
    sender_email = _clean_setting('BREVO_SENDER_EMAIL')
    return (
        bool(api_key)
        and api_key not in PLACEHOLDER_API_KEYS
        and bool(sender_email)
        and sender_email.lower() not in PLACEHOLDER_SENDERS
        and '@' in sender_email
    )


def build_registration_otp_email(otp_code: str, expiry_minutes: int) -> tuple[str, str, str]:
    """
    Constructs subject, responsive HTML body, and plain text body for registration OTP.
    """
    safe_otp = html.escape(otp_code)
    subject = "Your WorthIQ verification code"

    text_content = (
        "Hello,\n\n"
        "Thank you for registering with WorthIQ.\n\n"
        "Your email verification code is:\n\n"
        f"{otp_code}\n\n"
        f"This code expires in {expiry_minutes} minutes.\n\n"
        "If you did not request this verification code, you can safely ignore this email.\n\n"
        "Regards,\n"
        "WorthIQ Team"
    )

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(subject)}</title>
</head>
<body style="margin:0;padding:0;background-color:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="padding:32px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:520px;background-color:#ffffff;border:1px solid #e2e8f0;border-radius:16px;overflow:hidden;">
          <tr>
            <td style="padding:28px 32px 20px;border-bottom:1px solid #f1f5f9;">
              <div style="font-size:20px;font-weight:800;color:#4f46e5;letter-spacing:-0.02em;">WorthIQ</div>
              <div style="font-size:12px;color:#64748b;margin-top:4px;">Skill-Based Salary Potential &amp; Career Growth Analyzer</div>
            </td>
          </tr>
          <tr>
            <td style="padding:28px 32px;">
              <p style="margin:0 0 14px;font-size:15px;line-height:1.6;">Hello,</p>
              <p style="margin:0 0 18px;font-size:15px;line-height:1.6;">Thank you for registering with WorthIQ.</p>
              <p style="margin:0 0 14px;font-size:14px;color:#334155;">Your email verification code is:</p>
              <div style="margin:20px 0;padding:18px 24px;background-color:#eef2ff;border:1px solid #c7d2fe;border-radius:12px;text-align:center;">
                <span style="font-size:32px;font-weight:800;letter-spacing:8px;color:#312e81;font-family:'Courier New',Courier,monospace;">{safe_otp}</span>
              </div>
              <p style="margin:0 0 16px;font-size:14px;color:#334155;">This code expires in <strong>{expiry_minutes} minutes</strong>.</p>
              <p style="margin:0 0 24px;font-size:13px;line-height:1.5;color:#64748b;">If you did not request this verification code, you can safely ignore this email.</p>
              <p style="margin:0;font-size:14px;line-height:1.6;">Regards,<br /><strong>WorthIQ Team</strong></p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    return subject, html_content, text_content


def build_password_reset_otp_email(otp_code: str, expiry_minutes: int) -> tuple[str, str, str]:
    """
    Constructs subject, responsive HTML body, and plain text body for password reset OTP.
    """
    safe_otp = html.escape(otp_code)
    subject = "WorthIQ password reset code"

    text_content = (
        "Hello,\n\n"
        "We received a request to reset the password for your WorthIQ account.\n\n"
        "Your password reset verification code is:\n\n"
        f"{otp_code}\n\n"
        f"This code expires in {expiry_minutes} minutes.\n\n"
        "If you did not request a password reset, please ignore this email. Your password will remain unchanged.\n\n"
        "Regards,\n"
        "WorthIQ Team"
    )

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(subject)}</title>
</head>
<body style="margin:0;padding:0;background-color:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="padding:32px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:520px;background-color:#ffffff;border:1px solid #e2e8f0;border-radius:16px;overflow:hidden;">
          <tr>
            <td style="padding:28px 32px 20px;border-bottom:1px solid #f1f5f9;">
              <div style="font-size:20px;font-weight:800;color:#4f46e5;letter-spacing:-0.02em;">WorthIQ</div>
              <div style="font-size:12px;color:#64748b;margin-top:4px;">Account Security &amp; Password Recovery</div>
            </td>
          </tr>
          <tr>
            <td style="padding:28px 32px;">
              <p style="margin:0 0 14px;font-size:15px;line-height:1.6;">Hello,</p>
              <p style="margin:0 0 18px;font-size:15px;line-height:1.6;">We received a request to reset the password for your WorthIQ account.</p>
              <p style="margin:0 0 14px;font-size:14px;color:#334155;">Your password reset verification code is:</p>
              <div style="margin:20px 0;padding:18px 24px;background-color:#fff7ed;border:1px solid #fed7aa;border-radius:12px;text-align:center;">
                <span style="font-size:32px;font-weight:800;letter-spacing:8px;color:#9a3412;font-family:'Courier New',Courier,monospace;">{safe_otp}</span>
              </div>
              <p style="margin:0 0 16px;font-size:14px;color:#334155;">This code expires in <strong>{expiry_minutes} minutes</strong>.</p>
              <p style="margin:0 0 24px;font-size:13px;line-height:1.5;color:#64748b;">If you did not request a password reset, please ignore this email. Your password will remain unchanged.</p>
              <p style="margin:0;font-size:14px;line-height:1.6;">Regards,<br /><strong>WorthIQ Team</strong></p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    return subject, html_content, text_content


def send_transactional_email(
    *,
    recipient_email: str,
    recipient_name: str,
    subject: str,
    html_content: str,
    text_content: str,
) -> dict:
    """
    Sends a transactional email using the Brevo v3 REST API.
    Returns structured acceptance metadata {'accepted': True, 'status_code': ..., 'message_id': ...}.
    Differentiates missing configuration, invalid API key, invalid sender/payload,
    rate limits, network timeouts, connection failures, and server errors.
    """
    api_key = _clean_setting('BREVO_API_KEY')
    sender_email = _clean_setting('BREVO_SENDER_EMAIL')
    sender_name = _clean_setting('BREVO_SENDER_NAME', 'WorthIQ') or 'WorthIQ'
    api_url = _clean_setting('BREVO_API_URL', 'https://api.brevo.com/v3/smtp/email')
    timeout = int(getattr(settings, 'BREVO_TIMEOUT_SECONDS', 10))

    if (
        not api_key
        or api_key in PLACEHOLDER_API_KEYS
        or not sender_email
        or sender_email.lower() in PLACEHOLDER_SENDERS
        or '@' not in sender_email
    ):
        logger.error("Brevo email service configuration missing (BREVO_API_KEY or BREVO_SENDER_EMAIL).")
        raise BrevoConfigurationError(
            "Email delivery service is not configured. Please contact support or configure Brevo credentials.",
            error_code='email_service_not_configured',
            http_status=503,
        )

    headers = {
        'accept': 'application/json',
        'content-type': 'application/json',
        'api-key': api_key,
    }

    payload = {
        'sender': {
            'name': sender_name,
            'email': sender_email,
        },
        'to': [
            {
                'email': recipient_email,
                'name': recipient_name or recipient_email.split('@')[0],
            }
        ],
        'subject': subject,
        'htmlContent': html_content,
        'textContent': text_content,
    }

    try:
        response = requests.post(api_url, json=payload, headers=headers, timeout=timeout)
    except requests.Timeout as exc:
        logger.error("Brevo API request timed out after %ss.", timeout)
        raise BrevoDeliveryError(
            "Email service timed out while sending verification code. Please try again.",
            error_code='brevo_timeout',
            http_status=503,
        ) from exc
    except requests.RequestException as exc:
        logger.error("Brevo API network error: %s", type(exc).__name__)
        raise BrevoDeliveryError(
            "Unable to reach the email delivery service. Please try again shortly.",
            error_code='brevo_connection_error',
            http_status=503,
        ) from exc

    if response.status_code in (200, 201, 202):
        try:
            body = response.json() or {}
        except ValueError:
            body = {}
        return {
            'accepted': True,
            'status_code': response.status_code,
            'message_id': body.get('messageId'),
        }

    if response.status_code in (401, 403):
        logger.error("Brevo authentication failed with status %s.", response.status_code)
        raise BrevoDeliveryError(
            "Email provider authentication failed. Please verify Brevo API credentials.",
            error_code='brevo_auth_failed',
            http_status=502,
        )

    if response.status_code == 429:
        logger.warning("Brevo rate limit reached (HTTP 429).")
        raise BrevoDeliveryError(
            "Email delivery rate limit reached. Please wait a moment and try again.",
            error_code='brevo_rate_limited',
            http_status=429,
        )

    if response.status_code == 400:
        err_code_detail = ''
        try:
            err_body = response.json() or {}
            err_code_detail = str(err_body.get('code', ''))[:64]
        except ValueError:
            pass
        logger.error("Brevo rejected email payload with HTTP 400 (%s).", err_code_detail or 'invalid_payload')
        raise BrevoDeliveryError(
            "Email delivery was rejected by the mail provider. Please check the email address and sender configuration.",
            error_code='brevo_sender_invalid',
            http_status=502,
        )

    logger.error("Brevo transactional email failed with HTTP status %s.", response.status_code)
    raise BrevoDeliveryError(
        "Email delivery service encountered a temporary error. Please try again later.",
        error_code='brevo_api_error',
        http_status=503,
    )
