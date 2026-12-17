"""Start the real server over stdio with the MCP SDK client and call tools."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from doruva_seo_mcp import __version__
from fixture_site import FixtureServer

EXPECTED_TOOLS = {
    "audit_page", "crawl_site", "validate_schema", "check_robots", "check_sitemap", "check_redirects",
    "check_ai_visibility",
    "pagespeed", "gsc_list_sites", "gsc_search_analytics", "gsc_inspect_url", "gsc_sitemaps",
}


@asynccontextmanager
async def session(extra_env: dict[str, str] | None = None) -> AsyncIterator[ClientSession]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DORUVA_", "GOOGLE_APPLICATION"))}
    env.update(extra_env or {})
    params = StdioServerParameters(command=sys.executable, args=["-m", "doruva_seo_mcp"], env=env)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        init = await s.initialize()
        assert init.serverInfo.name == "Doruva SEO"
        assert init.serverInfo.version == __version__
        yield s


def structured(result: Any) -> dict[str, Any]:
    assert not result.isError, result.content
    if result.structuredContent is not None:
        data = result.structuredContent
        return data.get("result", data) if set(data) == {"result"} else data
    return json.loads(result.content[0].text)


async def test_handshake_lists_everything() -> None:
    async with session() as s:
        tools = await s.list_tools()
        names = {t.name for t in tools.tools}
        assert names == EXPECTED_TOOLS
        for t in tools.tools:
            assert t.description and len(t.description) > 40
            assert t.annotations is not None and t.annotations.readOnlyHint is True
        prompts = {p.name for p in (await s.list_prompts()).prompts}
        assert {"technical_seo_audit", "schema_review", "page_review"} <= prompts
        p = await s.get_prompt("technical_seo_audit", {"domain": "example.com"})
        assert "check_robots" in p.messages[0].content.text
        resources = await s.list_resources()
        assert any(str(r.uri) == "doruva://seo-checklist" for r in resources.resources)
        res = await s.read_resource("doruva://seo-checklist")
        assert "Core Web Vitals" in res.contents[0].text
        gsc = structured(await s.call_tool("gsc_list_sites", {}))
        assert gsc["configured"] is False
        blocked = structured(await s.call_tool("audit_page", {"url": "http://169.254.169.254/"}))
        assert "error" in blocked


async def test_handshake_local_site(site: FixtureServer) -> None:
    async with session({"DORUVA_SEO_ALLOW_PRIVATE": "1"}) as s:
        r = structured(await s.call_tool("audit_page", {"url": site.base + "/"}))
        assert r["status"] == 200 and r["title"]["text"].startswith("Fixture home")
        r = structured(await s.call_tool("check_robots", {"url": site.base + "/blocked/x"}))
        assert r["allowed"] is False


@pytest.mark.live
async def test_handshake_public_site(online: None) -> None:
    async with session() as s:
        r = structured(await s.call_tool("audit_page", {"url": "https://wordpress.org/"}))
        assert r["status"] == 200
        assert "WordPress" in (r["title"]["text"] or "")
        assert r["indexability"]["indexable"] is True
        r = structured(await s.call_tool("check_robots", {"url": "https://wordpress.org/wp-admin/",
                                                          "user_agent": "Googlebot"}))
        assert r["state"] == "ok", r
        assert r["allowed"] is False
        assert r["matched_rule"]["type"] == "disallow"
        assert r["sitemaps"]
