import httpx
import pytest

from buildview.backends.detect import detect_server_type

SERVER = "https://ci.example.com"


def make_transport(root_response: httpx.Response, ping_response: httpx.Response | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/":
            return root_response
        assert request.url.path == "/api/v2/ping/"
        if ping_response is None:
            raise httpx.ConnectError("boom", request=request)
        return ping_response

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_detects_jenkins_via_x_jenkins_header():
    transport = make_transport(httpx.Response(200, headers={"X-Jenkins": "2.401"}))
    assert await detect_server_type(SERVER, transport=transport) == "jenkins"


@pytest.mark.asyncio
async def test_detects_jenkins_via_x_jenkins_header_even_when_unauthenticated():
    """Jenkins sets X-Jenkins on 403s for anonymous users too, so detection
    must not require valid credentials."""
    transport = make_transport(httpx.Response(403, headers={"X-Jenkins": "2.401"}))
    assert await detect_server_type(SERVER, transport=transport) == "jenkins"


@pytest.mark.asyncio
async def test_detects_awx_via_ping_endpoint():
    transport = make_transport(
        httpx.Response(200), httpx.Response(200, json={"version": "23.5.1"})
    )
    assert await detect_server_type(SERVER, transport=transport) == "awx"


@pytest.mark.asyncio
async def test_returns_none_when_neither_fingerprint_matches():
    transport = make_transport(httpx.Response(200), httpx.Response(404))
    assert await detect_server_type(SERVER, transport=transport) is None


@pytest.mark.asyncio
async def test_returns_none_when_server_unreachable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    transport = httpx.MockTransport(handler)
    assert await detect_server_type(SERVER, transport=transport) is None
