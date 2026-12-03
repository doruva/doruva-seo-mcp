"""HTTP fetching with manual redirects, size caps and timing."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from . import config
from .netsafe import BlockedURLError, make_client, validate_url

REDIRECT_CODES = {301, 302, 303, 307, 308}


@dataclass
class Hop:
    url: str
    status: int | None
    location: str | None = None
    elapsed_ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"url": self.url, "status": self.status, "location": self.location, "elapsed_ms": self.elapsed_ms}


@dataclass
class FetchResult:
    requested_url: str
    final_url: str
    status: int | None = None
    headers: httpx.Headers = field(default_factory=httpx.Headers)
    body: bytes = b""
    truncated: bool = False
    chain: list[Hop] = field(default_factory=list)
    elapsed_ms: int = 0
    error: str | None = None
    error_type: str | None = None
    loop: bool = False
    too_many_redirects: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and self.status is not None

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";", 1)[0].strip().lower()

    @property
    def is_html(self) -> bool:
        ct = self.content_type
        return ct in ("text/html", "application/xhtml+xml") or (not ct and self.body.lstrip()[:1] == b"<")

    @property
    def redirect_count(self) -> int:
        return max(0, len(self.chain) - 1)

    def text(self) -> str:
        return decode_body(self.body, self.headers.get("content-type", ""))

    def chain_dicts(self) -> list[dict[str, Any]]:
        return [h.as_dict() for h in self.chain]


_META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([a-zA-Z0-9_\-:.]+)""", re.I)


def decode_body(body: bytes, content_type: str = "") -> str:
    """Decode a response body using the header charset, a meta tag or UTF-8."""
    charset = None
    m = re.search(r"charset\s*=\s*[\"']?([\w\-:.]+)", content_type or "", re.I)
    if m:
        charset = m.group(1)
    if body.startswith(b"\xef\xbb\xbf"):
        charset = "utf-8"
    if not charset:
        mm = _META_CHARSET.search(body[:4096])
        if mm:
            charset = mm.group(1).decode("ascii", "ignore")
    for enc in (charset, "utf-8"):
        if not enc:
            continue
        try:
            return body.decode(enc, errors="replace")
        except LookupError:
            continue
    return body.decode("utf-8", errors="replace")


def _error_kind(exc: Exception) -> str:
    if isinstance(exc, BlockedURLError):
        return "blocked"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.ConnectError):
        return "connect"
    if isinstance(exc, httpx.HTTPError):
        return "http"
    return "other"


def _describe(exc: Exception) -> str:
    # httpx wraps errors raised in the transport; surface the original message.
    cause = exc.__cause__ or exc.__context__
    if isinstance(cause, BlockedURLError):
        return str(cause)
    text = str(exc) or exc.__class__.__name__
    return text


def _unwrap_blocked(exc: Exception) -> BlockedURLError | None:
    seen = 0
    cur: BaseException | None = exc
    while cur is not None and seen < 6:
        if isinstance(cur, BlockedURLError):
            return cur
        cur = cur.__cause__ or cur.__context__
        seen += 1
    return None


async def fetch(
    url: str,
    *,
    client: httpx.AsyncClient | None = None,
    method: str = "GET",
    max_bytes: int = config.MAX_HTML_BYTES,
    read_body: bool | Callable[[httpx.Response], bool] = True,
    max_redirects: int = config.MAX_REDIRECTS,
    follow_redirects: bool = True,
    headers: dict[str, str] | None = None,
) -> FetchResult:
    """Fetch ``url`` following redirects one hop at a time.

    Every hop is validated (scheme, host) and connected through the safe
    transport. The body is read up to ``max_bytes``; ``read_body`` may be a
    predicate on the final response, e.g. to skip non-HTML bodies. The whole
    exchange, redirects included, is limited to ``config.FETCH_DEADLINE``.
    """
    result = FetchResult(requested_url=url, final_url=url)
    started = time.perf_counter()
    try:
        await asyncio.wait_for(
            _fetch_into(result, url, client, method, max_bytes, read_body, max_redirects, follow_redirects,
                        headers),
            timeout=config.FETCH_DEADLINE,
        )
    except asyncio.TimeoutError:
        result.error = f"no complete response within {config.FETCH_DEADLINE:.0f} seconds"
        result.error_type = "timeout"
    result.elapsed_ms = int((time.perf_counter() - started) * 1000)
    return result


async def _fetch_into(
    result: FetchResult,
    url: str,
    client: httpx.AsyncClient | None,
    method: str,
    max_bytes: int,
    read_body: bool | Callable[[httpx.Response], bool],
    max_redirects: int,
    follow_redirects: bool,
    headers: dict[str, str] | None,
) -> None:
    own_client = client is None
    cli = client or make_client()
    seen: set[str] = set()
    current = url
    try:
        while True:
            try:
                parsed = validate_url(current)
            except BlockedURLError as exc:
                result.error, result.error_type = str(exc), "blocked"
                break
            current = str(parsed)
            if current in seen:
                result.loop = True
                result.error, result.error_type = f"redirect loop detected at {current}", "loop"
                break
            seen.add(current)
            hop = Hop(url=current, status=None)
            result.chain.append(hop)
            hop_start = time.perf_counter()
            try:
                req = cli.build_request(method, parsed, headers=headers)
                resp = await cli.send(req, stream=True)
            except Exception as exc:
                blocked = _unwrap_blocked(exc)
                if blocked is not None:
                    result.error, result.error_type = str(blocked), "blocked"
                else:
                    result.error, result.error_type = _describe(exc), _error_kind(exc)
                hop.elapsed_ms = int((time.perf_counter() - hop_start) * 1000)
                break
            try:
                hop.status = resp.status_code
                result.status = resp.status_code
                result.headers = resp.headers
                result.final_url = current
                location = resp.headers.get("location")
                if follow_redirects and resp.status_code in REDIRECT_CODES and location:
                    hop.location = str(parsed.join(location))
                    hop.elapsed_ms = int((time.perf_counter() - hop_start) * 1000)
                    if len(result.chain) > max_redirects:
                        result.too_many_redirects = True
                        result.error = f"more than {max_redirects} redirects"
                        result.error_type = "too_many_redirects"
                        break
                    current = hop.location
                    if resp.status_code == 303:
                        method = "GET"
                    continue
                if resp.status_code in REDIRECT_CODES and location:
                    hop.location = str(parsed.join(location))
                want = read_body(resp) if callable(read_body) else read_body
                if want and method != "HEAD":
                    chunks: list[bytes] = []
                    size = 0
                    async for chunk in resp.aiter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            keep = len(chunk) - (size - max_bytes)
                            chunks.append(chunk[:keep])
                            result.truncated = True
                            break
                        chunks.append(chunk)
                    result.body = b"".join(chunks)
                hop.elapsed_ms = int((time.perf_counter() - hop_start) * 1000)
                break
            except Exception as exc:
                result.error, result.error_type = _describe(exc), _error_kind(exc)
                hop.elapsed_ms = int((time.perf_counter() - hop_start) * 1000)
                break
            finally:
                await resp.aclose()
    finally:
        if own_client:
            await cli.aclose()
