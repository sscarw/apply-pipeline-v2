from collections.abc import Sequence

import pytest

from apply_pipeline.adapters.sources.safe_url import UnsafeUrlError, check_public_url

from .conftest import FakeResolver


async def _no_such_host(host: str, port: int) -> Sequence[str]:
    raise OSError("Name or service not known")


@pytest.mark.parametrize(
    "url",
    [
        "https://jobs.example.com/vacancy/1",
        "http://jobs.example.com/vacancy/1",
        "https://jobs.example.com:443/vacancy/1",
    ],
)
async def test_public_link_passes(url: str) -> None:
    link = await check_public_url(url, FakeResolver("93.184.215.14"))

    assert link.host == "jobs.example.com"


async def test_host_is_resolved_with_the_default_port() -> None:
    resolve = FakeResolver("93.184.215.14")

    await check_public_url("http://jobs.example.com/", resolve)

    assert resolve.calls == [("jobs.example.com", 80)]


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.17.0.2",
        "192.168.1.1",
        "169.254.169.254",
        "0.0.0.0",
        "100.64.0.1",
        "224.0.0.1",
        "::1",
        "fe80::1%eth0",
        "fd00::1",
        "::ffff:127.0.0.1",
    ],
)
async def test_private_address_is_refused(address: str) -> None:
    with pytest.raises(UnsafeUrlError, match="private or local"):
        await check_public_url("https://jobs.example.com/", FakeResolver(address))


async def test_one_private_address_among_public_ones_is_refused() -> None:
    with pytest.raises(UnsafeUrlError, match="private or local"):
        await check_public_url("https://x.example.com/", FakeResolver("93.184.215.14", "10.0.0.1"))


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1/", "http://[::1]/admin", "http://169.254.169.254/latest/meta-data/"],
)
async def test_private_ip_in_the_link_is_refused_without_resolving(url: str) -> None:
    resolve = FakeResolver("93.184.215.14")

    with pytest.raises(UnsafeUrlError, match="private or local"):
        await check_public_url(url, resolve)

    assert resolve.calls == []


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("ftp://jobs.example.com/file", "only http and https"),
        ("file:///etc/passwd", "only http and https"),
        ("javascript:alert(1)", "only http and https"),
        ("jobs.example.com/vacancy", "only http and https"),
        ("https://user:secret@jobs.example.com/", "login or password"),
        ("https://jobs.example.com:8080/", "non-standard port"),
        ("http://jobs.example.com:443/", "non-standard port"),
        ("https://jobs.example.com/" + "a" * 2048, "longer than"),
        ("https://[::1/", "not a valid link"),
        ("http:///path", "no site name"),
    ],
)
async def test_unsupported_link_is_refused(url: str, message: str) -> None:
    with pytest.raises(UnsafeUrlError, match=message):
        await check_public_url(url, FakeResolver("93.184.215.14"))


async def test_unknown_host_is_refused() -> None:
    with pytest.raises(UnsafeUrlError, match="was not found"):
        await check_public_url("https://no-such-host.example/", _no_such_host)


async def test_host_without_addresses_is_refused() -> None:
    with pytest.raises(UnsafeUrlError, match="was not found"):
        await check_public_url("https://empty.example/", FakeResolver())
