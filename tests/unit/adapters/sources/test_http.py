import gzip
import io
from collections.abc import Callable

import httpx
import pytest

from apply_pipeline.adapters.sources.http import (
    PoliteHttp,
    SourceBlockedError,
    SourceFetchError,
    build_http_client,
)

Handler = Callable[[httpx.Request], httpx.Response]


class FakeTime:
    """A clock that only moves when the code under test sleeps (or a test moves it)."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _polite(
    handler: Handler, time: FakeTime, *, delay: float = 4.0, retries: int = 1
) -> PoliteHttp:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return PoliteHttp(
        client, delay_seconds=delay, retries=retries, sleep=time.sleep, clock=time.clock
    )


def _status(code: int, **headers: str) -> Handler:
    return lambda request: httpx.Response(code, headers=headers, text="body")


async def test_first_request_does_not_wait() -> None:
    time = FakeTime()

    response = await _polite(_status(200), time).get("https://djinni.co/jobs/")

    assert response.text == "body"
    assert time.sleeps == []


async def test_requests_to_one_host_are_spaced() -> None:
    time = FakeTime()
    http = _polite(_status(200), time)

    await http.get("https://djinni.co/jobs/")
    time.now += 1.5
    await http.get("https://djinni.co/jobs/?page=2")

    assert time.sleeps == [pytest.approx(2.5)]


async def test_other_hosts_do_not_wait_for_each_other() -> None:
    time = FakeTime()
    http = _polite(_status(200), time)

    await http.get("https://djinni.co/jobs/")
    await http.get("https://jobs.dou.ua/vacancies/feeds/")

    assert time.sleeps == []


@pytest.mark.parametrize("code", [401, 403, 429])
async def test_refusal_blocks_without_retry(code: int) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(code)

    with pytest.raises(SourceBlockedError, match=f"HTTP {code}"):
        await _polite(handler, FakeTime()).get("https://djinni.co/jobs/")

    assert len(calls) == 1


async def test_captcha_challenge_blocks_even_with_200() -> None:
    with pytest.raises(SourceBlockedError, match="captcha"):
        await _polite(_status(200, **{"cf-mitigated": "challenge"}), FakeTime()).get(
            "https://djinni.co/jobs/"
        )


async def test_server_error_is_retried_once_after_a_pause() -> None:
    time = FakeTime()
    answers = iter([httpx.Response(503), httpx.Response(200, text="ok")])

    response = await _polite(lambda request: next(answers), time).get("https://djinni.co/jobs/")

    assert response.text == "ok"
    assert time.sleeps == [pytest.approx(4.0)]


async def test_server_error_twice_fails() -> None:
    with pytest.raises(SourceFetchError, match="HTTP 502"):
        await _polite(_status(502), FakeTime()).get("https://djinni.co/jobs/")


async def test_network_error_is_retried_then_reported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(SourceFetchError, match="ConnectError"):
        await _polite(handler, FakeTime()).get("https://djinni.co/jobs/")


async def test_missing_page_fails_without_retry() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(404)

    with pytest.raises(SourceFetchError, match="HTTP 404"):
        await _polite(handler, FakeTime()).get("https://jobs.dou.ua/first-job/feeds/")

    assert len(calls) == 1


async def test_redirect_is_returned_not_followed() -> None:
    redirect = _status(302, location="https://djinni.co/jobs/")

    response = await _polite(redirect, FakeTime()).get("https://djinni.co/jobs/?page=9")

    assert response.is_redirect


@pytest.mark.parametrize(("delay", "retries"), [(-1.0, 1), (1.0, -1)])
def test_negative_settings_are_rejected(delay: float, retries: int) -> None:
    with pytest.raises(ValueError, match="negative"):
        _polite(_status(200), FakeTime(), delay=delay, retries=retries)


async def test_client_sends_honest_user_agent_and_keeps_redirects() -> None:
    client = build_http_client(
        user_agent="apply-pipeline/0.1 (+https://example.org)", timeout_seconds=5
    )
    try:
        assert client.headers["User-Agent"] == "apply-pipeline/0.1 (+https://example.org)"
        assert client.follow_redirects is False
    finally:
        await client.aclose()


async def test_download_streams_into_the_file() -> None:
    time = FakeTime()
    file = io.BytesIO(b"left from an earlier attempt")

    await _polite(_status(200), time).download("https://data.gov.ua/f.xml", file, max_bytes=100)

    assert file.getvalue() == b"body"


async def test_download_is_spaced_like_get() -> None:
    time = FakeTime()
    http = _polite(_status(200), time)

    await http.get("https://data.gov.ua/api")
    await http.download("https://data.gov.ua/f.xml", io.BytesIO(), max_bytes=100)

    assert time.sleeps == [4.0]


async def test_download_retries_a_server_error_from_a_clean_file() -> None:
    time = FakeTime()
    answers = iter([httpx.Response(503, text="oops"), httpx.Response(200, text="data")])
    file = io.BytesIO()

    await _polite(lambda request: next(answers), time).download(
        "https://data.gov.ua/f.xml", file, max_bytes=100
    )

    assert file.getvalue() == b"data"


async def test_download_over_the_limit_fails() -> None:
    with pytest.raises(SourceFetchError, match="larger than 3 bytes"):
        await _polite(_status(200), FakeTime()).download(
            "https://data.gov.ua/f.xml", io.BytesIO(), max_bytes=3
        )


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(403), SourceBlockedError),
        (httpx.Response(404), SourceFetchError),
        (httpx.Response(302, headers={"location": "https://x.org/"}), SourceFetchError),
    ],
    ids=["refused", "missing", "redirect"],
)
async def test_download_failures(response: httpx.Response, error: type[Exception]) -> None:
    with pytest.raises(error):
        await _polite(lambda request: response, FakeTime()).download(
            "https://data.gov.ua/f.xml", io.BytesIO(), max_bytes=100
        )


async def test_limited_get_returns_the_whole_small_page() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "text/html; charset=utf-8"}, text="Вакансія"
        )

    response = await _polite(handler, FakeTime()).get("https://jobs.example.com/1", max_bytes=100)

    assert response.text == "Вакансія"
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.url == "https://jobs.example.com/1"


async def test_limited_get_over_the_limit_fails_without_retry() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text="x" * 50)

    with pytest.raises(SourceFetchError, match="larger than 10 bytes"):
        await _polite(handler, FakeTime()).get("https://jobs.example.com/1", max_bytes=10)

    assert len(calls) == 1


async def test_limit_counts_the_unpacked_page() -> None:
    packed = gzip.compress(b"a" * 1000)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-encoding": "gzip"}, content=packed)

    assert len(packed) < 100
    with pytest.raises(SourceFetchError, match="larger than 100 bytes"):
        await _polite(handler, FakeTime()).get("https://jobs.example.com/1", max_bytes=100)


async def test_limited_get_unpacks_once() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        packed = gzip.compress("Вакансія".encode())
        headers = {"content-encoding": "gzip", "content-type": "text/html; charset=utf-8"}
        return httpx.Response(200, headers=headers, content=packed)

    response = await _polite(handler, FakeTime()).get("https://jobs.example.com/1", max_bytes=100)

    assert response.text == "Вакансія"
    assert "content-encoding" not in response.headers


async def test_limited_get_keeps_refusals_and_redirects() -> None:
    redirect = _status(301, location="https://jobs.example.com/2")

    response = await _polite(redirect, FakeTime()).get("https://jobs.example.com/1", max_bytes=100)

    assert response.is_redirect
    with pytest.raises(SourceBlockedError):
        await _polite(_status(403), FakeTime()).get("https://jobs.example.com/1", max_bytes=100)
