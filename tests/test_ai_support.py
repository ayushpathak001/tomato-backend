import httpx
import pytest
from fastapi import HTTPException

from app.core.config import settings
from app.main import app
from app.schemas.support import SupportChatRequest
from app.services import ai_support


@pytest.mark.asyncio
async def test_support_chat_route_returns_reply_and_model(monkeypatch) -> None:
    async def support_reply(payload: SupportChatRequest) -> dict[str, str]:
        assert payload.role == "customer"
        return {"reply": "Check your order page.", "model": "test-model"}

    monkeypatch.setattr("app.routers.support.get_support_reply", support_reply)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/support/chat",
            json={"message": "Where is my order?", "role": "customer"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "reply": "Check your order page.",
        "model": "test-model",
    }


@pytest.mark.asyncio
async def test_support_chat_uses_configured_openai_compatible_provider(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_SUPPORT_API_KEY", "test-provider-key")
    monkeypatch.setattr(settings, "AI_SUPPORT_MODEL", "test-model")
    monkeypatch.setattr(settings, "AI_SUPPORT_BASE_URL", "https://provider.test/v1/")
    real_async_client = httpx.AsyncClient
    request_details: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        request_details["url"] = str(request.url)
        request_details["authorization"] = request.headers["Authorization"]
        request_details["body"] = request.read()
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Check your order page."}}]},
        )

    class MockAsyncClient:
        def __init__(self, timeout: float) -> None:
            self.client = real_async_client(
                timeout=timeout,
                transport=httpx.MockTransport(handler),
            )

        async def __aenter__(self):
            await self.client.__aenter__()
            return self

        async def __aexit__(self, *args):
            return await self.client.__aexit__(*args)

        async def post(self, *args, **kwargs):
            return await self.client.post(*args, **kwargs)

    monkeypatch.setattr(ai_support.httpx, "AsyncClient", MockAsyncClient)

    response = await ai_support.get_support_reply(
        SupportChatRequest(
            message="Where is my order?",
            role="customer",
            order_id=42,
            history=[{"role": "assistant", "content": "I can help."}],
        )
    )

    assert response == {"reply": "Check your order page.", "model": "test-model"}
    assert request_details["url"] == "https://provider.test/v1/chat/completions"
    assert request_details["authorization"] == "Bearer test-provider-key"
    assert b'"model":"test-model"' in request_details["body"]


@pytest.mark.asyncio
async def test_support_chat_reports_provider_rate_limit(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_SUPPORT_API_KEY", "test-provider-key")
    real_async_client = httpx.AsyncClient

    class MockAsyncClient:
        def __init__(self, timeout: float) -> None:
            self.client = real_async_client(
                timeout=timeout,
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(429)
                ),
            )

        async def __aenter__(self):
            await self.client.__aenter__()
            return self

        async def __aexit__(self, *args):
            return await self.client.__aexit__(*args)

        async def post(self, *args, **kwargs):
            return await self.client.post(*args, **kwargs)

    monkeypatch.setattr(ai_support.httpx, "AsyncClient", MockAsyncClient)

    with pytest.raises(HTTPException) as error:
        await ai_support.get_support_reply(SupportChatRequest(message="Help"))

    assert error.value.status_code == 503
    assert "busy" in error.value.detail.lower()


@pytest.mark.asyncio
async def test_support_chat_fails_cleanly_without_api_key(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_SUPPORT_API_KEY", "")

    with pytest.raises(HTTPException) as error:
        await ai_support.get_support_reply(SupportChatRequest(message="Help"))

    assert error.value.status_code == 503
