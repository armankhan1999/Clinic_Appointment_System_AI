"""An embedding call is metered (P6-S07-T02): with the tokens the provider reports, or with the input's
characters when it reports none, as the Developer API does."""

import json

import httpx
from google.genai import types
from pydantic import SecretStr

from clinic.assistant.contracts import EMBEDDING_DIMENSIONS, TokenUsage, UsageRecord
from clinic.assistant.infra.vertex import EMBEDDING_MODEL, GeminiGateway

VECTOR = [0.5] * EMBEDDING_DIMENSIONS


def handler(request: httpx.Request) -> httpx.Response:
    sent = json.loads(request.content)
    return httpx.Response(200, json={"embeddings": [{"values": VECTOR} for _ in sent["requests"]]})


async def test_a_developer_api_embedding_is_metered_by_its_characters() -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        gateway = GeminiGateway.developer_api(SecretStr("test-key"), http_client=http)
        usage: list[UsageRecord] = []
        vectors = await gateway.embed(
            ["fasting before a lipid test", "visiting hours"], task="document", usage=usage
        )

    assert len(vectors) == 2
    [record] = usage
    assert (record.purpose, record.model, record.status) == ("embedding", EMBEDDING_MODEL, "ok")
    assert record.usage == TokenUsage(len("fasting before a lipid test") + len("visiting hours"), 0)


def test_reported_token_counts_are_used_when_the_provider_gives_them() -> None:
    gateway = GeminiGateway.developer_api(SecretStr("test-key"))
    response = types.EmbedContentResponse(
        embeddings=[
            types.ContentEmbedding(values=VECTOR, statistics=types.ContentEmbeddingStatistics(token_count=7)),
            types.ContentEmbedding(values=VECTOR, statistics=types.ContentEmbeddingStatistics(token_count=5)),
        ]
    )
    record = gateway._embedding_usage(["a", "b"], response, latency_ms=12)
    assert (record.usage, record.latency_ms) == (TokenUsage(12, 0), 12)
