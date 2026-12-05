"""A polite HTTP client shared by the source adapters.

Rules from the project's collection policy: an honest User-Agent with the project's
contact, at most one request per host every few seconds, and a refusal (403, 429 or a
captcha challenge) stops the source at once. No retries around a refusal, no proxies,
no disguises.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable

import httpx

BLOCKING_STATUSES = frozenset({401, 403, 429})
SERVER_ERROR = 500


class SourceBlockedError(Exception):
    """The site refused us. Stop collecting from it and tell a human."""

    def __init__(self, url: str, reason: str) -> None:
        super().__init__(f"{url}: blocked ({reason})")
        self.url = url
        self.reason = reason


class SourceFetchError(Exception):
    """A page could not be fetched; other pages of the source may still work."""

    def __init__(self, url: str, reason: str) -> None:
        super().__init__(f"{url}: {reason}")
        self.url = url
        self.reason = reason


def build_http_client(*, user_agent: str, timeout_seconds: float) -> httpx.AsyncClient:
    # Redirects are not followed: Djinni redirects a page past the last one back to
    # the first, and following it would read the first page twice.
    return httpx.AsyncClient(
        headers={"User-Agent": user_agent},
        timeout=timeout_seconds,
        follow_redirects=False,
    )


class PoliteHttp:
    """GET with a pause between requests to the same host and one retry on 5xx."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        delay_seconds: float,
        retries: int = 1,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if delay_seconds < 0 or retries < 0:
            raise ValueError("delay and retries cannot be negative")

        self._client = client
        self._delay = delay_seconds
        self._retries = retries
        self._sleep = sleep
        self._clock = clock
        self._last_request: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def get(self, url: str) -> httpx.Response:
        """Return the response (2xx or 3xx).

        Raises SourceBlockedError on a refusal and SourceFetchError when the page is
        missing or still failing after the retries.
        """
        last_problem = ""
        for _attempt in range(self._retries + 1):
            response = await self._get_once(url)

            if isinstance(response, str):
                last_problem = response
                continue

            if _is_challenge(response):
                raise SourceBlockedError(url, "captcha challenge")

            if response.status_code in BLOCKING_STATUSES:
                raise SourceBlockedError(url, f"HTTP {response.status_code}")

            if response.status_code >= SERVER_ERROR:
                last_problem = f"HTTP {response.status_code}"
                continue

            if response.status_code >= httpx.codes.BAD_REQUEST:
                raise SourceFetchError(url, f"HTTP {response.status_code}")

            return response

        raise SourceFetchError(url, last_problem)

    async def _get_once(self, url: str) -> httpx.Response | str:
        """One request after the pause; a transport error comes back as its text."""
        host = httpx.URL(url).host
        async with self._lock:
            last = self._last_request.get(host)
            if last is not None:
                wait = self._delay - (self._clock() - last)
                if wait > 0:
                    await self._sleep(wait)
            try:
                return await self._client.get(url)
            except httpx.TransportError as error:
                return f"{type(error).__name__}: {error}"
            finally:
                self._last_request[host] = self._clock()


def _is_challenge(response: httpx.Response) -> bool:
    # Cloudflare marks its bot challenge with this header, whatever the status code.
    return bool(response.headers.get("cf-mitigated") == "challenge")
