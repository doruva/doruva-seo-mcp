"""Smoke tests against public sites. Skipped when offline."""

from __future__ import annotations

import pytest

from doruva_seo_mcp import audit, redirects, robots, schema, sitemap
from doruva_seo_mcp.fetcher import fetch

pytestmark = [pytest.mark.live, pytest.mark.usefixtures("online")]


async def test_wordpress_org_audit() -> None:
    r = await audit.audit("https://wordpress.org/")
    assert r["status"] == 200
    assert r["canonical"]["status"] == "self"
    assert r["headings"]["counts"]["h1"] >= 1
    assert r["links"]["internal"] > 5


async def test_mdn_audit_and_schema() -> None:
    r = await audit.audit("https://developer.mozilla.org/en-US/docs/Web/HTML")
    assert r["status"] == 200
    assert r["lang"] and r["lang"].lower().startswith("en")
    assert r["title"]["text"]
    assert r["indexability"]["indexable"] is True
    res = await fetch("https://developer.mozilla.org/en-US/docs/Web/HTML")
    out = schema.validate(html=res.text(), url=res.final_url)
    assert out["rich_results_test_url"].startswith("https://search.google.com/test/rich-results")


async def test_live_robots_and_redirects() -> None:
    r = await robots.check("https://developer.mozilla.org/en-US/docs/Web/HTML", "Googlebot")
    assert r["state"] in ("ok", "missing") and r["allowed"] is True
    rr = await redirects.check("http://wordpress.org/")
    assert rr["final_url"] == "https://wordpress.org/" and rr["hops"] >= 1
    assert rr["consistent"] is True


async def test_live_sitemap() -> None:
    r = await sitemap.check("https://wordpress.org/", sample_size=3, max_sitemaps=3)
    assert r["sitemaps_discovered"]
    assert r["sitemaps"][0]["status"] == 200
