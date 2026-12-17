"""Hosted (remote) mode: the same server over Streamable HTTP, hardened for public use.

Run with ``doruva-seo-mcp --http``. Differences from the local stdio server:

* Only the public, read-only web tools are exposed. The Search Console tools act on a user's
  own Google account and are not offered in hosted mode.
* Private, loopback, link-local and cloud metadata addresses are always blocked.
* Crawls are capped lower (pages, time) than in the local server.
* Every client gets a request budget, crawls have their own smaller budget, and the number of
  tool calls running at once is limited, so one client cannot use the server against a site.
* Request bodies are size limited, DNS rebinding protection only accepts the configured host
  names, and nothing about the request content is logged.

Environment variables (all optional):

  DORUVA_SEO_HOST              bind address (default 0.0.0.0)
  DORUVA_SEO_PORT              port (default 8000)
  DORUVA_SEO_HTTP_PATH         path of the MCP endpoint (default /mcp; Doruva uses /seo)
  DORUVA_SEO_PUBLIC_HOSTS      comma separated host names clients use (default mcp.doruva.com)
  DORUVA_SEO_TRUST_PROXY       1 to take the client address from CF-Connecting-IP / X-Forwarded-For
                               (set this only behind Cloudflare Tunnel or another trusted proxy)
  DORUVA_SEO_RATE_PER_MINUTE   tool calls per client per minute (default 30)
  DORUVA_SEO_CRAWLS_PER_HOUR   crawl_site calls per client per hour (default 10)
  DORUVA_SEO_MAX_CONCURRENT    tool calls running at once across all clients (default 8)
  DORUVA_SEO_MAX_CRAWLS        crawl_site calls running at once (default 2)
  PAGESPEED_API_KEY            Google API key used for the pagespeed tool
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections import defaultdict, deque
from typing import Any

from . import __version__, config

log = logging.getLogger("doruva_seo_mcp.remote")

REMOTE_TOOLS_REMOVED = ("gsc_list_sites", "gsc_search_analytics", "gsc_inspect_url", "gsc_sitemaps")
MAX_BODY_BYTES = 64 * 1024

REMOTE_INSTRUCTIONS = (
    "SEO analysis tools by Doruva (hosted). Pages are fetched live from Doruva's server with an honest "
    "user agent and analysed as static HTML (JavaScript is not executed). Start with audit_page for a single "
    "URL, crawl_site for site-wide issues, and check_robots / check_sitemap / check_redirects for crawling "
    "problems. check_ai_visibility covers AI search (AI crawler access, llms.txt, entity profiles). "
    "pagespeed calls Google PageSpeed Insights. Only public websites can be checked."
)


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


class Limits:
    def __init__(self) -> None:
        self.per_minute = _int_env("DORUVA_SEO_RATE_PER_MINUTE", 30)
        self.crawls_per_hour = _int_env("DORUVA_SEO_CRAWLS_PER_HOUR", 10)
        self.concurrent = asyncio.Semaphore(_int_env("DORUVA_SEO_MAX_CONCURRENT", 8))
        self.crawls = asyncio.Semaphore(_int_env("DORUVA_SEO_MAX_CRAWLS", 2))
        self._calls: dict[str, deque[float]] = defaultdict(deque)
        self._crawl_calls: dict[str, deque[float]] = defaultdict(deque)

    @staticmethod
    def _take(bucket: deque[float], window: float, limit: int, now: float) -> float | None:
        """Record a call; return seconds to wait if the window is full, else None."""
        while bucket and now - bucket[0] >= window:
            bucket.popleft()
        if len(bucket) >= limit:
            return window - (now - bucket[0])
        bucket.append(now)
        return None

    def check(self, client: str, tool: str | None) -> float | None:
        now = time.monotonic()
        wait = self._take(self._calls[client], 60.0, self.per_minute, now)
        if wait is None and tool == "crawl_site":
            wait = self._take(self._crawl_calls[client], 3600.0, self.crawls_per_hour, now)
        if len(self._calls) > 50_000:  # forget idle clients
            for key in [k for k, v in self._calls.items() if not v][:10_000]:
                self._calls.pop(key, None)
                self._crawl_calls.pop(key, None)
        return wait


def _client_address(scope: dict[str, Any], trust_proxy: bool) -> str:
    if trust_proxy:
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        forwarded = headers.get("cf-connecting-ip") or headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded:
            return forwarded
    client = scope.get("client")
    return client[0] if client else "unknown"


def _tool_name(body: bytes) -> tuple[bool, str | None]:
    """(is a tools/call, tool name) for a JSON-RPC body. Batches count as calls with no name."""
    try:
        msg = json.loads(body or b"null")
    except ValueError:
        return False, None
    if isinstance(msg, list):
        return any(isinstance(m, dict) and m.get("method") == "tools/call" for m in msg), None
    if isinstance(msg, dict) and msg.get("method") == "tools/call":
        params = msg.get("params") or {}
        return True, params.get("name") if isinstance(params, dict) else None
    return False, None


def _jsonrpc_error(body: bytes, code: int, message: str) -> bytes:
    try:
        msg_id = json.loads(body).get("id")
    except Exception:
        msg_id = None
    return json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}).encode()


class GuardMiddleware:
    """Size limit, per-client rate limits and concurrency limits in front of the MCP app."""

    def __init__(self, app: Any, limits: Limits, trust_proxy: bool) -> None:
        self.app = app
        self.limits = limits
        self.trust_proxy = trust_proxy

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"] in ("/healthz", "/health"):
            await _send_json(send, 200, {"status": "ok", "version": __version__})
            return
        if scope["method"] != "POST":
            await self.app(scope, receive, send)
            return

        body = b""
        more = True
        while more:
            message = await receive()
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > MAX_BODY_BYTES:
                await _send_raw(send, 413, _jsonrpc_error(b"", -32600, "Request body too large."))
                return

        is_call, tool = _tool_name(body)
        sent = False

        async def replay() -> dict[str, Any]:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        if not is_call:
            await self.app(scope, replay, send)
            return

        client = _client_address(scope, self.trust_proxy)
        wait = self.limits.check(client, tool)
        if wait is not None:
            what = "crawl_site calls" if tool == "crawl_site" else "requests"
            await _send_raw(send, 429, _jsonrpc_error(
                body, -32000, f"Rate limit reached for {what} on the hosted Doruva SEO server. "
                              f"Try again in {int(wait) + 1} seconds, or run the server locally "
                              f"(uvx doruva-seo-mcp) for unlimited use."),
                extra_headers=[(b"retry-after", str(int(wait) + 1).encode())])
            return

        gate = self.limits.crawls if tool == "crawl_site" else self.limits.concurrent
        if gate.locked():
            await _send_raw(send, 503, _jsonrpc_error(
                body, -32000, "The hosted Doruva SEO server is busy. Try again in a minute."),
                extra_headers=[(b"retry-after", b"30")])
            return
        async with gate:
            await self.app(scope, replay, send)


async def _send_raw(send: Any, status: int, payload: bytes,
                    extra_headers: list[tuple[bytes, bytes]] | None = None) -> None:
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    headers += extra_headers or []
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


async def _send_json(send: Any, status: int, data: dict[str, Any]) -> None:
    await _send_raw(send, status, json.dumps(data).encode())


def configure_hosted(server: Any) -> None:
    """Apply hosted-mode restrictions to the FastMCP instance and shared config."""
    from mcp.server.transport_security import TransportSecuritySettings

    os.environ.pop("DORUVA_SEO_ALLOW_PRIVATE", None)
    config.allow_private = lambda: False  # type: ignore[assignment]
    config.PRIVATE_HINT = " (only public websites can be checked on the hosted server)"
    config.CRAWL_HARD_MAX_PAGES = 100
    config.CRAWL_HARD_BUDGET_SECONDS = 60
    config.CRAWL_DEFAULT_BUDGET_SECONDS = 45

    for name in REMOTE_TOOLS_REMOVED:
        with contextlib.suppress(Exception):
            server.remove_tool(name)
    server._mcp_server.instructions = REMOTE_INSTRUCTIONS

    hosts = [h.strip() for h in os.environ.get("DORUVA_SEO_PUBLIC_HOSTS", "mcp.doruva.com").split(",") if h.strip()]
    allowed = [*hosts, "localhost", "127.0.0.1"]
    port = os.environ.get("DORUVA_SEO_PORT", "8000")
    allowed += [f"{h}:{port}" for h in ("localhost", "127.0.0.1")]
    server.settings.stateless_http = True
    server.settings.json_response = True
    path = "/" + os.environ.get("DORUVA_SEO_HTTP_PATH", "/mcp").strip().strip("/")
    server.settings.streamable_http_path = path
    server.settings.transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=allowed, allowed_origins=[])


def build_app(server: Any) -> Any:
    configure_hosted(server)
    app = server.streamable_http_app()
    return GuardMiddleware(app, Limits(), trust_proxy=config.env_flag("DORUVA_SEO_TRUST_PROXY"))


def run_http(server: Any) -> None:
    import uvicorn

    host = os.environ.get("DORUVA_SEO_HOST", "0.0.0.0")
    port = int(os.environ.get("DORUVA_SEO_PORT", "8000"))
    app = build_app(server)
    log.warning("Doruva SEO MCP %s (hosted) listening on %s:%s%s", __version__, host, port,
                server.settings.streamable_http_path)
    uvicorn.run(app, host=host, port=port, log_level="warning", access_log=False,
                proxy_headers=False, server_header=False, timeout_keep_alive=15)
