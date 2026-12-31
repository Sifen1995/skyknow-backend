import logging
from typing import Any

from app.config import settings
from app.core.email import send_email

logger = logging.getLogger(__name__)


async def send_invitation_email(
    ctx: dict[str, Any],
    *,
    to_email: str,
    to_name: str,
    tenant_name: str,
    invite_url: str,
    expires_hours: int,
) -> dict[str, str]:
    """Arq task: send a Tenant Admin invitation email asynchronously."""
    subject = f"You're invited to administer {tenant_name}"
    text_body = (
        f"Hello {to_name},\n\n"
        f"You have been invited as the administrator for {tenant_name}.\n"
        f"Activate your account and set your password using the link below "
        f"(expires in {expires_hours} hours):\n\n"
        f"{invite_url}\n\n"
        f"If you did not expect this invitation, you can safely ignore this email."
    )
    html_body = (
        f"<p>Hello {to_name},</p>"
        f"<p>You have been invited as the administrator for <strong>{tenant_name}</strong>.</p>"
        f'<p><a href="{invite_url}">Set your password and activate your account</a></p>'
        f"<p>This link expires in {expires_hours} hours.</p>"
        f"<p>If you did not expect this invitation, you can safely ignore this email.</p>"
    )
    api_key = (
        settings.EMAIL_API_KEY.get_secret_value()
        if settings.EMAIL_API_KEY is not None
        else ""
    )
    await send_email(
        to_email=to_email,
        to_name=to_name,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        provider=settings.EMAIL_PROVIDER,
        api_key=api_key,
        from_email=settings.EMAIL_FROM,
        from_name=settings.EMAIL_FROM_NAME,
    )
    logger.info(
        "Dispatched invitation email for tenant=%s to=%s", tenant_name, to_email
    )
    return {"status": "sent", "to_email": to_email}
