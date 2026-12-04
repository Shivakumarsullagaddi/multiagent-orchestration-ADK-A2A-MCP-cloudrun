"""Authenticated HTTP client for calling private (--no-allow-unauthenticated) Cloud Run specialists."""
import asyncio
import os
import time
from urllib.parse import urlparse

import httpx

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0"}
_TOKEN_TTL_SECONDS = 50 * 60  # Google ID tokens live 60 minutes


class GoogleIdTokenAuth(httpx.Auth):
    """Attaches a Google-signed ID token whose audience is the target service's origin."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[str, float]] = {}

    def _fetch(self, audience: str) -> str:
        cached = self._cache.get(audience)
        if cached and cached[1] > time.time():
            return cached[0]
        import google.auth
        import google.auth.exceptions
        import google.auth.transport.requests
        import google.oauth2.id_token

        request = google.auth.transport.requests.Request()
        try:
            token = google.oauth2.id_token.fetch_id_token(request, audience)
        except google.auth.exceptions.DefaultCredentialsError:
            # User ADC (local adk web) cannot mint ID tokens; impersonate an invoker SA instead.
            invoker_sa = os.getenv("A2A_INVOKER_SERVICE_ACCOUNT")
            if not invoker_sa:
                raise
            from google.auth import impersonated_credentials

            source, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
            target = impersonated_credentials.Credentials(
                source_credentials=source,
                target_principal=invoker_sa,
                target_scopes=["https://www.googleapis.com/auth/cloud-platform"],
            )
            id_creds = impersonated_credentials.IDTokenCredentials(
                target, target_audience=audience, include_email=True
            )
            id_creds.refresh(request)
            token = id_creds.token
        self._cache[audience] = (token, time.time() + _TOKEN_TTL_SECONDS)
        return token

    async def async_auth_flow(self, request: httpx.Request):
        url = request.url
        if url.scheme == "https" and url.host not in _LOCAL_HOSTS:
            audience = f"{url.scheme}://{url.host}"
            token = await asyncio.to_thread(self._fetch, audience)
            request.headers["Authorization"] = f"Bearer {token}"
        yield request


def build_a2a_httpx_client(agent_url: str, timeout: float = 600.0) -> httpx.AsyncClient | None:
    """Return an ID-token client for remote HTTPS specialists, or None for local ones."""
    parsed = urlparse(agent_url)
    if parsed.scheme != "https" or parsed.hostname in _LOCAL_HOSTS:
        return None
    return httpx.AsyncClient(auth=GoogleIdTokenAuth(), timeout=httpx.Timeout(timeout=timeout))
