# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from typing import Optional
from datetime import datetime
from pathlib import Path
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import logging
import re
import ssl
from settings import settings

log = logging.getLogger(__name__)

# ---------------------------------------------------------
# Configuration (from Pydantic settings)
# ---------------------------------------------------------

FROM_ADDRESS = settings.pviz_from_email or "mikemc@pvizgenerator.com"

EMAIL_MODE = (settings.pviz_email_mode or "console").lower()
EMAIL_OUTPUT_DIR = settings.pviz_email_output_dir or "./emails_out"

SMTP_HOST = settings.pviz_smtp_host
SMTP_PORT = settings.pviz_smtp_port or 2525
SMTP_USERNAME = settings.pviz_smtp_username
SMTP_PASSWORD = settings.pviz_smtp_password
SMTP_USE_TLS = bool(settings.pviz_smtp_use_tls)


# ---------------------------------------------------------
# HTML Email Templates
# ---------------------------------------------------------

def _html_wrapper(content: str) -> str:
    """Wrap email content in professional HTML template."""
    return f'''
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
    </head>
    <body style="margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif; background-color: #f3f4f6;">
        <table width="100%" cellpadding="0" cellspacing="0" style="background-color: #f3f4f6; padding: 40px 0;">
            <tr>
                <td align="center">
                    <table width="600" cellpadding="0" cellspacing="0" style="background-color: #ffffff; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1);">
                        <!-- Header -->
                        <tr>
                            <td style="padding: 40px 40px 20px; text-align: center; border-bottom: 1px solid #e5e7eb;">
                                <h1 style="margin: 0; color: #10b981; font-size: 24px; font-weight: 600;">PViz</h1>
                            </td>
                        </tr>
                        
                        <!-- Content -->
                        <tr>
                            <td style="padding: 40px; color: #374151; font-size: 16px; line-height: 1.6;">
                                {content}
                            </td>
                        </tr>
                        
                        <!-- Footer -->
                        <tr>
                            <td style="padding: 20px 40px; background-color: #f9fafb; border-top: 1px solid #e5e7eb; text-align: center; color: #6b7280; font-size: 12px;">
                                <p style="margin: 0 0 10px;">
                                    © 2026 PViz. Free software under the AGPL-3.0.
                                </p>
                                <p style="margin: 0;">
                                    <a href="https://pvizgenerator.com" style="color: #10b981; text-decoration: none;">pvizgenerator.com</a>
                                </p>
                            </td>
                        </tr>
                    </table>
                </td>
            </tr>
        </table>
    </body>
    </html>
    '''


def _button(text: str, url: str, color: str = "#10b981") -> str:
    """Generate HTML button."""
    return f'''
    <table cellpadding="0" cellspacing="0" style="margin: 20px 0;">
        <tr>
            <td style="border-radius: 6px; background-color: {color};">
                <a href="{url}" 
                   style="display: inline-block; padding: 14px 28px; color: #ffffff; 
                          text-decoration: none; font-weight: 600; font-size: 16px;">
                    {text}
                </a>
            </td>
        </tr>
    </table>
    '''


# ---------------------------------------------------------
# Core email dispatch
# ---------------------------------------------------------

def _send_console(to_email: str, subject: str, body_text: str, body_html: Optional[str] = None) -> None:
    """Print email to console (dev mode)."""
    print("\n====== EMAIL OUT (console mode) ======")
    print(f"To: {to_email}")
    print(f"From: {FROM_ADDRESS}")
    print(f"Subject: {subject}")
    print("\n--- TEXT VERSION ---")
    print(body_text)
    if body_html:
        print("\n--- HTML VERSION ---")
        print(body_html)
    print("=====================================\n")


def _send_file(to_email: str, subject: str, body_text: str, body_html: Optional[str] = None) -> None:
    """Save email to file (testing mode)."""
    Path(EMAIL_OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
    timestamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    filename = f"{timestamp}-{to_email.replace('@', '_at_')}.html"
    path = Path(EMAIL_OUTPUT_DIR) / filename

    with open(path, "w", encoding="utf-8") as f:
        f.write(f"To: {to_email}\n")
        f.write(f"From: {FROM_ADDRESS}\n")
        f.write(f"Subject: {subject}\n\n")
        f.write("=== TEXT VERSION ===\n\n")
        f.write(body_text)
        if body_html:
            f.write("\n\n=== HTML VERSION ===\n\n")
            f.write(body_html)

    log.info(f"Email saved to {path}")


def _send_smtp(to_email: str, subject: str, body_text: str, body_html: Optional[str] = None) -> None:
    if not SMTP_HOST or not SMTP_USERNAME or not SMTP_PASSWORD:
        raise RuntimeError("SMTP is not fully configured. Check environment variables.")

    msg = MIMEMultipart('alternative')
    msg["Subject"] = subject
    msg["From"] = FROM_ADDRESS
    msg["To"] = to_email

    msg.attach(MIMEText(body_text, 'plain'))
    if body_html:
        msg.attach(MIMEText(body_html, 'html'))

    timeout = 15
    context = ssl.create_default_context()

    try:
        # If you switch to port 465, you want SMTP_SSL (implicit TLS)
        if int(SMTP_PORT) == 465:
            server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=timeout, context=context)
            server.ehlo()
        else:
            server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=timeout)
            server.ehlo()
            if SMTP_USE_TLS:
                server.starttls(context=context)
                server.ehlo()

        server.login(SMTP_USERNAME, SMTP_PASSWORD)
        server.sendmail(FROM_ADDRESS, [to_email], msg.as_string())
        server.quit()

        log.info("Email sent successfully to %s", to_email)
    except Exception:
        log.exception("Failed sending SMTP email to %s", to_email)
        raise


def _dispatch_email(to_email: str, subject: str, body_text: str, body_html: Optional[str] = None) -> None:
    """Dispatch email via configured method."""
    try:
        if EMAIL_MODE == "console":
            _send_console(to_email, subject, body_text, body_html)
        elif EMAIL_MODE == "file":
            _send_file(to_email, subject, body_text, body_html)
        elif EMAIL_MODE == "smtp":
            _send_smtp(to_email, subject, body_text, body_html)
        else:
            raise RuntimeError(f"Unknown pviz_email_mode: {EMAIL_MODE}")
    except Exception as e:
        # The recipient and the content stay out of the log (PVIZ-RELAUNCH-009).
        log.error("email dispatch failed (mode=%s, error=%s)", EMAIL_MODE, type(e).__name__)
        raise


# ---------------------------------------------------------
# Public API — Email verification
# ---------------------------------------------------------

def send_verification_email(to_email: str, verification_url: str) -> None:
    """Send email verification link."""
    subject = "Verify your PViz account"
    
    # Plain text version
    body_text = (
        f"Hi,\n\n"
        f"Please verify your email address to activate your PViz account.\n\n"
        f"Open the link below and choose your password there:\n"
        f"{verification_url}\n\n"
        f"This link will expire in 24 hours. If you did not create an account, "
        f"you can safely ignore this email.\n\n"
        f"Thanks,\n"
        f"The PViz Team"
    )
    
    # HTML version
    body_html = _html_wrapper(f'''
        <h2 style="color: #111827; font-size: 20px; margin: 0 0 20px;">Welcome to PViz!</h2>
        <p style="margin: 0 0 20px;">Please verify your email address to activate your account. You will choose your password when you open the link.</p>
        {_button("Verify Email", verification_url)}
        <p style="margin: 20px 0; color: #6b7280; font-size: 14px;">
            Or copy this link:<br>
            <a href="{verification_url}" style="color: #10b981; word-break: break-all;">{verification_url}</a>
        </p>
        <p style="margin: 20px 0 0; color: #9ca3af; font-size: 12px;">
            This link expires in 24 hours. If you didn't create an account, you can safely ignore this email.
        </p>
    ''')
    
    _dispatch_email(to_email, subject, body_text, body_html)


def send_account_exists_email(to_email: str, login_url: str, reset_url: str) -> None:
    """Someone tried to create an account with an address that already has one. Sent instead
    of an error, so the sign-up form does not reveal which addresses are registered. It
    carries no verification link: an account registered by someone else must not become
    usable by its owner without a password reset."""
    subject = "Sign-up attempt for your PViz account"
    body_text = (
        f"Hi,\n\n"
        f"Someone (possibly you) tried to create a PViz account with this email address, "
        f"but an account already exists for it.\n\n"
        f"To sign in: {login_url}\n"
        f"Forgot the password, or did not create this account? Reset the password: {reset_url}\n\n"
        f"If this was not you, you can ignore this email; no new account was created.\n\n"
        f"Thanks,\n"
        f"The PViz Team"
    )
    body_html = _html_wrapper(f'''
        <h2 style="color: #111827; font-size: 20px; margin: 0 0 20px;">You already have a PViz account</h2>
        <p style="margin: 0 0 20px;">Someone (possibly you) tried to create a PViz account with this email address,
        but an account already exists for it. No new account was created.</p>
        {_button("Sign in", login_url)}
        <p style="margin: 20px 0; color: #6b7280; font-size: 14px;">
            Forgot the password, or did not create this account?
            <a href="{reset_url}" style="color: #047857;">Reset the password</a>.
        </p>
        <p style="margin: 20px 0 0; color: #6b7280; font-size: 12px;">
            If this was not you, you can ignore this email.
        </p>
    ''')
    _dispatch_email(to_email, subject, body_text, body_html)


# ---------------------------------------------------------
# Public API — Password reset
# ---------------------------------------------------------

def send_password_reset_email(to_email: str, reset_url: str) -> None:
    """Send password reset link."""
    subject = "Reset your PViz password"
    
    # Plain text version
    body_text = (
        f"Hi,\n\n"
        f"We received a request to reset your PViz password.\n\n"
        f"Use this link to choose a new password:\n"
        f"{reset_url}\n\n"
        f"This link expires in 1 hour. If you did not request this, "
        f"you can safely ignore this email.\n\n"
        f"Thanks,\n"
        f"The PViz Team"
    )
    
    # HTML version
    body_html = _html_wrapper(f'''
        <h2 style="color: #111827; font-size: 20px; margin: 0 0 20px;">Password Reset Request</h2>
        <p style="margin: 0 0 20px;">We received a request to reset your password.</p>
        {_button("Reset Password", reset_url)}
        <p style="margin: 20px 0; color: #6b7280; font-size: 14px;">
            Or copy this link:<br>
            <a href="{reset_url}" style="color: #10b981; word-break: break-all;">{reset_url}</a>
        </p>
        <p style="margin: 20px 0 0; color: #9ca3af; font-size: 12px;">
            This link expires in 1 hour. If you didn't request this, you can safely ignore this email.
        </p>
    ''')
    
    _dispatch_email(to_email, subject, body_text, body_html)


# ---------------------------------------------------------
# Public API — Job completion (CRITICAL FOR PRODUCT)
# ---------------------------------------------------------

def job_page_url(job_id: str) -> str:
    """The job's page in the app (frontend route /jobs/<id>), under PVIZ_APP_FRONT_URL."""
    return f"{(settings.pviz_app_front_url or '').rstrip('/')}/jobs/{job_id}"


def send_job_complete_email(
    to_email: str,
    job_id: str,
    job_url: str,
    expires_at: Optional[datetime] = None,
) -> None:
    """Job completion notification. It links to the job's PAGE in the app (sign-in required), never
    to a presigned download URL: mail is stored, forwarded and scanned, and a presigned link gives
    the bundle to whoever holds it (REMEDIATION Phase 2, item 4)."""
    subject = f"Your PViz analysis is ready (Job {job_id})"
    jobs_url = job_url.rsplit("/", 1)[0]
    kept = f"Results are kept until {expires_at:%Y-%m-%d}." if expires_at is not None else \
        "Results are kept for a limited time."
    download_url = job_url          # the name the template below uses for the button and the link

    # Plain text version
    body_text = (
        f"Hi,\n\n"
        f"Great news! Your code analysis (Job ID: {job_id}) has completed successfully.\n\n"
        f"Open the job to view and download your results (sign-in required):\n"
        f"{job_url}\n\n"
        f"{kept}\n\n"
        f"Thanks for using PViz!\n"
        f"The PViz Team"
    )

    # HTML version
    body_html = _html_wrapper(f'''
        <h2 style="color: #111827; font-size: 20px; margin: 0 0 20px;">
            ✅ Your Analysis is Ready!
        </h2>
        <p style="margin: 0 0 20px;">
            Your code analysis (Job ID: <code style="background: #f3f4f6; padding: 2px 6px; border-radius: 4px;">{job_id}</code>) 
            has completed successfully.
        </p>
        {_button("View Results", download_url, "#10b981")}
        <p style="margin: 20px 0; color: #6b7280; font-size: 14px;">
            Or copy this link:<br>
            <a href="{download_url}" style="color: #10b981; word-break: break-all;">{download_url}</a>
        </p>
        <div style="margin: 30px 0; padding: 15px; background-color: #fef3c7; border-left: 4px solid #f59e0b; border-radius: 4px;">
            <p style="margin: 0; color: #92400e; font-size: 14px;">
                <strong>{kept}</strong><br>
                Sign in to download them from the job's page or from your 
                <a href="{jobs_url}" style="color: #92400e; text-decoration: underline;">jobs dashboard</a>.
            </p>
        </div>
    ''')
    
    _dispatch_email(to_email, subject, body_text, body_html)
