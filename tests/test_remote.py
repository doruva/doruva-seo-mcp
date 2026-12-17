"""Hosted (Streamable HTTP) mode: tool set, network restrictions and request limits."""

import contextlib
import importlib
import json

import httpx
import pytest

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
           "MCP-Protocol-Version": "2025-06-18"}


@pytest.fixture()
def app(monkeypatch):
    monkeypatch.setenv("DORUVA_SEO_RATE_PER_MINUTE", "3")
    monkeypatch.setenv("DORUVA_SEO_CRAWLS_PER_HOUR", "1")
    monkeypatch.setenv("DORUVA_SEO_ALLOW_PRIVATE", "1")  # hosted mode must ignore this
    from doruva_seo_mcp import config, remote, server
    importlib.reload(config)
    srv = importlib.reload(server)
    importlib.reload(remote)
    yield remote.build_app(srv.mcp)
    importlib.reload(config)
    importlib.reload(server)


@contextlib.asynccontextmanager
async def session(app):
    transport = httpx.ASGITransport(app=app)
    async with (app.app.router.lifespan_context(app.app),
                httpx.AsyncClient(transport=transport, base_url="http://localhost") as c):
        yield c


async def _post(client, body, host="localhost"):
    return await client.post("/mcp", content=json.dumps(body), headers={**HEADERS, "Host": host})


async def test_health(app):
    async with session(app) as client:
        r = await client.get("/healthz")
        assert r.status_code == 200 and r.json()["status"] == "ok"


async def test_only_public_read_only_tools(app):
    async with session(app) as client:
        r = await _post(client, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = r.json()["result"]["tools"]
        names = {t["name"] for t in tools}
        assert names == {"audit_page", "crawl_site", "validate_schema", "check_robots", "check_sitemap",
                         "check_redirects", "check_ai_visibility", "pagespeed"}
        assert all(t["title"] and t["annotations"]["readOnlyHint"] for t in tools)
        assert all(t["annotations"]["title"] == t["title"] for t in tools)


async def test_private_addresses_blocked_even_if_env_allows(app):
    async with session(app) as client:
        r = await _post(client, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                              "params": {"name": "audit_page", "arguments": {"url": "http://127.0.0.1/"}}})
        text = r.json()["result"]["content"][0]["text"]
        assert "blocked address" in text and "hosted server" in text


async def test_rate_limit_and_crawl_budget(app):
    async with session(app) as client:
        call = {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": "validate_schema", "arguments": {"json_ld": "{\"@type\": \"Thing\"}"}}}
        codes = [(await _post(client, call)).status_code for _ in range(4)]
        assert codes[:3] == [200, 200, 200] and codes[3] == 429


async def test_crawl_has_own_budget(app):
    async with session(app) as client:
        crawl = {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                 "params": {"name": "crawl_site", "arguments": {"start_url": "http://10.0.0.1/"}}}
        first = await _post(client, crawl)
        second = await _post(client, crawl)
        assert first.status_code == 200
        assert second.status_code == 429 and "crawl_site" in second.json()["error"]["message"]


async def test_body_size_and_host_checks(app):
    async with session(app) as client:
        big = {"jsonrpc": "2.0", "id": 6, "method": "tools/list", "params": {"x": "a" * 70000}}
        assert (await _post(client, big)).status_code == 413
        listing = {"jsonrpc": "2.0", "id": 7, "method": "tools/list"}
        assert (await _post(client, listing, host="evil.example")).status_code == 421
