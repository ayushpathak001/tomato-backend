from fastapi import APIRouter

from app.schemas.support import SupportChatRequest, SupportChatResponse
from app.services.ai_support import get_support_reply

router = APIRouter(prefix="/support", tags=["support"])


@router.post("/chat", response_model=SupportChatResponse)
async def chat(payload: SupportChatRequest) -> SupportChatResponse:
    return SupportChatResponse(**(await get_support_reply(payload)))
