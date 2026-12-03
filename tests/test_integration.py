"""Integration tests against the local fixture site (DORUVA_SEO_ALLOW_PRIVATE=1 in tests only)."""

from __future__ import annotations

import pytest

from doruva_seo_mcp import audit, config, crawler, redirects, robots, server, sitemap
from fixture_site import FixtureServer

pytestmark = pytest.mark.usefixtures("allow_private")


def codes(report: dict) -> set[str]:
    return {i["code"] for i in report["issues"]}


async def test_audit_home(site: FixtureServer) -> None:
    r = await audit.audit(site.base + "/")
    assert r["status"] == 200
    assert r["title"]["text"].startswith("Fixture home page")
    assert r["title"]["pixel_width"] > 0
    assert r["canonical"]["status"] == "self"
    assert r["indexability"]["indexable"] is True
    assert r["headings"]["counts"]["h1"] == 1 and r["headings"]["skipped_levels"] == 1
    assert r["links"]["nofollow"] == 1 and r["links"]["external"] == 1 and r["links"]["javascript_links"] == 1
    assert r["images"]["missing_alt"] == 1 and r["images"]["empty_alt"] == 1
    assert r["structured_data"]["json_ld_types"] == {"Organization": 1, "Product": 1}
    assert r["structured_data"]["property_errors"] >= 1
    assert r["word_count"] > 250
    assert r["robots_txt"]["allowed"] is True
    c = codes(r)
    assert {"heading_skips", "img_alt_missing", "schema_required_missing", "javascript_links"} <= c
    severities = [i["severity"] for i in r["issues"]]
    assert severities == sorted(severities, key=lambda s: audit.SEVERITY_ORDER[s])
    assert all(i["fix"] for i in r["issues"])
    assert "JavaScript" in r["limitations"]
    # Honest user agent.
    assert any(ua == config.USER_AGENT for _, ua in site.hits)


async def test_audit_noindex_and_header(site: FixtureServer) -> None:
    r = await audit.audit(site.base + "/noindex-page")
    assert r["indexability"]["indexable"] is False
    assert r["robots_directives"]["noindex_meta"] is True
    r = await audit.audit(site.base + "/xrobots")
    assert r["robots_directives"]["noindex_header"] is True
    assert r["indexability"]["indexable"] is False


async def test_audit_redirect_canonical_robots_and_errors(site: FixtureServer) -> None:
    r = await audit.audit(site.base + "/chain1")
    assert r["redirect_count"] == 2 and r["final_url"] == site.base + "/about"
    assert "redirects" in codes(r)
    r = await audit.audit(site.base + "/canon-other")
    assert r["canonical"]["status"] == "other" and not r["indexability"]["indexable"]
    r = await audit.audit(site.base + "/blocked/secret")
    assert r["robots_txt"]["allowed"] is False and not r["indexability"]["indexable"]
    r = await audit.audit(site.base + "/missing")
    assert r["status"] == 404 and "http_status" in codes(r)
    r = await audit.audit(site.base + "/no-h1")
    assert "h1_missing" in codes(r)


async def test_audit_truncates_large_html(site: FixtureServer) -> None:
    r = await audit.audit(site.base + "/big")
    assert r["body_truncated"] is True and r["body_bytes"] == config.MAX_HTML_BYTES


async def test_redirect_to_metadata_blocked_even_when_private_allowed(site: FixtureServer) -> None:
    r = await redirects.check(site.base + "/to-metadata", check_variants=False)
    assert r["error"] and "169.254.169.254" in r["error"]


async def test_private_blocked_without_flag(site: FixtureServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DORUVA_SEO_ALLOW_PRIVATE")
    r = await audit.audit(site.base + "/")
    assert "error" in r and "blocked" in r["error"]
    r = await server.check_robots(site.base + "/")
    assert "error" in r


async def test_check_robots(site: FixtureServer) -> None:
    r = await robots.check(site.base + "/blocked/x", "Googlebot")
    assert r["allowed"] is False and r["matched_rule"]["path"] == "/blocked/"
    assert r["sitemaps"] == [site.base + "/sitemap.xml"]
    r = await robots.check(site.base + "/about", "Bingbot")
    assert r["allowed"] is True


async def test_check_redirects(site: FixtureServer) -> None:
    r = await redirects.check(site.base + "/chain1", check_variants=False)
    assert r["hops"] == 2 and [h["status"] for h in r["chain"]] == [302, 301, 200]
    msgs = " ".join(f["message"] for f in r["findings"])
    assert "2 hops" in msgs and "temporary" in msgs
    r = await redirects.check(site.base + "/loop-a", check_variants=False)
    assert r["loop"] is True
    assert any("loop" in f["message"].lower() for f in r["findings"])


async def test_check_sitemap(site: FixtureServer) -> None:
    r = await sitemap.check(site.base + "/", sample_size=20)
    assert r["sitemaps_discovered"] == [site.base + "/sitemap.xml"]
    assert len(r["sitemaps"]) == 3
    assert any(s.get("compressed") for s in r["sitemaps"])
    assert r["url_count"] == 8
    assert r["other_host_urls"]["count"] == 1
    assert r["blocked_by_robots_txt"]["count"] == 1
    assert r["lastmod"]["invalid_format"] == 1
    sample = r["sample"]
    assert {s["url"] for s in sample["non_200"]} == {site.base + "/missing", "https://other-host.example/page"} \
        or site.base + "/missing" in {s["url"] for s in sample["non_200"]}
    assert site.base + "/noindex-page" in sample["noindex"]
    assert any(f["severity"] == "error" for f in r["findings"])


async def test_sitemap_bomb_is_refused(site: FixtureServer) -> None:
    r = await sitemap.check(site.base + "/bomb.xml.gz", sample_size=0)
    assert r["sitemaps"][0]["error"]
    assert "exceeds" in r["sitemaps"][0]["error"]


async def test_crawl_site(site: FixtureServer) -> None:
    site.hits.clear()
    r = await crawler.crawl(site.base + "/", max_pages=30, max_depth=3, time_budget_seconds=60)
    f = r["findings"]
    urls = {p["url"] for p in r["pages"]}
    assert site.base + "/about" in urls
    broken = {b["url"]: b for b in f["broken_internal_links"]}
    assert site.base + "/missing" in broken
    assert broken[site.base + "/missing"]["linked_from"] == [site.base + "/"]
    assert {x["url"] for x in f["redirect_chains"]} == {site.base + "/chain1"}
    assert site.base + "/old" in {x["url"] for x in f["redirected_urls"]}
    assert [g["count"] for g in f["duplicate_titles"]] == [2]
    groups = {g["value"]: g for g in f["duplicate_descriptions"]}
    assert groups["Same description"]["count"] == 2
    assert groups["A fixture page used by tests."]["count"] >= 3
    assert site.base + "/no-h1" in f["missing_h1"]
    assert site.base + "/noindex-page" in f["noindex_pages"]
    assert site.base + "/xrobots" in f["noindex_pages"]
    assert {c["url"] for c in f["canonical_mismatches"]} == {site.base + "/canon-other"}
    assert f["blocked_by_robots"] == [site.base + "/blocked/secret"]
    assert site.base + "/orphan" in f["orphan_candidates"]["sample"]
    home = next(p for p in r["pages"] if p["url"] == site.base + "/")
    assert home["depth"] == 0 and home["inlinks"] >= 1
    # robots.txt-disallowed URLs are never requested.
    assert ("/blocked/secret", config.USER_AGENT) not in site.hits


async def test_crawl_limits_are_clamped(site: FixtureServer) -> None:
    r = await crawler.crawl(site.base + "/", max_pages=10_000, max_depth=99, time_budget_seconds=10_000,
                            include_sitemap=False)
    assert r["limits"]["max_pages"] == config.CRAWL_HARD_MAX_PAGES
    assert r["limits"]["max_depth"] == config.CRAWL_HARD_MAX_DEPTH
    assert r["limits"]["time_budget_seconds"] == config.CRAWL_HARD_BUDGET_SECONDS
    r = await crawler.crawl(site.base + "/", max_pages=3, include_sitemap=False)
    assert r["pages_crawled"] <= 3


async def test_validate_schema_tool(site: FixtureServer) -> None:
    r = await server.validate_schema(url=site.base + "/")
    assert r["types_found"] == {"Organization": 1, "Product": 1}
    assert r["rich_results_test_url"].startswith("https://search.google.com/test/rich-results?url=")
    r = await server.validate_schema()
    assert "error" in r
