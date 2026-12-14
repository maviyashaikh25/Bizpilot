from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["local", "ci", "staging", "production"] = "local"
    app_name: str = "bizpilot-ai"
    log_level: str = "INFO"

    database_url: str = Field(..., min_length=10)
    redis_url: str = Field(..., min_length=5)

    jwt_secret_key: str = Field(..., min_length=16)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30

    cors_origins: str = "http://localhost:5173"

    # AI, Embeddings & Knowledge Ingestion
    groq_api_key: str = ""
    groq_router_model: str = "llama-3.1-8b-instant"
    groq_reasoning_model: str = "llama-3.3-70b-versatile"
    llm_timeout_seconds: float = 20.0
    llm_max_retries: int = 2

    embedding_provider: Literal["fastembed", "gemini"] = "fastembed"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    gemini_api_key: str = ""
    max_upload_bytes: int = 5 * 1024 * 1024  # 5 MB

    # Agent Budgets & Guardrails
    max_agent_steps: int = 10
    max_agent_tool_calls: int = 5
    agent_wall_clock_seconds: float = 25.0

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @model_validator(mode="after")
    def fail_closed_on_insecure_defaults(self) -> "Settings":
        if self.app_env in {"staging", "production"}:
            if "change-me" in self.jwt_secret_key or len(self.jwt_secret_key) < 32:
                raise ValueError("JWT_SECRET_KEY must be a strong >=32 char secret in staging/prod")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()