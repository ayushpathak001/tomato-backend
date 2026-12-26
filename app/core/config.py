from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DATABASE_URL: str = Field(
        validation_alias=AliasChoices("DATABASE_URL", "database_url")
    )
    REDIS_URL: str = Field(
        default="redis://localhost:6379/0",
        validation_alias=AliasChoices("REDIS_URL", "redis_url"),
    )

    JWT_SECRET: str = Field(
        validation_alias=AliasChoices("JWT_SECRET", "JWT_SECRET_KEY", "jwt_secret")
    )
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=60 * 24, ge=1, le=60 * 24 * 30)

    WEBHOOK_SECRET: str = ""
    ENABLE_EVAL_ACTORS: bool = True
    AI_SUPPORT_API_KEY: str = Field(
        default="",
        validation_alias=AliasChoices(
            "AI_SUPPORT_API_KEY",
            "GROQ_API_KEY",
            "XAI_API_KEY",
        ),
    )
    AI_SUPPORT_MODEL: str = Field(
        default="openai/gpt-oss-120b",
        validation_alias=AliasChoices("AI_SUPPORT_MODEL", "GROQ_MODEL"),
    )
    AI_SUPPORT_BASE_URL: str = Field(
        default="https://api.groq.com/openai/v1",
        validation_alias=AliasChoices(
            "AI_SUPPORT_BASE_URL",
            "GROQ_BASE_URL",
            "XAI_BASE_URL",
        ),
    )
    AI_SUPPORT_TIMEOUT_SECONDS: float = Field(default=20.0, gt=0, le=120)

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore"
    )

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if not value.startswith(("postgresql+asyncpg://", "sqlite+aiosqlite://")):
            raise ValueError(
                "DATABASE_URL must use postgresql+asyncpg:// or sqlite+aiosqlite://"
            )
        return value

    @field_validator("REDIS_URL")
    @classmethod
    def validate_redis_url(cls, value: str) -> str:
        if not value.startswith(("redis://", "rediss://", "unix://")):
            raise ValueError("REDIS_URL must be a valid Redis URL")
        return value

    @field_validator("JWT_SECRET")
    @classmethod
    def validate_jwt_secret(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 32:
            raise ValueError("JWT_SECRET must contain at least 32 characters")
        return value

    @field_validator("AI_SUPPORT_API_KEY", mode="before")
    @classmethod
    def normalize_ai_support_api_key(cls, value: str) -> str:
        if not isinstance(value, str):
            return value
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1].strip()
        return value

    @field_validator("AI_SUPPORT_BASE_URL", mode="before")
    @classmethod
    def normalize_ai_support_base_url(cls, value: str) -> str:
        if not isinstance(value, str):
            return value
        value = value.strip().rstrip("/")
        endpoint_suffix = "/chat/completions"
        if value.endswith(endpoint_suffix):
            value = value[: -len(endpoint_suffix)]
        parsed_url = urlsplit(value)
        if (
            parsed_url.scheme not in {"https", "http"}
            or not parsed_url.netloc
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise ValueError("AI_SUPPORT_BASE_URL must be an HTTP(S) URL")
        return value


settings = Settings()