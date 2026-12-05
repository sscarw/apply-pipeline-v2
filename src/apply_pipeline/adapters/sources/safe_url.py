"""Checks that a link a user gave points at a public website before we fetch it.

A user-supplied link is fetched by our server, so without a check it could make the
server read its own private network (SSRF): localhost, the database container, a
cloud metadata address. A link passes only if it is http(s) on the default port,
carries no login, and every address its host resolves to is a public one.

Known gap: httpx resolves the host again when it connects, so a DNS server that
answers differently the second time (DNS rebinding) is not stopped here. Pinning the
checked address in the transport closes that; it waits for public hosting.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Sequence

import httpx

DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_URL_LENGTH = 2048

# host, port -> the IP addresses the host resolves to.
Resolver = Callable[[str, int], Awaitable[Sequence[str]]]


class UnsafeUrlError(ValueError):
    """The link is not an http(s) link to a public website."""


async def system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


async def check_public_url(url: str, resolve: Resolver) -> httpx.URL:
    """Return the parsed link, or raise UnsafeUrlError saying what is wrong with it."""
    if len(url) > MAX_URL_LENGTH:
        raise UnsafeUrlError(f"the link is longer than {MAX_URL_LENGTH} characters")
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL as error:
        raise UnsafeUrlError(f"not a valid link: {error}") from error

    default_port = DEFAULT_PORTS.get(parsed.scheme)
    if default_port is None:
        raise UnsafeUrlError("only http and https links are supported")
    if not parsed.host:
        raise UnsafeUrlError("the link has no site name")
    if parsed.userinfo:
        raise UnsafeUrlError("links with a login or password are not supported")
    if parsed.port not in (None, default_port):
        raise UnsafeUrlError("links with a non-standard port are not supported")

    for address in await _addresses(parsed.host, default_port, resolve):
        if not _is_public(address):
            raise UnsafeUrlError("the link points at a private or local address")
    return parsed


async def _addresses(host: str, port: int, resolve: Resolver) -> Sequence[str]:
    if _ip(host) is not None:
        return [host]
    try:
        addresses = await resolve(host, port)
    except OSError as error:
        raise UnsafeUrlError(f"the site {host} was not found") from error
    if not addresses:
        raise UnsafeUrlError(f"the site {host} was not found")
    return addresses


def _ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        # "fe80::1%eth0": the zone after "%" is not part of the address.
        return ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return None


def _is_public(address: str) -> bool:
    ip = _ip(address)
    if ip is None:
        return False
    # "::ffff:127.0.0.1" is IPv4 localhost written as IPv6.
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast
