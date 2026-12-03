from __future__ import annotations

import gzip
from datetime import datetime, timezone

import pytest

from doruva_seo_mcp.sitemap import SitemapError, gunzip_capped, lastmod_stats, parse_lastmod, parse_sitemap

URLSET = b"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">
  <url><loc>https://e.com/</loc><lastmod>2025-01-02</lastmod>
       <image:image><image:loc>https://e.com/i.png</image:loc></image:image></url>
  <url><loc> https://e.com/a </loc></url>
  <url><lastmod>2025-01-02</lastmod></url>
</urlset>"""

INDEX = b"""<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap><loc>https://e.com/s1.xml</loc><lastmod>2025-01-01T00:00:00Z</lastmod></sitemap>
  <sitemap><loc>https://e.com/s2.xml.gz</loc></sitemap>
</sitemapindex>"""


def test_urlset() -> None:
    res = parse_sitemap(URLSET)
    assert res["kind"] == "urlset"
    assert [u["loc"] for u in res["urls"]] == ["https://e.com/", "https://e.com/a"]
    assert res["urls"][0]["lastmod"] == "2025-01-02"
    assert res["error"] is None


def test_index() -> None:
    res = parse_sitemap(INDEX)
    assert res["kind"] == "sitemapindex"
    assert [s["loc"] for s in res["sitemaps"]] == ["https://e.com/s1.xml", "https://e.com/s2.xml.gz"]
    assert res["urls"] == []


def test_gzip() -> None:
    res = parse_sitemap(gzip.compress(URLSET))
    assert res["kind"] == "urlset" and len(res["urls"]) == 2


def test_gzip_bomb_is_refused() -> None:
    bomb = gzip.compress(b"<urlset>" + b"\0" * (20 * 1024 * 1024), compresslevel=9)
    assert len(bomb) < 100_000
    with pytest.raises(SitemapError):
        gunzip_capped(bomb, max_out=5 * 1024 * 1024)


def test_gunzip_within_limit() -> None:
    data = b"a" * 300_000
    assert gunzip_capped(gzip.compress(data), max_out=300_000) == data


def test_entity_declarations_refused() -> None:
    evil = b"""<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]>
<urlset><url><loc>&lol2;</loc></url></urlset>"""
    res = parse_sitemap(evil)
    assert res["error"] and "DOCTYPE" in res["error"]
    assert res["urls"] == []


def test_broken_and_foreign_xml() -> None:
    assert "parse error" in parse_sitemap(b"<urlset><url><loc>x</loc></url")["error"]
    assert "not a sitemap" in parse_sitemap(b"<html><body>hi</body></html>")["error"]


def test_text_sitemap_and_url_cap() -> None:
    res = parse_sitemap(b"https://e.com/1\nhttps://e.com/2\nnot a url\nhttps://e.com/3\n", max_urls=2)
    assert res["kind"] == "text" and len(res["urls"]) == 2 and res["truncated"]


def test_lastmod_parsing_and_stats() -> None:
    assert parse_lastmod("2025-01-02") == datetime(2025, 1, 2, tzinfo=timezone.utc)
    assert parse_lastmod("2025-01-02T10:11:12+02:00") is not None
    assert parse_lastmod("02/01/2025") is None
    assert parse_lastmod("2025-13-01") is None
    now = datetime(2025, 6, 1, tzinfo=timezone.utc)
    stats = lastmod_stats([{"lastmod": "2025-05-20"}, {"lastmod": "2024-01-01"}, {"lastmod": "bad"},
                           {"lastmod": None}, {"lastmod": "2026-01-01"}], now=now)
    assert stats["missing"] == 1 and stats["invalid_format"] == 1
    assert stats["oldest"] == "2024-01-01" and stats["newest"] == "2026-01-01"
    assert stats["updated_last_30_days"] == 1
    assert stats["future_dated"] == 1
