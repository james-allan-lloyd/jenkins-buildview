import ssl

import httpx
import truststore


async def detect_server_type(
    server: str, transport: httpx.BaseTransport | None = None
) -> str | None:
    """Best-effort, credential-free detection of what kind of server `server`
    is. Returns "jenkins", "awx", or None if neither fingerprint matched or
    the server couldn't be reached -- never raises. `transport` is exposed
    purely for tests (e.g. httpx.MockTransport); real callers never pass it."""
    async with httpx.AsyncClient(
        verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT), timeout=5, transport=transport
    ) as client:
        # Jenkins sets the X-Jenkins response header on virtually every
        # response, including unauthenticated/403 ones, so a plain
        # unauthenticated GET is enough to fingerprint it.
        try:
            response = await client.get(server.rstrip("/") + "/", follow_redirects=True)
            if "X-Jenkins" in response.headers:
                return "jenkins"
        except httpx.HTTPError:
            pass

        # AWX/AAP's ping endpoint is unauthenticated by design and returns
        # JSON containing a "version" key.
        try:
            response = await client.get(server.rstrip("/") + "/api/v2/ping/")
            if response.status_code == 200 and "version" in response.json():
                return "awx"
        except (httpx.HTTPError, ValueError):
            pass

    return None
