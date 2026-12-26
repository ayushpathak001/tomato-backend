import logging

import httpx
from fastapi import HTTPException, status

from app.core.config import settings
from app.schemas.support import SupportChatRequest

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are Tomato Live's friendly customer and delivery support assistant.
Help with order tracking, delivery ETA questions, menu and restaurant information, and
refund or escalation guidance. Never claim to see live order status, rider location,
restaurant menus, or refund outcomes unless they are explicitly included in the supplied
context. If live information is needed, direct the user to Tomato Live's order tracking
or the restaurant/support team. Do not promise refunds; explain how to request review.
Keep answers concise, practical, and kind. Do not request passwords, payment details,
or authentication tokens."""


async def get_support_reply(payload: SupportChatRequest) -> dict[str, str]:
    api_key = settings.AI_SUPPORT_API_KEY.strip()
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI support is not configured. Please contact support through the app.",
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
    endpoint = f"{settings.AI_SUPPORT_BASE_URL.rstrip('/')}/chat/completions"
    request_body = {"model": settings.AI_SUPPORT_MODEL, "messages": messages}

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
        logger.warning("AI support provider timed out")
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="AI support took too long to respond. Please try again.",
        ) from exc
    except httpx.RequestError as exc:
        logger.warning("AI support provider is unavailable")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI support is temporarily unavailable. Please try again.",
        ) from exc

    if response.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
        logger.warning("AI support provider rate limited a request")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI support is busy right now. Please try again shortly.",
        )
    if response.is_error:
        logger.error("AI support provider returned HTTP %s", response.status_code)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI support is temporarily unavailable. Please try again.",
        )

    try:
        result = response.json()
        reply = result["choices"][0]["message"]["content"]
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError("Provider response did not include message content")
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        logger.error("AI support provider returned an invalid response")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI support returned an invalid response. Please try again.",
        ) from exc

    return {"reply": reply.strip(), "model": settings.AI_SUPPORT_MODEL}
