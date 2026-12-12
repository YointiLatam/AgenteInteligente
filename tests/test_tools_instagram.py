import httpx
import pytest

import app.tools.base as base_module
from app.integrations.settings import IntegrationsSettings
from app.tools.audit import InMemoryAuditSink, ToolStatus
from app.tools.catalog.instagram import InstagramPublishPhoto, InstagramReadMedia

pytestmark = pytest.mark.anyio

SETTINGS = IntegrationsSettings(_env_file=None, meta_access_token="meta-token")
PHOTO = {"image_url": "https://cdn.example.com/a.jpg", "caption": "Hola"}


@pytest.fixture
def graph(monkeypatch):
    monkeypatch.setenv("INSTAGRAM_ACCOUNT_ID", "ig1")
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        if request.url.path.endswith("/media_publish"):
            return httpx.Response(200, json={"id": "media-9"})
        if request.url.path.endswith("/media") and request.method == "POST":
            return httpx.Response(200, json={"id": "container-1"})
        return httpx.Response(200, json={"data": [{"id": "1", "caption": "hola"}]})

    monkeypatch.setattr(
        base_module,
        "build_client",
        lambda provider, settings: httpx.AsyncClient(
            base_url="https://graph.test/v1/", transport=httpx.MockTransport(handler)
        ),
    )
    return seen


async def test_reads_the_latest_media(graph):
    result = await InstagramReadMedia(settings=SETTINGS).run({"limit": 2})

    assert result.data == {"media": [{"id": "1", "caption": "hola"}]}
    assert graph[0].url.path.endswith("/ig1/media") and graph[0].url.params["limit"] == "2"


async def test_publishing_waits_for_approval_and_calls_nothing(graph):
    sink = InMemoryAuditSink()

    result = await InstagramPublishPhoto(settings=SETTINGS, audit=sink).run(PHOTO)

    assert result.status == ToolStatus.PENDING_APPROVAL and graph == []


async def test_approved_publish_creates_the_container_and_then_publishes_it(graph):
    result = await InstagramPublishPhoto(settings=SETTINGS).run(PHOTO, approved=True)

    assert result.data == {"media_id": "media-9"}
    assert [r.url.path.rsplit("/", 1)[-1] for r in graph] == ["media", "media_publish"]
    assert b"container-1" in graph[1].content


async def test_only_public_https_images_are_accepted(graph):
    result = await InstagramPublishPhoto(settings=SETTINGS).run(
        {"image_url": "http://x/a.jpg"}, approved=True
    )

    assert result.error.code == "invalid_arguments" and graph == []


async def test_without_account_id_it_is_not_configured(graph, monkeypatch):
    monkeypatch.delenv("INSTAGRAM_ACCOUNT_ID")

    result = await InstagramReadMedia(settings=SETTINGS).run({})

    assert result.error.code == "not_configured"
