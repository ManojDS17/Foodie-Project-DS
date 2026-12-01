import os
import logging
import smtplib
import html
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any, Callable, Optional
from urllib.parse import quote_plus
from dotenv import load_dotenv

# Multi-tier environment configuration:
# 1. First priority: Live system environment (standard in production, Docker, ECS, Kubernetes)
# 2. Second priority: Root directory .env (standard fullstack dev)
# 3. Third priority: backend/.env subfolder (nested development fallback)
load_dotenv()
if not os.getenv("SMTP_USER") or not os.getenv("SMTP_PASSWORD"):
    backend_env_path = os.path.join(os.path.dirname(__file__), ".env")
    if os.path.exists(backend_env_path):
        load_dotenv(backend_env_path)

logger = logging.getLogger("foodie.email")


def get_smtp_config() -> dict:
    """Resolve SMTP and frontend configuration dynamically, supporting cloud environments and local dev."""
    return {
        "host": os.getenv("SMTP_HOST", "smtp-relay.brevo.com"),
        "port": int(os.getenv("SMTP_PORT", "587")),
        "user": os.getenv("SMTP_USER", "").strip(),
        "password": os.getenv("SMTP_PASSWORD", "").strip(),
        "from_email": os.getenv("SMTP_FROM_EMAIL", "").strip(),
        "from_name": os.getenv("SMTP_FROM_NAME", "Foodie Platform").strip(),
        "frontend_url": os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/"),
    }

def is_smtp_configured() -> bool:
    cfg = get_smtp_config()
    return bool(cfg["host"] and cfg["user"] and cfg["password"] and cfg["from_email"])


def dispatch_email_in_background(
    sender_fn: Callable[..., dict],
    context_label: str,
    **kwargs: Any,
) -> None:
    """Invoke an email sender inside FastAPI BackgroundTasks and log failures clearly."""
    try:
        result = sender_fn(**kwargs)
        if not result.get("sent"):
            logger.error(
                "[%s] SMTP delivery failed for recipient=%s: %s",
                context_label,
                kwargs.get("to_email", "unknown"),
                result.get("error", "unknown SMTP error"),
            )
    except Exception as exc:
        logger.exception(
            "[%s] Unexpected exception delivering email to %s: %s",
            context_label,
            kwargs.get("to_email", "unknown"),
            exc,
        )

def _dispatch_mime_email(to_email: str, subject: str, plain_content: str, html_content: str) -> dict:
    cfg = get_smtp_config()
    if not is_smtp_configured():
        logger.info("[SMTP Simulation] To: %s | Subject: %s", to_email, subject)
        return {"sent": True, "method": "simulated"}

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = Header(subject, "utf-8")
        msg["From"] = formataddr((str(Header(cfg["from_name"], "utf-8")), cfg["from_email"]))
        msg["To"] = to_email
        msg["Reply-To"] = cfg["from_email"]
        msg["MIME-Version"] = "1.0"

        part_plain = MIMEText(plain_content, "plain", "utf-8")
        part_html = MIMEText(html_content, "html", "utf-8")
        msg.attach(part_plain)
        msg.attach(part_html)

        is_ssl = (cfg["port"] == 465)
        server_class = smtplib.SMTP_SSL if is_ssl else smtplib.SMTP
        with server_class(cfg["host"], cfg["port"], timeout=15) as server:
            if not is_ssl:
                server.starttls()
            server.login(cfg["user"], cfg["password"])
            server.send_message(msg)

        logger.info("[Brevo SMTP] Successfully delivered email to %s", to_email)
        return {"sent": True, "method": "smtp"}
    except Exception as e:
        logger.error("[Brevo SMTP ERROR] Failed sending to %s: %s", to_email, e)
        return {"sent": False, "method": "smtp", "error": str(e)}

def send_password_reset_email(to_email: str, token: str, recipient_name: str = "") -> dict:
    frontend_url = get_smtp_config()["frontend_url"]
    reset_url = f"{frontend_url}/login?view=reset&token={token}&email={quote_plus(to_email)}"
    display_name = recipient_name.strip() if recipient_name and recipient_name.strip() else to_email.split('@')[0]
    subject = "Reset your Foodie Dashboard password"

    esc_display_name = html.escape(display_name)
    esc_to_email = html.escape(to_email)
    esc_reset_url = html.escape(reset_url)

    plain_content = f"""Hello {display_name},

We received a request to reset the password for your Foodie account associated with {to_email}.

Click the link below to choose a new password:
{reset_url}

This password reset link will expire in 30 minutes for your security.
If you did not request a password reset, you can safely ignore this email.

Foodie Platform
PowerTech Energy Pty Ltd
"""

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{subject}</title>
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #F8F9FA; margin: 0; padding: 40px 20px;">
    <table align="center" border="0" cellpadding="0" cellspacing="0" width="100%" style="max-width: 560px; background-color: #FFFFFF; border-radius: 12px; border: 1px solid #E3E4E6; box-shadow: 0 4px 12px rgba(0,0,0,0.05); overflow: hidden;">
        <tr>
            <td style="padding: 28px 32px; border-bottom: 1px solid #F3F4F6;">
                <span style="font-size: 22px; font-weight: 800; color: #171717; letter-spacing: -0.5px;">FOODIE</span>
                <span style="font-size: 11px; font-weight: 700; color: #E32032; text-transform: uppercase; margin-left: 8px; padding-left: 8px; border-left: 1px solid #D1D5DB;">PowerTech Energy</span>
            </td>
        </tr>
        <tr>
            <td style="padding: 32px;">
                <h2 style="font-size: 20px; font-weight: 700; color: #111827; margin: 0 0 12px 0;">Reset your password</h2>
                <p style="font-size: 14px; color: #4B5563; line-height: 1.6; margin: 0 0 24px 0;">
                    Hello <strong>{esc_display_name}</strong>,<br><br>
                    We received a request to reset the password for your account associated with <strong>{esc_to_email}</strong>. Click the button below to choose a new password:
                </p>
                <table border="0" cellpadding="0" cellspacing="0" style="margin: 28px 0;">
                    <tr>
                        <td align="center" style="border-radius: 8px; background-color: #E32032;">
                            <a href="{esc_reset_url}" target="_blank" style="font-size: 14px; font-weight: 700; color: #FFFFFF; text-decoration: none; padding: 12px 28px; border-radius: 8px; display: inline-block; background-color: #E32032;">
                                Set a new password
                            </a>
                        </td>
                    </tr>
                </table>
                <p style="font-size: 12px; color: #6B7280; line-height: 1.5; margin: 20px 0 0 0;">
                    This password reset link will expire in <strong>30 minutes</strong> for your security.<br>
                    If you did not request a password reset, you can safely ignore this email.
                </p>
                <hr style="border: 0; border-top: 1px solid #E5E7EB; margin: 28px 0 20px 0;">
                <p style="font-size: 11px; color: #9CA3AF; line-height: 1.4; margin: 0;">
                    If the button does not work, copy and paste this link into your browser:<br>
                    <a href="{esc_reset_url}" style="color: #E32032; word-break: break-all;">{esc_reset_url}</a>
                </p>
            </td>
        </tr>
        <tr>
            <td style="padding: 20px 32px; background-color: #F9FAFB; border-top: 1px solid #F3F4F6; text-align: center;">
                <p style="font-size: 11px; color: #9CA3AF; margin: 0;">
                    &copy; 2026 PowerTech Energy Pty Ltd. All rights reserved.
                </p>
            </td>
        </tr>
    </table>
</body>
</html>"""

    result = _dispatch_mime_email(to_email, subject, plain_content, html_content)
    result["reset_url"] = reset_url
    return result

def send_client_welcome_email(
    to_email: str,
    company_name: str,
    client_code: str,
    recipient_name: str = "",
    reset_token: Optional[str] = None
) -> dict:
    frontend_url = get_smtp_config()["frontend_url"]
    if reset_token:
        setup_url = f"{frontend_url}/login?view=reset&token={quote_plus(reset_token)}&email={quote_plus(to_email)}"
    else:
        setup_url = f"{frontend_url}/login?first_login=true"
    display_name = recipient_name.strip() if recipient_name and recipient_name.strip() else to_email.split('@')[0]
    subject = f"Welcome to Foodie Platform - Set Up Your Account for {company_name}"

    esc_display_name = html.escape(display_name)
    esc_company_name = html.escape(company_name)
    esc_to_email = html.escape(to_email)
    esc_setup_url = html.escape(setup_url)

    plain_content = f"""Hello {display_name},

Welcome to the Foodie Platform! Your client organization {company_name} ({client_code}) has been set up successfully.

Your Site Administrator account details:
  - Portal URL: {frontend_url}/login
  - Email: {to_email}
  - Role: Site Administrator

Use the one-time setup link below to choose your password and activate your account (valid for 7 days):
{setup_url}

Foodie Platform
PowerTech Energy Pty Ltd
"""

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{subject}</title>
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #F8F9FA; margin: 0; padding: 40px 20px;">
    <table align="center" border="0" cellpadding="0" cellspacing="0" width="100%" style="max-width: 580px; background-color: #FFFFFF; border-radius: 12px; border: 1px solid #E3E4E6; box-shadow: 0 4px 12px rgba(0,0,0,0.05); overflow: hidden;">
        <tr>
            <td style="padding: 28px 32px; border-bottom: 1px solid #F3F4F6;">
                <span style="font-size: 22px; font-weight: 800; color: #171717; letter-spacing: -0.5px;">FOODIE</span>
                <span style="font-size: 11px; font-weight: 700; color: #E32032; text-transform: uppercase; margin-left: 8px; padding-left: 8px; border-left: 1px solid #D1D5DB;">PowerTech Energy</span>
            </td>
        </tr>
        <tr>
            <td style="padding: 32px;">
                <h2 style="font-size: 20px; font-weight: 700; color: #111827; margin: 0 0 12px 0;">Welcome to Foodie Platform</h2>
                <p style="font-size: 14px; color: #4B5563; line-height: 1.6; margin: 0 0 20px 0;">
                    Hello <strong>{esc_display_name}</strong>,<br><br>
                    Your organization account for <strong>{esc_company_name}</strong> has been created on the Foodie Platform. Complete your <strong>Site Administrator</strong> setup using the secure link below:
                </p>

                <table border="0" cellpadding="0" cellspacing="0" width="100%" style="background-color: #F9FAFB; border: 1px solid #E5E7EB; border-radius: 10px; margin: 20px 0; padding: 18px 22px;">
                    <tr>
                        <td style="padding: 6px 0; font-size: 13px; color: #6B7280; width: 110px;">Portal:</td>
                        <td style="padding: 6px 0; font-size: 13px; color: #111827; font-weight: 600;">{esc_setup_url}</td>
                    </tr>
                    <tr>
                        <td style="padding: 6px 0; font-size: 13px; color: #6B7280;">Email:</td>
                        <td style="padding: 6px 0; font-size: 13px; color: #111827; font-weight: 600; font-family: monospace;">{esc_to_email}</td>
                    </tr>
                    <tr>
                        <td style="padding: 6px 0; font-size: 13px; color: #6B7280;">Role:</td>
                        <td style="padding: 6px 0; font-size: 13px; color: #111827; font-weight: 600;">Site Administrator</td>
                    </tr>
                </table>

                <table border="0" cellpadding="0" cellspacing="0" style="margin: 28px 0 20px 0;">
                    <tr>
                        <td align="center" style="border-radius: 8px; background-color: #E32032;">
                            <a href="{esc_setup_url}" target="_blank" style="font-size: 14px; font-weight: 700; color: #FFFFFF; text-decoration: none; padding: 13px 30px; border-radius: 8px; display: inline-block; background-color: #E32032;">
                                Set Password &amp; Sign In
                            </a>
                        </td>
                    </tr>
                </table>

                <p style="font-size: 12px; color: #6B7280; line-height: 1.5; margin: 16px 0 0 0;">
                    For your security, passwords are never sent via email. This one-time setup link is valid for <strong>7 days</strong>.
                </p>
                <hr style="border: 0; border-top: 1px solid #E5E7EB; margin: 24px 0 18px 0;">
                <p style="font-size: 11px; color: #9CA3AF; line-height: 1.4; margin: 0;">
                    If the button does not work, copy and paste this link into your browser:<br>
                    <a href="{esc_setup_url}" style="color: #E32032; word-break: break-all;">{esc_setup_url}</a>
                </p>
            </td>
        </tr>
        <tr>
            <td style="padding: 18px 32px; background-color: #F9FAFB; border-top: 1px solid #F3F4F6; text-align: center;">
                <p style="font-size: 11px; color: #9CA3AF; margin: 0;">
                    &copy; 2026 PowerTech Energy Pty Ltd. All rights reserved.
                </p>
            </td>
        </tr>
    </table>
</body>
</html>"""

    result = _dispatch_mime_email(to_email, subject, plain_content, html_content)
    result["login_url"] = setup_url
    return result

def send_operator_welcome_email(
    to_email: str,
    company_name: str,
    client_code: str,
    recipient_name: str = "",
    reset_token: Optional[str] = None,
    raw_password: Optional[str] = None,
) -> dict:
    frontend_url = get_smtp_config()["frontend_url"]
    if not raw_password and reset_token:
        setup_url = f"{frontend_url}/login?view=reset&token={quote_plus(reset_token)}&email={quote_plus(to_email)}"
        action_label = "Set Password &amp; Sign In"
    else:
        setup_url = f"{frontend_url}/login?first_login=true"
        action_label = "Sign In to Foodie"

    display_name = recipient_name.strip() if recipient_name and recipient_name.strip() else to_email.split('@')[0]
    subject = f"Welcome to Foodie Platform - Set Up Your Operator Account for {company_name}"

    esc_display_name = html.escape(display_name)
    esc_company_name = html.escape(company_name)
    esc_to_email = html.escape(to_email)
    esc_raw_password = html.escape(raw_password) if raw_password else ""
    esc_setup_url = html.escape(setup_url)

    if raw_password:
        plain_password_block = f"  - Password: {raw_password}\n"
        html_password_row = f"""
                    <tr>
                        <td style="padding: 6px 0; font-size: 13px; color: #6B7280;">Password:</td>
                        <td style="padding: 6px 0; font-size: 13px; color: #E32032; font-weight: 700; font-family: monospace;">{esc_raw_password}</td>
                    </tr>"""
        footer_note = "Upon your first sign in, you will be prompted to set your personal permanent password."
    else:
        plain_password_block = ""
        html_password_row = ""
        footer_note = "For your security, passwords are never sent via email. This one-time setup link is valid for <strong>7 days</strong>."

    plain_content = f"""Hello {display_name},

Welcome to the Foodie Platform! You have been registered as a Facility Operator for {company_name} ({client_code}).

Your Operator account details:
  - Portal URL: {frontend_url}/login
  - Email: {to_email}
{plain_password_block}  - Role: Facility Operator
  - Assigned Client: {company_name}

Use the setup link below to continue:
{setup_url}

Foodie Platform
PowerTech Energy Pty Ltd
"""

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{subject}</title>
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #F8F9FA; margin: 0; padding: 40px 20px;">
    <table align="center" border="0" cellpadding="0" cellspacing="0" width="100%" style="max-width: 580px; background-color: #FFFFFF; border-radius: 12px; border: 1px solid #E3E4E6; box-shadow: 0 4px 12px rgba(0,0,0,0.05); overflow: hidden;">
        <tr>
            <td style="padding: 28px 32px; border-bottom: 1px solid #F3F4F6;">
                <span style="font-size: 22px; font-weight: 800; color: #171717; letter-spacing: -0.5px;">FOODIE</span>
                <span style="font-size: 11px; font-weight: 700; color: #E32032; text-transform: uppercase; margin-left: 8px; padding-left: 8px; border-left: 1px solid #D1D5DB;">PowerTech Energy</span>
            </td>
        </tr>
        <tr>
            <td style="padding: 32px;">
                <h2 style="font-size: 20px; font-weight: 700; color: #111827; margin: 0 0 12px 0;">Welcome to Foodie Platform</h2>
                <p style="font-size: 14px; color: #4B5563; line-height: 1.6; margin: 0 0 20px 0;">
                    Hello <strong>{esc_display_name}</strong>,<br><br>
                    You have been onboarded as a <strong>Facility Operator</strong> for <strong>{esc_company_name}</strong>. Use the link below to access your account:
                </p>

                <table border="0" cellpadding="0" cellspacing="0" width="100%" style="background-color: #F9FAFB; border: 1px solid #E5E7EB; border-radius: 10px; margin: 20px 0; padding: 18px 22px;">
                    <tr>
                        <td style="padding: 6px 0; font-size: 13px; color: #6B7280; width: 110px;">Portal:</td>
                        <td style="padding: 6px 0; font-size: 13px; color: #111827; font-weight: 600;">{esc_setup_url}</td>
                    </tr>
                    <tr>
                        <td style="padding: 6px 0; font-size: 13px; color: #6B7280;">Email:</td>
                        <td style="padding: 6px 0; font-size: 13px; color: #111827; font-weight: 600; font-family: monospace;">{esc_to_email}</td>
                    </tr>{html_password_row}
                    <tr>
                        <td style="padding: 6px 0; font-size: 13px; color: #6B7280;">Role:</td>
                        <td style="padding: 6px 0; font-size: 13px; color: #111827; font-weight: 600;">Facility Operator</td>
                    </tr>
                    <tr>
                        <td style="padding: 6px 0; font-size: 13px; color: #6B7280;">Client:</td>
                        <td style="padding: 6px 0; font-size: 13px; color: #111827; font-weight: 600;">{esc_company_name}</td>
                    </tr>
                </table>

                <table border="0" cellpadding="0" cellspacing="0" style="margin: 28px 0 20px 0;">
                    <tr>
                        <td align="center" style="border-radius: 8px; background-color: #E32032;">
                            <a href="{esc_setup_url}" target="_blank" style="font-size: 14px; font-weight: 700; color: #FFFFFF; text-decoration: none; padding: 13px 30px; border-radius: 8px; display: inline-block; background-color: #E32032;">
                                {action_label}
                            </a>
                        </td>
                    </tr>
                </table>

                <p style="font-size: 12px; color: #6B7280; line-height: 1.5; margin: 16px 0 0 0;">
                    {footer_note}
                </p>
                <hr style="border: 0; border-top: 1px solid #E5E7EB; margin: 24px 0 18px 0;">
                <p style="font-size: 11px; color: #9CA3AF; line-height: 1.4; margin: 0;">
                    If the button does not work, copy and paste this link into your browser:<br>
                    <a href="{esc_setup_url}" style="color: #E32032; word-break: break-all;">{esc_setup_url}</a>
                </p>
            </td>
        </tr>
        <tr>
            <td style="padding: 18px 32px; background-color: #F9FAFB; border-top: 1px solid #F3F4F6; text-align: center;">
                <p style="font-size: 11px; color: #9CA3AF; margin: 0;">
                    &copy; 2026 PowerTech Energy Pty Ltd. All rights reserved.
                </p>
            </td>
        </tr>
    </table>
</body>
</html>"""

    result = _dispatch_mime_email(to_email, subject, plain_content, html_content)
    result["login_url"] = setup_url
    return result
