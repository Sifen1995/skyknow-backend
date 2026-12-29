import asyncio
import json
import logging
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.config import settings

logger = logging.getLogger(__name__)


async def classify_document_with_llm(
    *,
    title: str,
    content_excerpt: str,
    org_units: list[tuple[UUID, str]],
    categories: list[tuple[UUID, str, UUID]],
) -> tuple[UUID, str, Decimal] | None:
    """Classify a document into an org unit and category via Gemini or OpenAI."""
    if not org_units:
        return None

    org_list = [{"id": str(uid), "name": uname} for uid, uname in org_units]
    cat_list = [
        {"name": cname, "organisation_unit_id": str(cuid)}
        for _, cname, cuid in categories
    ]
    prompt = (
        "Classify the following enterprise knowledge base document into the best "
        "matching organisation unit and category.\n"
        "Return ONLY valid JSON with keys: "
        '"organisation_unit_id" (UUID string from the list), '
        '"category_name" (string, reuse an existing category name if appropriate or propose a concise one), '
        'and "confidence" (float between 0.0 and 1.0).\n\n'
        f"Organisation Units:\n{json.dumps(org_list)}\n\n"
        f"Existing Categories:\n{json.dumps(cat_list)}\n\n"
        f"Document Title: {title}\n"
        f"Document Excerpt:\n{content_excerpt}"
    )

    raw_json: str | None = None
    try:
        if settings.GEMINI_API_KEY is not None:
            from google import genai

            client = genai.Client(api_key=settings.GEMINI_API_KEY.get_secret_value())
            response = await asyncio.to_thread(
                client.models.generate_content,
                model=settings.GEMINI_CHAT_MODEL,
                contents=prompt,
                config={"response_mime_type": "application/json"},
            )
            raw_json = response.text
        elif settings.OPENAI_API_KEY is not None:
            from openai import AsyncOpenAI

            oai_client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY.get_secret_value())
            completion: Any = await oai_client.chat.completions.create(
                model=settings.AI_DEFAULT_MODEL,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.1,
            )
            raw_json = completion.choices[0].message.content
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM classification failed, falling back: %s", exc)
        return None

    if not raw_json:
        return None

    try:
        parsed = json.loads(raw_json)
        matched_org_id = UUID(str(parsed["organisation_unit_id"]))
        valid_ids = {uid for uid, _ in org_units}
        if matched_org_id not in valid_ids:
            return None
        category_name = str(parsed.get("category_name") or "General").strip()[:150]
        raw_conf = float(parsed.get("confidence", 0.5))
        clamped_conf = max(0.0, min(1.0, raw_conf))
        return (
            matched_org_id,
            category_name or "General",
            Decimal(f"{clamped_conf:.2f}"),
        )
    except (ValueError, KeyError, TypeError):
        return None
