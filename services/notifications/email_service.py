"""SMTP delivery for account verification and project invitations."""

import config as cfg

from datetime import datetime, timezone
from functools import partial
from email.message import EmailMessage
from html import escape
import os
import smtplib
import ssl

from babel.dates import format_datetime
from services.localization.i18n import get_ui_locale, gettext



# =============================================================================
# 01. Nội dung email xác minh tài khoản
# =============================================================================

def send_verification_code(email: str, code: str) -> None:
    """Send a short-lived sign-in verification code using configured SMTP."""
    locale = get_ui_locale()
    greeting = gettext("Hello,")
    expiry = gettext("This code expires in %(minutes)s minutes and can be used once.") % {
        "minutes": int(cfg.OTP_TTL.total_seconds() // 60),
    }
    ignore = gettext("If you did not request this code, you can ignore this email.")
    body = gettext("Your Tit Chatbot verification code is: %(code)s") % {"code": code}
    message = EmailMessage()
    message["Subject"] = gettext("Verification code | Tit Chatbot")
    message["To"] = email
    message.set_content("\n\n".join((greeting, body, expiry, ignore, gettext("Tit Chatbot team"))))
    message.add_alternative(
        f"""\
<!doctype html>
<html lang="{locale}">
  <body style="margin:0;padding:0;background:#f3f4f6;font-family:Arial,Helvetica,sans-serif;color:#202124;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f3f4f6;padding:32px 12px;">
      <tr><td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:520px;background:#ffffff;border:1px solid #e5e7eb;border-radius:14px;overflow:hidden;">
          <tr><td style="padding:24px 32px;background:#111827;color:#ffffff;">
            <div style="font-size:12px;letter-spacing:2px;text-transform:uppercase;color:#fca5a5;font-weight:700;">TIT CHATBOT</div>
            <div style="font-size:22px;line-height:1.3;font-weight:700;margin-top:8px;"> {escape(gettext("Verify your email address"))}</div>
          </td></tr>
          <tr><td style="padding:30px 32px 16px;font-size:15px;line-height:1.65;">
            <p style="margin:0 0 14px;">{escape(greeting)}</p>
            <p style="margin:0 0 22px;">{escape(gettext("Use the code below to finish signing in to Tit Chatbot:"))}</p>
            <div style="padding:18px 12px;text-align:center;background:#fff7f7;border:1px solid #fecaca;border-radius:10px;color:#b42332;font-size:32px;line-height:1.2;font-weight:700;letter-spacing:10px;">{escape(code)}</div>
            <p style="margin:18px 0 0;color:#4b5563;">{escape(expiry)}</p>
            <p style="margin:18px 0 0;color:#6b7280;font-size:13px;">{escape(ignore)}</p>
          </td></tr>
          <tr><td style="padding:18px 32px 24px;border-top:1px solid #f0f1f3;color:#6b7280;font-size:12px;line-height:1.5;">
            {escape(gettext("This email was sent automatically. Please do not reply."))}
          </td></tr>
        </table>
      </td></tr>
    </table>
  </body>
</html>
""",
        subtype="html",
    )

    _send_message(message)



# =============================================================================
# 02. Nội dung email mời Project
# =============================================================================

def send_project_invitation(
    email: str, project_name: str, inviter_name: str, role: str,
    invitation_url: str, expires_at: str, *, locale: str = cfg.DEFAULT_UI_LOCALE,
) -> None:
    """Send an invitation in the recipient's locale or the app default."""
    translate = partial(gettext, locale=locale)
    role_name = translate("Can edit") if role == "editor" else translate("Chat only")
    date_pattern = "dd/MM/yyyy HH:mm z" if locale == "vi" else "MMM d, yyyy, h:mm a z"
    deadline = format_datetime(
        datetime.fromisoformat(expires_at), date_pattern, tzinfo=timezone.utc, locale=locale,
    )
    heading = translate("Project invitation")
    invitation = translate("%(inviter)s invited you to join %(project)s on Tit Chatbot.") % {
        "inviter": inviter_name, "project": project_name,
    }
    access = translate("Access: %(role)s") % {"role": role_name}
    expiry = translate("Expires: %(deadline)s") % {"deadline": deadline}
    instructions = translate("Sign in with the invited account to accept or decline.")
    in_app = translate("You can also find the invitation in the Projects section of the app.")
    ignore = translate("If you were not expecting this invitation, you can ignore this email.")
    message = EmailMessage()
    message["Subject"] = translate("Project invitation | Tit Chatbot")
    message["To"] = email
    message.set_content("\n\n".join((invitation, f"{access}\n{expiry}", invitation_url, instructions, in_app, ignore)))
    message.add_alternative(f"""<!doctype html><html lang="{locale}"><body style="font-family:Arial,sans-serif;background:#f8f4f5;color:#241519;padding:24px;">
        <div style="max-width:520px;margin:auto;background:white;padding:28px;border-radius:14px;">
        <h2>{escape(heading)}</h2>
        <p>{escape(invitation)}</p>
        <p>{escape(access)}<br>{escape(expiry)}</p>
        <p style="margin:28px 0;"><a href="{escape(invitation_url, quote=True)}" style="display:inline-block;background:#c92038;color:white;padding:12px 20px;border-radius:8px;text-decoration:none;">{escape(translate("View invitation"))}</a></p>
        <p>{escape(instructions)}</p>
        <p style="font-size:12px;color:#665;">{escape(in_app)}</p>
        </div></body></html>""", subtype="html")
    _send_message(message)



# =============================================================================
# 03. Vận chuyển SMTP dùng chung
# =============================================================================

def _send_message(message: EmailMessage) -> None:
    host = os.getenv("SMTP_HOST")
    username = os.getenv("SMTP_USERNAME") or os.getenv("SMTP_EMAIL")
    password = os.getenv("SMTP_PASSWORD")
    sender = os.getenv("SMTP_FROM", username or "")
    if not host or not sender:
        raise RuntimeError("Email delivery is not configured. Set SMTP_HOST and SMTP_EMAIL (or SMTP_USERNAME). SMTP_FROM is optional.")
    port = int(os.getenv("SMTP_PORT", str(cfg.SMTP_PORT)))
    use_ssl = os.getenv("SMTP_USE_SSL", cfg.SMTP_SSL_DEFAULT).lower() in {"1", "true", "yes"}
    message["From"] = sender
    context = ssl.create_default_context()
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, context=context, timeout=cfg.SMTP_TIMEOUT_SECONDS) as smtp:
            if username and password:
                smtp.login(username, password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=cfg.SMTP_TIMEOUT_SECONDS) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            if username and password:
                smtp.login(username, password)
            smtp.send_message(message)
