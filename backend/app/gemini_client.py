from __future__ import annotations

import asyncio
from typing import Any, Protocol

import httpx


class AIClientProtocol(Protocol):
    async def embed_query(self, text: str) -> list[float]: ...
    async def generate_exam_answer(self, system_prompt: str, user_prompt: str) -> str: ...


class _BaseEmbedderMixin:
    def _init_embedder(
        self,
        embed_provider: str,
        fastembed_model: str,
        fastembed_threads: int,
        embed_model: str,
        embedding_dimensions: int,
    ) -> None:
        self.embed_provider = embed_provider.strip().lower()
        self.fastembed_model = fastembed_model
        self.embed_model = embed_model
        self.embedding_dimensions = embedding_dimensions
        self._local_embedder = None

        if self.embed_provider == "fastembed":
            from fastembed import TextEmbedding

            self._local_embedder = TextEmbedding(
                model_name=self.fastembed_model,
                threads=fastembed_threads,
            )

    async def _embed_local(self, text: str) -> list[float]:
        assert self._local_embedder is not None

        def _call_local() -> list[float]:
            # Keep query length bounded so ONNX Runtime arenas stay small on 512 MB instances.
            vec = next(self._local_embedder.query_embed(text[:1200]))
            return vec.tolist()

        return await asyncio.to_thread(_call_local)


class GroqAIClient(_BaseEmbedderMixin):
    """Async wrapper for Groq OpenAI-compatible chat API + FastEmbed query embeddings."""

    def __init__(
        self,
        api_key: str,
        chat_model: str = "openai/gpt-oss-120b",
        embed_provider: str = "fastembed",
        fastembed_model: str = "BAAI/bge-small-en-v1.5",
        fastembed_threads: int = 1,
        embedding_dimensions: int = 384,
        http_client: httpx.AsyncClient | None = None,
    ):
        if not api_key:
            raise ValueError("GROQ_API_KEY is not configured.")
        self.api_key = api_key.strip()
        self.chat_model = chat_model
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient(
            base_url="https://api.groq.com/openai/v1",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            timeout=60.0,
        )
        self._init_embedder(
            embed_provider=embed_provider,
            fastembed_model=fastembed_model,
            fastembed_threads=fastembed_threads,
            embed_model="",
            embedding_dimensions=embedding_dimensions,
        )

    async def close(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def embed_query(self, text: str) -> list[float]:
        if self.embed_provider != "fastembed":
            raise ValueError("GroqAIClient requires EMBED_PROVIDER=fastembed.")
        return await self._embed_local(text)

    async def generate_exam_answer(self, system_prompt: str, user_prompt: str) -> str:
        payload: dict[str, Any] = {
            "model": self.chat_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
        }
        resp = await self._http.post("/chat/completions", json=payload)
        if resp.status_code >= 400:
            try:
                err_detail = resp.json().get("error", {}).get("message", resp.text)
            except Exception:
                err_detail = resp.text
            raise RuntimeError(f"Groq API error ({resp.status_code}): {err_detail}")
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("Groq returned empty choices.")
        content = choices[0].get("message", {}).get("content") or ""
        return str(content).strip()


class GeminiAIClient(_BaseEmbedderMixin):
    """Optional Gemini wrapper if LLM_PROVIDER=gemini is explicitly configured."""

    def __init__(
        self,
        api_key: str,
        chat_model: str = "gemini-3.8-flash",
        embed_provider: str = "fastembed",
        fastembed_model: str = "BAAI/bge-small-en-v1.5",
        fastembed_threads: int = 1,
        embed_model: str = "gemini-embedding-001",
        embedding_dimensions: int = 384,
    ):
        if not api_key:
            raise ValueError("GEMINI_API_KEY is not configured.")
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self.chat_model = chat_model
        self._init_embedder(
            embed_provider=embed_provider,
            fastembed_model=fastembed_model,
            fastembed_threads=fastembed_threads,
            embed_model=embed_model,
            embedding_dimensions=embedding_dimensions,
        )

    async def close(self) -> None:
        return None

    async def embed_query(self, text: str) -> list[float]:
        if self.embed_provider == "fastembed":
            return await self._embed_local(text)

        from google.genai import types

        def _call() -> list[float]:
            resp = self._client.models.embed_content(
                model=self.embed_model,
                contents=text,
                config=types.EmbedContentConfig(
                    output_dimensionality=self.embedding_dimensions,
                    task_type="RETRIEVAL_QUERY",
                ),
            )
            if not resp.embeddings:
                raise RuntimeError("Gemini returned empty embeddings.")
            return list(resp.embeddings[0].values)

        return await asyncio.to_thread(_call)

    async def generate_exam_answer(self, system_prompt: str, user_prompt: str) -> str:
        from google.genai import types

        def _call() -> str:
            resp = self._client.models.generate_content(
                model=self.chat_model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.2,
                ),
            )
            return (resp.text or "").strip()

        return await asyncio.to_thread(_call)
