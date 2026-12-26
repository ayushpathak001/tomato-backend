from typing import Literal

from pydantic import BaseModel, Field, field_validator


class SupportChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4_000)


class SupportChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4_000)
    role: Literal["customer", "rider", "owner"] | None = None
    order_id: int | None = Field(default=None, gt=0, le=2_147_483_647)
    history: list[SupportChatMessage] = Field(default_factory=list, max_length=20)

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message must not be blank")
        return value.strip()


class SupportChatResponse(BaseModel):
    reply: str
    model: str
