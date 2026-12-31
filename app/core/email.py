import logging

import httpx

logger = logging.getLogger(__name__)


async def send_email(
    *,
    to_email: str,
    to_name: str,
    subject: str,
    html_body: str,
    text_body: str,
    provider: str = "console",
    api_key: str = "",
    from_email: str = "noreply@localhost",
    from_name: str = "Knowledge Base",
) -> None:
    """Send a transactional email using the configured provider via httpx."""
    normalized_provider = provider.strip().lower()

    if normalized_provider == "console":
        logger.info(
            "EMAIL [console] to=%s <%s> subject=%r\n%s",
            to_name,
            to_email,
            subject,
            text_body,
        )
        return

    cleaned_key = api_key.strip()
    if not cleaned_key:
        raise RuntimeError(
            f"EMAIL_API_KEY must be configured when EMAIL_PROVIDER='{normalized_provider}'."
        )

    async with httpx.AsyncClient(timeout=15.0) as client:
        if normalized_provider == "brevo":
            resp = await client.post(
                "https://api.brevo.com/v3/smtp/email",
                headers={
                    "api-key": cleaned_key,
                    "Content-Type": "application/json",
                },
                json={
                    "sender": {
                        "name": from_name,
                        "email": from_email,
                    },
                    "to": [{"email": to_email, "name": to_name}],
                    "subject": subject,
                    "htmlContent": html_body,
                    "textContent": text_body,
                },
            )
            resp.raise_for_status()
            return

        if normalized_provider == "resend":
            resp = await client.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {cleaned_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "from": f"{from_name} <{from_email}>",
                    "to": [to_email],
                    "subject": subject,
                    "html": html_body,
                    "text": text_body,
                },
            )
            resp.raise_for_status()
            return

    raise ValueError(f"Unsupported EMAIL_PROVIDER: {normalized_provider!r}")
