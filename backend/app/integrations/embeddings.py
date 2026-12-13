import asyncio
from functools import lru_cache
from typing import Protocol

import httpx

from app.core.config import get_settings
from app.core.exceptions import AppError


class EmbeddingProvider(Protocol):
    async def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


@lru_cache
def _load_fastembed_model(model_name: str):
    from fastembed import TextEmbedding

    return TextEmbedding(model_name=model_name)


class FastEmbedProvider:
    def __init__(self, model_name: str) -> None:
        self._model_name = model_name

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        def _run() -> list[list[float]]:
            model = _load_fastembed_model(self._model_name)
            return [vec.tolist() for vec in model.embed(texts)]

        return await asyncio.to_thread(_run)


class GeminiEmbeddingProvider:
    def __init__(self, api_key: str, output_dim: int = 384) -> None:
        self._api_key = api_key
        self._output_dim = output_dim

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if not self._api_key:
            raise AppError("EMBEDDING_UNCONFIGURED", "GEMINI_API_KEY is not configured.", 503)

        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:batchEmbedContents"
        requests = [
            {
                "model": "models/gemini-embedding-001",
                "content": {"parts": [{"text": text}]},
                "outputDimensionality": self._output_dim,
            }
            for text in texts
        ]
        async with httpx.AsyncClient(timeout=20.0) as client:
            res = await client.post(url, params={"key": self._api_key}, json={"requests": requests})
            if res.status_code >= 400:
                raise AppError("EMBEDDING_FAILED", "Embedding provider failed.", 502)
            data = res.json()
        return [item["values"] for item in data["embeddings"]]


def get_embedding_provider() -> EmbeddingProvider:
    settings = get_settings()
    if settings.embedding_provider == "gemini":
        return GeminiEmbeddingProvider(settings.gemini_api_key, settings.embedding_dim)
    return FastEmbedProvider(settings.embedding_model)