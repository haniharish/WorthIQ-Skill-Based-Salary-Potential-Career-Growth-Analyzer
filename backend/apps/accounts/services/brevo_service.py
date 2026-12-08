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


class BrevoConfigurationError(Exception):
    """Raised when required Brevo environment settings are missing or invalid."""


class BrevoDeliveryError(Exception):
    """Raised when Brevo transactional email delivery fails."""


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
              <p style="margin:0 0 24px;font-size:13px;line-height:1.5;color:#64748b;">If you did not request a password reset, you can safely ignore this email. Your password will remain unchanged.</p>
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
    Raises BrevoConfigurationError if credentials/sender are absent,
    or BrevoDeliveryError on HTTP/network errors.
    """
    api_key = getattr(settings, 'BREVO_API_KEY', '').strip()
    sender_email = getattr(settings, 'BREVO_SENDER_EMAIL', '').strip()
    sender_name = getattr(settings, 'BREVO_SENDER_NAME', 'WorthIQ').strip() or 'WorthIQ'
    api_url = getattr(settings, 'BREVO_API_URL', 'https://api.brevo.com/v3/smtp/email').strip()
    timeout = int(getattr(settings, 'BREVO_TIMEOUT_SECONDS', 10))

    if not api_key or not sender_email:
        logger.error("Brevo email service is not configured (missing API key or sender email).")
        raise BrevoConfigurationError(
            "Email delivery service is not configured. Please contact support or configure Brevo credentials."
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
        raise BrevoDeliveryError("Email service timed out while sending verification code. Please try again.") from exc
    except requests.RequestException as exc:
        logger.error("Brevo API network error: %s", type(exc).__name__)
        raise BrevoDeliveryError("Unable to reach the email delivery service. Please try again shortly.") from exc

    if response.status_code in (200, 201, 202):
        try:
            return response.json()
        except ValueError:
            return {'status': 'sent'}

    if response.status_code in (401, 403):
        logger.error("Brevo authentication failed with status %s.", response.status_code)
        raise BrevoDeliveryError("Email provider authentication failed. Please verify service configuration.")

    if response.status_code == 429:
        logger.warning("Brevo rate limit reached (HTTP 429).")
        raise BrevoDeliveryError("Email delivery rate limit reached. Please wait a moment and try again.")

    if response.status_code == 400:
        logger.error("Brevo rejected transactional email payload with HTTP 400.")
        raise BrevoDeliveryError("Email delivery failed due to sender or recipient validation error.")

    logger.error("Brevo transactional email failed with status %s.", response.status_code)
    raise BrevoDeliveryError("Email delivery service encountered a temporary error. Please try again later.")
