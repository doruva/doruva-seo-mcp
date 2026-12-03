"""Outbound request safety (SSRF protection).

Tools in this package fetch URLs chosen by a language model, so every
request is treated as untrusted:

* only http and https URLs are accepted;
* host names are resolved and every resulting address is checked against
  private, loopback, link-local, multicast, reserved and cloud metadata
  ranges (IPv4 and IPv6, including IPv4-mapped and other embedded forms);
* the check happens inside the connection layer, and the socket is opened
  to the address that was checked, so DNS rebinding between "check" and
  "connect" is not possible. Because the connection layer is used for every
  request, each redirect hop is re-checked automatically.

Set DORUVA_SEO_ALLOW_PRIVATE=1 to allow private and loopback addresses for
local development sites. Cloud metadata endpoints stay blocked either way.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import ssl
from collections.abc import Iterable
from typing import Any

import httpcore
import httpx

from . import config

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

# Always blocked, even with DORUVA_SEO_ALLOW_PRIVATE=1.
_ALWAYS_BLOCKED_NETS = [
    ipaddress.ip_network("169.254.0.0/16"),  # link-local, includes AWS/GCP/Azure metadata
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fd00:ec2::254/128"),  # AWS IMDS over IPv6
    ipaddress.ip_network("100.100.100.200/32"),  # Alibaba Cloud metadata
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("::/128"),
]

_NAT64_NETS = [ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48")]

_BLOCKED_HOST_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback", "metadata",
                       "metadata.google.internal", "instance-data", "instance-data.ec2.internal"}
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain", ".home.arpa")


class BlockedURLError(ValueError):
    """Raised when a URL or address is not allowed to be fetched."""


def parse_legacy_ipv4(host: str) -> ipaddress.IPv4Address | None:
    """Parse the inet_aton style IPv4 forms that browsers and libc accept.

    Examples: ``2130706433``, ``0x7f000001``, ``0177.0.0.1``, ``127.1``.
    Returns None when the host is not such a literal.
    """
    parts = host.split(".")
    if parts and parts[-1] == "":
        parts = parts[:-1]
    if not 1 <= len(parts) <= 4:
        return None
    nums: list[int] = []
    for part in parts:
        if not part:
            return None
        try:
            if part.lower().startswith("0x"):
                value = int(part[2:] or "0", 16)
            elif len(part) > 1 and part.startswith("0"):
                value = int(part, 8)
            else:
                if not part.isdigit():
                    return None
                value = int(part, 10)
        except ValueError:
            return None
        nums.append(value)
    # The last part fills all remaining bytes.
    limits = {1: [2**32], 2: [256, 2**24], 3: [256, 256, 2**16], 4: [256, 256, 256, 256]}[len(nums)]
    if any(n >= lim for n, lim in zip(nums, limits)):
        return None
    value = 0
    for n in nums[:-1]:
        value = value * 256 + n
    value = (value << (8 * (4 - len(nums) + 1))) | nums[-1] if len(nums) > 1 else nums[0]
    return ipaddress.IPv4Address(value)


def host_to_ip(host: str) -> IPAddress | None:
    """Return the IP address if ``host`` is an IP literal in any accepted form."""
    h = host.strip().strip("[]")
    if "%" in h:  # IPv6 zone id
        h = h.split("%", 1)[0]
    try:
        return ipaddress.ip_address(h)
    except ValueError:
        pass
    if h and all(c in "0123456789abcdefABCDEFxX." for c in h):
        return parse_legacy_ipv4(h)
    return None


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    found: list[ipaddress.IPv4Address] = []
    if ip.ipv4_mapped is not None:
        found.append(ip.ipv4_mapped)
    if ip.sixtofour is not None:
        found.append(ip.sixtofour)
    if ip.teredo is not None:
        found.extend(ip.teredo)
    if any(ip in net for net in _NAT64_NETS):
        found.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    # Deprecated IPv4-compatible form ::a.b.c.d
    if int(ip) >> 32 == 0 and int(ip) > 1:
        found.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return found


def blocked_reason(ip: IPAddress, allow_private: bool | None = None) -> str | None:
    """Return why ``ip`` must not be contacted, or None when it is fine."""
    if allow_private is None:
        allow_private = config.allow_private()
    candidates: list[IPAddress] = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        candidates.extend(_embedded_ipv4(ip))
    for cand in candidates:
        for net in _ALWAYS_BLOCKED_NETS:
            if cand.version == net.version and cand in net:
                return f"{cand} is a link-local, metadata or unspecified address"
        if cand.is_multicast:
            return f"{cand} is a multicast address"
        if allow_private:
            continue
        if cand.is_loopback:
            return f"{cand} is a loopback address"
        if cand.is_private:
            return f"{cand} is a private address"
        if cand.is_reserved:
            return f"{cand} is a reserved address"
        if not cand.is_global:
            return f"{cand} is not a public address"
    return None


def check_host_name(host: str) -> None:
    """Reject host names that always point to the local machine or network."""
    if config.allow_private():
        return
    h = host.strip().strip("[]").rstrip(".").lower()
    if not h:
        raise BlockedURLError("URL has no host")
    if h in _BLOCKED_HOST_NAMES or h.endswith(_BLOCKED_HOST_SUFFIXES):
        raise BlockedURLError(f"host '{h}' points to a local or internal network")
    if "." not in h and host_to_ip(h) is None:
        raise BlockedURLError(f"host '{h}' is not a public domain name")


def validate_url(url: str) -> httpx.URL:
    """Check scheme and host of a URL before any network activity.

    Literal IP hosts (including decimal and hex forms) are checked here; host
    names are checked again at connect time after DNS resolution.
    """
    if not isinstance(url, str) or not url.strip():
        raise BlockedURLError("URL is empty")
    raw = url.strip()
    if len(raw) > 4096:
        raise BlockedURLError("URL is too long")
    try:
        parsed = httpx.URL(raw)
    except Exception as exc:
        raise BlockedURLError(f"invalid URL: {exc}") from exc
    if parsed.scheme not in ("http", "https"):
        raise BlockedURLError("only http:// and https:// URLs are supported")
    host = parsed.host
    if not host:
        raise BlockedURLError("URL has no host")
    ip = host_to_ip(host)
    if ip is not None:
        reason = blocked_reason(ip)
        if reason:
            raise BlockedURLError(f"blocked address: {reason} (set DORUVA_SEO_ALLOW_PRIVATE=1 for local sites)")
    else:
        check_host_name(host)
    return parsed


async def resolve_checked(host: str, port: int) -> list[str]:
    """Resolve ``host`` and return the addresses that may be contacted.

    Raises BlockedURLError when any resolved address is blocked; a host that
    resolves to a mix of public and private addresses is rejected outright.
    """
    ip = host_to_ip(host)
    if ip is not None:
        reason = blocked_reason(ip)
        if reason:
            raise BlockedURLError(f"blocked address: {reason}")
        return [str(ip)]
    check_host_name(host)
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise httpcore.ConnectError(f"DNS lookup failed for {host}: {exc}") from exc
    addresses: list[str] = []
    for info in infos:
        addr = str(info[4][0]).split("%", 1)[0]
        resolved = ipaddress.ip_address(addr)
        reason = blocked_reason(resolved)
        if reason:
            raise BlockedURLError(f"{host} resolves to a blocked address: {reason}")
        if addr not in addresses:
            addresses.append(addr)
    if not addresses:
        raise httpcore.ConnectError(f"no addresses found for {host}")
    return addresses


class SafeNetworkBackend(httpcore.AsyncNetworkBackend):
    """Network backend that resolves, checks and pins the address it connects to."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend | None = None) -> None:
        self._inner = inner or httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        addresses = await resolve_checked(host, port)
        last_exc: Exception | None = None
        for addr in addresses[:4]:
            try:
                return await self._inner.connect_tcp(
                    addr, port, timeout=timeout, local_address=local_address, socket_options=socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout, OSError) as exc:
                last_exc = exc
        assert last_exc is not None
        raise last_exc

    async def connect_unix_socket(
        self, path: str, timeout: float | None = None, socket_options: Iterable[Any] | None = None
    ) -> httpcore.AsyncNetworkStream:
        raise BlockedURLError("unix sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def safe_transport() -> httpx.AsyncHTTPTransport:
    """An httpx transport whose connections go through SafeNetworkBackend."""
    ctx = ssl.create_default_context()
    transport = httpx.AsyncHTTPTransport(verify=ctx, retries=0, http2=False)
    # httpx does not expose the network backend, so swap the pool for one
    # that uses ours. TLS still verifies against the original host name.
    transport._pool = httpcore.AsyncConnectionPool(
        ssl_context=ctx,
        max_connections=20,
        max_keepalive_connections=10,
        keepalive_expiry=10.0,
        http1=True,
        http2=False,
        retries=0,
        network_backend=SafeNetworkBackend(),
    )
    return transport


def default_timeout() -> httpx.Timeout:
    return httpx.Timeout(config.TOTAL_TIMEOUT, connect=config.CONNECT_TIMEOUT, read=config.READ_TIMEOUT)


def make_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """Client for fetching user-supplied URLs. Redirects are followed manually."""
    return httpx.AsyncClient(
        transport=transport or safe_transport(),
        follow_redirects=False,
        trust_env=False,  # proxies would bypass the address checks
        timeout=default_timeout(),
        headers={
            "User-Agent": config.USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en;q=0.9,*;q=0.5",
        },
    )
