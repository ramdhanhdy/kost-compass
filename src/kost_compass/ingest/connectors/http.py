"""Concrete requests-backed transport for the bounded connector runner."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..connector import Response

DEFAULT_USER_AGENT = 'KostCompass/0.2 (public listing research)'


class RequestsTransport:
    """One HTTP GET with no redirect following and a hard response byte limit."""

    def __init__(self, *, timeout: float = 20.0, user_agent: str = DEFAULT_USER_AGENT,
                 session: Any | None = None):
        self.timeout = timeout
        self.user_agent = user_agent
        self._session = session

    def _client(self) -> Any:
        if self._session is None:
            import requests

            self._session = requests.Session()
        return self._session

    def get(self, url: str, *, max_bytes: int) -> Response:
        import requests

        client = self._client()
        try:
            response = client.get(url, timeout=self.timeout, allow_redirects=False, stream=True,
                                  headers={'User-Agent': self.user_agent})
            try:
                body = bytearray()
                for chunk in response.iter_content(chunk_size=16_384):
                    if not chunk:
                        continue
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise OSError(f'response exceeds {max_bytes} bytes')
            finally:
                response.close()
        except requests.RequestException as error:
            raise OSError(str(error)) from error
        headers: Mapping[str, str] = {str(key).lower(): str(value)
                                      for key, value in response.headers.items()}
        return Response(response.status_code, bytes(body), headers)
