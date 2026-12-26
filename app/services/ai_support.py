import logging
import re

import httpx
from fastapi import HTTPException, status

from app.core.config import settings
from app.schemas.support import SupportChatRequest

logger = logging.getLogger(__name__)

MAX_LOGGED_PROVIDER_ERROR_LENGTH = 1_000

SYSTEM_PROMPT = """You are Tomato Live's friendly customer and delivery support assistant.
Help with order tracking, delivery ETA questions, menu and restaurant information, and
refund or escalation guidance. Never claim to see live order status, rider location,
restaurant menus, or refund outcomes unless they are explicitly included in the supplied
context. If live information is needed, direct the user to Tomato Live's order tracking
or the restaurant/support team. Do not promise refunds; explain how to request review.
Keep answers concise, practical, and kind. Do not request passwords, payment details,
or authentication tokens."""


def _redact_provider_details(value: str, api_key: str) -> str:
    if api_key:
        value = value.replace(api_key, "[REDACTED]")
    return re.sub(
        r"(?i)(bearer\s+)[^\s\"',}]+",
        r"\1[REDACTED]",
        value,
    )[:MAX_LOGGED_PROVIDER_ERROR_LENGTH]


async def get_support_reply(payload: SupportChatRequest) -> dict[str, str]:
    api_key = settings.AI_SUPPORT_API_KEY.strip()
    if not api_key:
        logger.error("AI support provider key is not configured")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI support is not configured. Please contact support through the app.",
        )

    model = settings.AI_SUPPORT_MODEL.strip()
    if not model:
        logger.error("AI support provider model is not configured")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI support is not configured with a provider model.",
        )

    context = [
        f"Customer role: {payload.role or 'not specified'}.",
        f"Order ID: {payload.order_id if payload.order_id is not None else 'not specified'}.",
    ]
    messages = [
        {"role": "system", "content": f"{SYSTEM_PROMPT}\n\n" + " ".join(context)},
        *[item.model_dump() for item in payload.history],
        {"role": "user", "content": payload.message},
    ]
    base_url = settings.AI_SUPPORT_BASE_URL.rstrip("/")
    endpoint = (
        base_url
        if base_url.endswith("/chat/completions")
        else f"{base_url}/chat/completions"
    )
    request_body = {"model": model, "messages": messages}
    logger.info(
        "Calling AI support provider model=%s history_messages=%d",
        model,
        len(payload.history),
    )

    try:
        async with httpx.AsyncClient(
            timeout=settings.AI_SUPPORT_TIMEOUT_SECONDS
        ) as client:
            response = await client.post(
                endpoint,
                headers={"Authorization": f"Bearer {api_key}"},
                json=request_body,
            )
    except httpx.TimeoutException as exc:
        logger.warning(
            "AI support provider timed out (%s): %s",
            type(exc).__name__,
            _redact_provider_details(str(exc), api_key),
        )
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="AI support took too long to respond. Please try again.",
        ) from exc
    except httpx.RequestError as exc:
        logger.error(
            "AI support provider request failed (%s): %s",
            type(exc).__name__,
            _redact_provider_details(str(exc), api_key),
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI support is temporarily unavailable. Please try again.",
        ) from exc

    logger.info("AI support provider returned HTTP %s", response.status_code)
    if response.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
        logger.warning(
            "AI support provider rate-limit body: %s",
            _redact_provider_details(response.text, api_key) or "<empty>",
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="AI support is busy right now. Please try again shortly.",
        )
    if response.status_code in (401, 403):
        logger.error(
            "AI support provider rejected credentials: %s",
            _redact_provider_details(response.text, api_key) or "<empty>",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI support provider rejected its credentials. Check the provider API key in Render.",
        )
    if response.is_error:
        logger.error(
            "AI support provider error HTTP %s body: %s",
            response.status_code,
            _redact_provider_details(response.text, api_key) or "<empty>",
        )
        detail = (
            f"AI support provider rejected the model or request (HTTP {response.status_code}). "
            "Check the provider model setting."
            if response.status_code == status.HTTP_400_BAD_REQUEST
            else f"AI support provider failed with HTTP {response.status_code}. Please try again."
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=detail,
        )

    try:
        result = response.json()
        reply = result["choices"][0]["message"]["content"]
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError("Provider response did not include message content")
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        logger.error(
            "AI support provider returned an invalid response (%s): %s",
            type(exc).__name__,
            _redact_provider_details(response.text, api_key),
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI support returned an invalid response. Please try again.",
        ) from exc

    logger.info("AI support response parsed successfully reply_chars=%d", len(reply.strip()))
    return {"reply": reply.strip(), "model": model}
