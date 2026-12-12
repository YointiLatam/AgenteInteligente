from typing import Protocol

import httpx

API_URL = "https://generativelanguage.googleapis.com/v1beta"
BATCH_LIMIT = 100  # máximo de textos por batchEmbedContents


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class GeminiEmbedder:
    def __init__(
        self,
        api_key: str,
        model: str = "gemini-embedding-001",
        dimensions: int = 768,
        client: httpx.Client | None = None,
    ) -> None:
        self._model = model
        self._dimensions = dimensions
        self._client = client or httpx.Client(timeout=30.0)
        self._headers = {"x-goog-api-key": api_key}

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_LIMIT):
            vectors.extend(self._embed_batch(texts[start : start + BATCH_LIMIT]))
        return vectors

    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        payload = {
            "requests": [
                {
                    "model": f"models/{self._model}",
                    "content": {"parts": [{"text": text}]},
                    "taskType": "RETRIEVAL_DOCUMENT",
                    "outputDimensionality": self._dimensions,
                }
                for text in texts
            ]
        }
        response = self._client.post(
            f"{API_URL}/models/{self._model}:batchEmbedContents",
            json=payload,
            headers=self._headers,
        )
        response.raise_for_status()
        vectors = [item["values"] for item in response.json()["embeddings"]]
        if len(vectors) != len(texts) or any(len(v) != self._dimensions for v in vectors):
            raise ValueError("La respuesta de embeddings no coincide con lo solicitado")
        return vectors
