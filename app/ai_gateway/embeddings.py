import asyncio
import math
from typing import Any

import httpx

from app.config import settings

TARGET_EMBEDDING_DIMS = 768


def _normalize_vector(
    values: list[float], *, expected_dims: int = TARGET_EMBEDDING_DIMS
) -> list[float]:
    if len(values) != expected_dims:
        raise RuntimeError(
            f"Expected {expected_dims} embedding dimensions, got {len(values)}"
        )
    norm = math.sqrt(sum(v * v for v in values))
    if norm == 0:
        raise RuntimeError("Embedding provider returned a zero-length vector")
    return [v / norm for v in values]


class OpenAIEmbeddingClient:
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        dims: int | None = None,
        batch_size: int = 50,
    ) -> None:
        resolved_api_key = api_key or (
            settings.OPENAI_API_KEY.get_secret_value()
            if settings.OPENAI_API_KEY is not None
            else None
        )
        if not resolved_api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured")
        if batch_size < 1:
            raise ValueError("batch_size must be greater than zero")
        resolved_dims = dims if dims is not None else settings.EMBEDDING_DIMS
        if resolved_dims < 1:
            raise ValueError("dims must be greater than zero")

        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=resolved_api_key)
        self.model = model or settings.OPENAI_EMBEDDING_MODEL
        self.dims = resolved_dims
        self.batch_size = batch_size

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self._embed(texts)

    async def embed_query(self, text: str) -> list[float]:
        embeddings = await self._embed([text])
        return embeddings[0]

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        vectors: list[list[float]] = []

        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            response: Any = await self._client.embeddings.create(
                model=self.model,
                input=batch,
                dimensions=self.dims,
            )
            embeddings = response.data
            if len(embeddings) != len(batch):
                raise RuntimeError(
                    "OpenAI returned an unexpected number of embeddings "
                    f"(expected {len(batch)})"
                )

            for embedding in sorted(embeddings, key=lambda item: item.index):
                values = [float(value) for value in embedding.embedding]
                if len(values) != self.dims:
                    raise RuntimeError(
                        f"OpenAI returned {len(values)} dimensions; expected {self.dims}"
                    )
                norm = math.sqrt(sum(value * value for value in values))
                if norm == 0:
                    raise RuntimeError("OpenAI returned a zero-length embedding")
                vectors.append([value / norm for value in values])

        return vectors


async def generate_embeddings_768(
    texts: list[str], *, batch_size: int = 50
) -> list[list[float]]:
    """Generate normalized 768-dimension embeddings using Gemini, Ollama, or OpenAI."""
    if not texts:
        return []

    provider = settings.EMBEDDING_PROVIDER.strip().lower()
    vectors: list[list[float]] = []

    if provider == "gemini":
        if settings.GEMINI_API_KEY is None:
            raise RuntimeError("GEMINI_API_KEY is not configured")
        from google import genai

        client = genai.Client(api_key=settings.GEMINI_API_KEY.get_secret_value())
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            resp: Any = await asyncio.to_thread(
                client.models.embed_content,
                model=settings.GEMINI_EMBEDDING_MODEL,
                contents=batch,
                config={"output_dimensionality": TARGET_EMBEDDING_DIMS},
            )
            for emb in resp.embeddings:
                vectors.append(_normalize_vector([float(v) for v in emb.values]))
        return vectors

    if provider == "ollama":
        async with httpx.AsyncClient(timeout=60.0) as http_client:
            for start in range(0, len(texts), batch_size):
                batch = texts[start : start + batch_size]
                resp = await http_client.post(
                    f"{settings.OLLAMA_BASE_URL.rstrip('/')}/api/embed",
                    json={"model": settings.OLLAMA_EMBEDDING_MODEL, "input": batch},
                )
                resp.raise_for_status()
                data = resp.json()
                for emb in data["embeddings"]:
                    vectors.append(_normalize_vector([float(v) for v in emb]))
        return vectors

    client_oai = OpenAIEmbeddingClient(
        dims=TARGET_EMBEDDING_DIMS, batch_size=batch_size
    )
    return await client_oai.embed_documents(texts)
