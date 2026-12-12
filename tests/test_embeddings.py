import json

import httpx
import pytest

from app.ingestion import embeddings
from app.ingestion.embeddings import GeminiEmbedder


def _embedder(handler, dimensions=3) -> GeminiEmbedder:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return GeminiEmbedder("clave", model="modelo-x", dimensions=dimensions, client=client)


def _ok(request: httpx.Request) -> httpx.Response:
    requests = json.loads(request.content)["requests"]
    return httpx.Response(200, json={"embeddings": [{"values": [0.1, 0.2, 0.3]} for _ in requests]})


def test_envia_modelo_dimension_y_clave():
    seen = {}

    def handler(request):
        seen["url"], seen["key"] = str(request.url), request.headers["x-goog-api-key"]
        seen["body"] = json.loads(request.content)["requests"][0]
        return _ok(request)

    assert _embedder(handler).embed(["hola"]) == [[0.1, 0.2, 0.3]]
    assert seen["url"].endswith("/models/modelo-x:batchEmbedContents")
    assert seen["key"] == "clave"
    assert seen["body"]["outputDimensionality"] == 3
    assert seen["body"]["taskType"] == "RETRIEVAL_DOCUMENT"


def test_divide_en_lotes(monkeypatch):
    monkeypatch.setattr(embeddings, "BATCH_LIMIT", 2)
    calls = []

    def handler(request):
        calls.append(len(json.loads(request.content)["requests"]))
        return _ok(request)

    assert len(_embedder(handler).embed(["a", "b", "c", "d", "e"])) == 5
    assert calls == [2, 2, 1]


def test_rechaza_dimension_inesperada():
    with pytest.raises(ValueError):
        _embedder(_ok, dimensions=768).embed(["hola"])


def test_propaga_errores_http():
    def handler(request):
        return httpx.Response(429)

    with pytest.raises(httpx.HTTPStatusError):
        _embedder(handler).embed(["hola"])
