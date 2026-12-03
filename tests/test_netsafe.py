from __future__ import annotations

import ipaddress

import httpx
import pytest

from doruva_seo_mcp.fetcher import fetch
from doruva_seo_mcp.netsafe import (
    BlockedURLError,
    SafeNetworkBackend,
    blocked_reason,
    host_to_ip,
    parse_legacy_ipv4,
    resolve_checked,
    validate_url,
)

BLOCKED_URLS = [
    "http://127.0.0.1/",
    "http://127.1/",
    "http://10.0.0.1/",
    "http://10.255.255.255:8080/x",
    "http://172.16.5.4/",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/",
    "http://100.100.100.200/",
    "http://100.64.0.1/",
    "http://0.0.0.0/",
    "http://[::1]/",
    "http://[::ffff:127.0.0.1]/",
    "http://[::ffff:7f00:1]/",
    "http://[::ffff:169.254.169.254]/",
    "http://[fe80::1]/",
    "http://[fc00::1]/",
    "http://[fd00:ec2::254]/",
    "http://[64:ff9b::a00:1]/",  # NAT64 of 10.0.0.1
    "http://[2002:7f00:1::]/",  # 6to4 of 127.0.0.1
    "http://2130706433/",  # decimal 127.0.0.1
    "http://0x7f000001/",  # hex
    "http://0x7f.0.0.1/",
    "http://0177.0.0.1/",  # octal
    "http://017700000001/",
    "http://3232235777/",  # 192.168.1.1
    "http://localhost/",
    "http://LOCALHOST./",
    "http://foo.localhost/",
    "http://printer.local/",
    "http://metadata.google.internal/computeMetadata/v1/",
    "http://intranet/",
    "http://224.0.0.1/",
    "http://255.255.255.255/",
]


@pytest.mark.parametrize("url", BLOCKED_URLS)
def test_blocked_urls(url: str) -> None:
    with pytest.raises(BlockedURLError):
        validate_url(url)


@pytest.mark.parametrize("url", ["ftp://example.com/", "file:///etc/passwd", "gopher://x/", "javascript:alert(1)",
                                 "", "   ", "http://", "data:text/html,hi"])
def test_bad_schemes_and_empty(url: str) -> None:
    with pytest.raises(BlockedURLError):
        validate_url(url)


@pytest.mark.parametrize("url", ["https://example.com/", "http://8.8.8.8/", "https://[2606:4700:4700::1111]/",
                                 "https://sub.example.co.uk:8443/path?q=1"])
def test_public_urls_pass(url: str) -> None:
    assert validate_url(url).scheme in ("http", "https")


def test_legacy_ipv4_forms() -> None:
    assert parse_legacy_ipv4("2130706433") == ipaddress.IPv4Address("127.0.0.1")
    assert parse_legacy_ipv4("0x7f000001") == ipaddress.IPv4Address("127.0.0.1")
    assert parse_legacy_ipv4("0177.0.0.1") == ipaddress.IPv4Address("127.0.0.1")
    assert parse_legacy_ipv4("127.1") == ipaddress.IPv4Address("127.0.0.1")
    assert parse_legacy_ipv4("10.1.2") == ipaddress.IPv4Address("10.1.0.2")
    assert parse_legacy_ipv4("256.1.1.1") is None
    assert parse_legacy_ipv4("4294967296") is None
    assert parse_legacy_ipv4("cafe.be") is None
    assert host_to_ip("[::1]") == ipaddress.IPv6Address("::1")
    assert host_to_ip("example.com") is None


def test_allow_private_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DORUVA_SEO_ALLOW_PRIVATE", "1")
    validate_url("http://127.0.0.1:8080/")
    validate_url("http://localhost/")
    validate_url("http://192.168.0.10/")
    # Metadata and link-local stay blocked even then.
    with pytest.raises(BlockedURLError):
        validate_url("http://169.254.169.254/")
    with pytest.raises(BlockedURLError):
        validate_url("http://[fd00:ec2::254]/")
    assert blocked_reason(ipaddress.ip_address("::ffff:169.254.169.254")) is not None


async def test_resolver_blocks_localhost_name() -> None:
    with pytest.raises(BlockedURLError):
        await resolve_checked("localhost", 80)


async def test_backend_refuses_private_connect() -> None:
    backend = SafeNetworkBackend()
    with pytest.raises(BlockedURLError):
        await backend.connect_tcp("127.0.0.1", 80)
    with pytest.raises(BlockedURLError):
        await backend.connect_unix_socket("/var/run/docker.sock")


async def test_fetch_reports_blocked_without_network() -> None:
    res = await fetch("http://127.0.0.1:9/")
    assert res.error_type == "blocked"
    assert res.status is None


async def test_redirect_to_metadata_is_blocked_per_hop(monkeypatch: pytest.MonkeyPatch) -> None:
    # A public-looking origin that redirects to the metadata service.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "public.example":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        raise AssertionError(f"must not connect to {request.url}")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    res = await fetch("https://public.example/start", client=client)
    await client.aclose()
    assert res.error_type == "blocked"
    assert len(res.chain) == 1 and res.chain[0].status == 302


async def test_redirect_limit_and_loop() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "loop.example":
            return httpx.Response(301, headers={"Location": "/a" if request.url.path == "/b" else "/b"})
        n = int(request.url.path.strip("/") or 0)
        return httpx.Response(301, headers={"Location": f"/{n + 1}"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    res = await fetch("https://many.example/0", client=client)
    assert res.too_many_redirects and len(res.chain) == 11
    res = await fetch("https://loop.example/a", client=client)
    assert res.loop and res.error_type == "loop"
    await client.aclose()


async def test_body_size_cap() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, headers={"Content-Type": "text/html"}, content=b"x" * 10_000)))
    res = await fetch("https://big.example/", client=client, max_bytes=1000)
    await client.aclose()
    assert res.truncated and len(res.body) == 1000
