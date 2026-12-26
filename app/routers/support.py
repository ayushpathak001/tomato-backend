import logging

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from app.schemas.support import SupportChatRequest, SupportChatResponse
from app.services.ai_support import get_support_reply

router = APIRouter(prefix="/support", tags=["support"])
logger = logging.getLogger(__name__)


@router.post("/chat", response_model=SupportChatResponse)
async def chat(
    payload: SupportChatRequest,
) -> SupportChatResponse | JSONResponse:
    logger.info(
        "AI support request received role=%s message_chars=%d history_messages=%d",
        payload.role or "unspecified",
        len(payload.message),
        len(payload.history),
    )
    try:
        return SupportChatResponse(**(await get_support_reply(payload)))
    except HTTPException as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"status_code": exc.status_code, "detail": exc.detail},
        )
