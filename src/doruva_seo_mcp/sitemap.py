"""XML sitemap discovery, parsing and sampling."""

from __future__ import annotations

import asyncio
import io
import re
import time
import zlib
from datetime import datetime, timezone
from typing import Any
from xml.etree import ElementTree as ET

import httpx

from . import config, robots
from .audit import parse_directives
from .fetcher import fetch
from .htmlparse import host_of, parse_page
from .netsafe import BlockedURLError, make_client, validate_url

DEFAULT_PATHS = ["/sitemap.xml", "/sitemap_index.xml", "/wp-sitemap.xml"]
_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")


class SitemapError(ValueError):
    pass


def gunzip_capped(data: bytes, max_out: int = config.MAX_SITEMAP_BYTES) -> bytes:
    """Decompress gzip data, refusing output larger than ``max_out`` (bomb protection)."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = bytearray()
    view = memoryview(data)
    step = 64 * 1024
    for i in range(0, len(view), step):
        chunk = view[i : i + step]
        while chunk:
            out += d.decompress(chunk, max_out + 1 - len(out))
            if len(out) > max_out:
                raise SitemapError(f"decompressed sitemap exceeds {max_out // 1048576} MB")
            chunk = d.unconsumed_tail
        if d.eof:
            break
    out += d.flush()
    if len(out) > max_out:
        raise SitemapError(f"decompressed sitemap exceeds {max_out // 1048576} MB")
    return bytes(out)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _is_sitemap_ns(tag: str) -> bool:
    # Extensions (image:loc, video:...) reuse element names; only the core namespace counts.
    if not isinstance(tag, str) or not tag.startswith("{"):
        return True
    return "sitemaps.org/schemas/sitemap" in tag or "google.com/schemas/sitemap/0" in tag


def parse_sitemap(data: bytes, max_urls: int = config.SITEMAP_MAX_URLS) -> dict[str, Any]:
    """Parse a urlset, sitemapindex or plain-text sitemap.

    Returns {"kind", "urls": [{"loc", "lastmod"}], "sitemaps": [...], "truncated", "error"}.
    """
    if data[:2] == b"\x1f\x8b":
        data = gunzip_capped(data)
    out: dict[str, Any] = {"kind": "unknown", "urls": [], "sitemaps": [], "truncated": False, "error": None}
    head = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n")
    if not head.startswith(b"<"):
        # Text sitemap: one URL per line.
        out["kind"] = "text"
        for line in data.decode("utf-8", "replace").splitlines():
            line = line.strip()
            if line.startswith(("http://", "https://")):
                if len(out["urls"]) >= max_urls:
                    out["truncated"] = True
                    break
                out["urls"].append({"loc": line, "lastmod": None})
        return out
    # Entity declarations are never needed in sitemaps; refusing them blocks
    # entity-expansion attacks before the parser sees the document.
    probe = data[:65536].upper()
    if b"<!DOCTYPE" in probe or b"<!ENTITY" in probe:
        out["error"] = "sitemap contains a DOCTYPE/ENTITY declaration, which is not allowed"
        return out
    entry: dict[str, Any] | None = None
    try:
        for event, el in ET.iterparse(io.BytesIO(data), events=("start", "end")):
            name = _local(el.tag)
            if event == "start":
                if out["kind"] == "unknown" and name in ("urlset", "sitemapindex"):
                    out["kind"] = name
                if name in ("url", "sitemap"):
                    entry = {"loc": None, "lastmod": None}
                continue
            if entry is not None and name in ("loc", "lastmod") and _is_sitemap_ns(el.tag):
                if entry[name] is None:
                    entry[name] = (el.text or "").strip() or None
            elif name in ("url", "sitemap") and entry is not None:
                if entry["loc"]:
                    target = out["urls"] if name == "url" else out["sitemaps"]
                    if len(out["urls"]) + len(out["sitemaps"]) >= max_urls:
                        out["truncated"] = True
                        break
                    target.append(entry)
                entry = None
                el.clear()
    except ET.ParseError as exc:
        out["error"] = f"XML parse error: {exc}"
    if out["kind"] == "unknown" and not out["error"]:
        out["error"] = "not a sitemap (root element is neither urlset nor sitemapindex)"
    return out


def parse_lastmod(value: str | None) -> datetime | None:
    if not value:
        return None
    m = _DATE.match(value.strip())
    if not m:
        return None
    y, mo, d, hh, mm, ss, _tz = m.groups()
    try:
        dt = datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), int(ss or 0), tzinfo=timezone.utc)
    except ValueError:
        return None
    return dt


def lastmod_stats(entries: list[dict[str, Any]], now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    dates = []
    invalid = 0
    missing = 0
    for e in entries:
        lm = e.get("lastmod")
        if not lm:
            missing += 1
            continue
        dt = parse_lastmod(lm)
        if dt is None:
            invalid += 1
        else:
            dates.append(dt)
    stats: dict[str, Any] = {
        "with_lastmod": len(dates) + invalid,
        "missing": missing,
        "invalid_format": invalid,
        "oldest": min(dates).date().isoformat() if dates else None,
        "newest": max(dates).date().isoformat() if dates else None,
        "future_dated": sum(1 for d in dates if (d - now).days > 1),
    }
    for days in (30, 90, 365):
        stats[f"updated_last_{days}_days"] = sum(1 for d in dates if 0 <= (now - d).days <= days)
    if dates and len({d.date() for d in dates}) == 1 and len(dates) > 20:
        stats["note"] = "All entries share the same lastmod date; Google ignores lastmod that is not accurate."
    return stats


async def fetch_sitemap(url: str, client: httpx.AsyncClient) -> dict[str, Any]:
    res = await fetch(url, client=client, max_bytes=config.MAX_SITEMAP_BYTES,
                      headers={"Accept": "application/xml,text/xml,application/gzip,text/plain;q=0.8,*/*;q=0.5"})
    info: dict[str, Any] = {"url": url, "final_url": res.final_url, "status": res.status,
                            "content_type": res.content_type or None, "bytes": len(res.body),
                            "redirects": res.redirect_count, "error": res.error}
    if res.error or res.status != 200:
        info["parsed"] = None
        if not info["error"]:
            info["error"] = f"HTTP {res.status}"
        return info
    if res.truncated:
        info["error"] = f"sitemap larger than {config.MAX_SITEMAP_BYTES // 1048576} MB (protocol limit)"
        info["parsed"] = None
        return info
    info["compressed"] = res.body[:2] == b"\x1f\x8b"
    try:
        info["parsed"] = parse_sitemap(res.body)
    except (SitemapError, zlib.error) as exc:
        info["parsed"] = None
        info["error"] = str(exc)
    return info


def looks_like_sitemap_url(url: str) -> bool:
    path = httpx.URL(url).path.lower()
    return path.endswith((".xml", ".xml.gz", ".gz", ".txt")) or "sitemap" in path


async def discover(site_url: str, client: httpx.AsyncClient) -> dict[str, Any]:
    status, text, robots_url = await robots.fetch_robots(site_url, client=client)
    from_robots: list[str] = []
    if status and 200 <= status < 300 and text:
        from_robots = robots.parse_robots(text).sitemaps[:50]
    origin = httpx.URL(site_url).copy_with(path="/", query=None, fragment=None)
    candidates = list(from_robots)
    for p in DEFAULT_PATHS:
        u = str(origin.copy_with(path=p))
        if u not in candidates:
            candidates.append(u)
    return {"robots_url": robots_url, "robots_status": status, "robots_text": text,
            "from_robots": from_robots, "candidates": candidates}


async def _sample_status(urls: list[str], client: httpx.AsyncClient) -> list[dict[str, Any]]:
    sem = asyncio.Semaphore(config.CRAWL_CONCURRENCY)

    async def one(u: str) -> dict[str, Any]:
        async with sem:
            res = await fetch(u, client=client, follow_redirects=False, max_bytes=2 * 1024 * 1024,
                              read_body=lambda r: "html" in r.headers.get("content-type", "").lower())
            await asyncio.sleep(config.SITEMAP_SAMPLE_DELAY)
        item: dict[str, Any] = {"url": u, "status": res.status, "error": res.error}
        if res.chain and res.chain[0].location:
            item["redirects_to"] = res.chain[0].location
        noindex = False
        header = parse_directives(",".join(res.headers.get_list("x-robots-tag")) if res.headers else "")
        if any(d in ("noindex", "none") for d in header["all"] + header["by_agent"].get("googlebot", [])):
            noindex = True
        if res.body and res.is_html:
            page = parse_page(res.text(), u)
            meta = parse_directives(",".join(page.meta_robots + page.bot_metas.get("googlebot", [])))
            if any(d in ("noindex", "none") for d in meta["all"]):
                noindex = True
            if page.canonicals and page.canonicals[0]["href"] and page.canonicals[0]["href"] != u:
                item["canonical"] = page.canonicals[0]["href"]
        item["noindex"] = noindex
        return item

    return await asyncio.gather(*(one(u) for u in urls))


def _even_sample(items: list[str], n: int) -> list[str]:
    if n <= 0 or not items:
        return []
    if len(items) <= n:
        return list(items)
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


async def check(url: str, sample_size: int = 20, max_sitemaps: int = config.SITEMAP_MAX_CHILD_SITEMAPS,
                client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    try:
        validate_url(url)
    except BlockedURLError as exc:
        return {"url": url, "error": str(exc)}
    sample_size = max(0, min(int(sample_size), config.SITEMAP_MAX_SAMPLE))
    max_sitemaps = max(1, min(int(max_sitemaps), 200))
    own = client is None
    cli = client or make_client()
    try:
        disc = await discover(url, cli)
        report: dict[str, Any] = {
            "input_url": url,
            "robots_txt": {"url": disc["robots_url"], "status": disc["robots_status"],
                           "sitemaps_listed": disc["from_robots"]},
        }
        cache: dict[str, dict[str, Any]] = {}
        if looks_like_sitemap_url(url) and httpx.URL(url).path not in ("", "/"):
            roots = [url]
        elif disc["from_robots"]:
            roots = list(disc["from_robots"])
        else:
            roots = []
            for cand in disc["candidates"]:
                info = await fetch_sitemap(cand, cli)
                if info.get("parsed") and not info["parsed"].get("error"):
                    roots.append(cand)
                    cache[cand] = info
                    break  # one working default location is enough
            if not disc["from_robots"]:
                report.setdefault("findings", []).append(
                    {"severity": "notice", "message": "robots.txt does not list any Sitemap: lines.",
                     "fix": "Add 'Sitemap: https://example.com/sitemap.xml' to robots.txt."})
        report["sitemaps_discovered"] = roots
        if not roots:
            report["error"] = "No sitemap found at robots.txt entries or the default locations " + ", ".join(
                DEFAULT_PATHS)
            return report

        queue = list(roots)
        visited: list[dict[str, Any]] = []
        seen: set[str] = set()
        all_urls: dict[str, dict[str, Any]] = {}
        duplicates = 0
        truncated = False
        started = time.monotonic()
        while queue and len(visited) < max_sitemaps:
            if time.monotonic() - started > config.SITEMAP_TRAVERSAL_SECONDS:
                report["traversal_note"] = (f"Stopped reading child sitemaps after "
                                            f"{config.SITEMAP_TRAVERSAL_SECONDS} s; counts are partial.")
                break
            sm = queue.pop(0)
            if sm in seen:
                continue
            seen.add(sm)
            info = dict(cache.pop(sm, None) or await fetch_sitemap(sm, cli))
            parsed = info.pop("parsed", None)
            entry = {k: v for k, v in info.items() if v is not None}
            if parsed:
                entry["kind"] = parsed["kind"]
                entry["url_count"] = len(parsed["urls"])
                entry["child_sitemaps"] = len(parsed["sitemaps"])
                if parsed["error"]:
                    entry["error"] = parsed["error"]
                if parsed["truncated"]:
                    truncated = True
                if len(parsed["urls"]) > 50000:
                    entry["warning"] = "more than 50,000 URLs (protocol limit)"
                for child in parsed["sitemaps"]:
                    if child["loc"] not in seen:
                        queue.append(child["loc"])
                for u in parsed["urls"]:
                    if u["loc"] in all_urls:
                        duplicates += 1
                    elif len(all_urls) < config.SITEMAP_MAX_URLS:
                        all_urls[u["loc"]] = u
                    else:
                        truncated = True
            visited.append(entry)
        report["sitemaps"] = visited
        report["sitemaps_not_fetched"] = len([q for q in queue if q not in seen])

        entries = list(all_urls.values())
        site_host = host_of(roots[0])
        other_hosts = [e["loc"] for e in entries if host_of(e["loc"]) != site_host]
        site_https = roots[0].startswith("https://")
        insecure = [e["loc"] for e in entries if site_https and e["loc"].startswith("http://")]
        report["url_count"] = len(entries)
        report["duplicate_entries"] = duplicates
        report["url_limit_reached"] = truncated
        report["lastmod"] = lastmod_stats(entries)
        report["other_host_urls"] = {"count": len(other_hosts), "sample": other_hosts[:20]}
        report["http_urls_on_https_site"] = {"count": len(insecure), "sample": insecure[:20]}

        if disc["robots_status"] and 200 <= disc["robots_status"] < 300 and disc["robots_text"]:
            parsed_robots = robots.parse_robots(disc["robots_text"])
            _, rules, _ = robots.rules_for(parsed_robots, "googlebot")
            blocked = [e["loc"] for e in entries if host_of(e["loc"]) == site_host
                       and not robots.evaluate(rules, robots.path_of(e["loc"]))[0]]
            report["blocked_by_robots_txt"] = {"count": len(blocked), "sample": blocked[:20]}

        sample_urls = _even_sample([e["loc"] for e in entries], sample_size)
        safe_sample = []
        for u in sample_urls:
            try:
                validate_url(u)
                safe_sample.append(u)
            except BlockedURLError:
                continue
        sampled = await _sample_status(safe_sample, cli) if safe_sample else []
        non_200 = [s for s in sampled if s["status"] != 200]
        noindex = [s["url"] for s in sampled if s.get("noindex")]
        canon = [{"url": s["url"], "canonical": s["canonical"]} for s in sampled if s.get("canonical")]
        report["sample"] = {
            "checked": len(sampled),
            "ok_200": len(sampled) - len(non_200),
            "non_200": non_200,
            "noindex": noindex,
            "canonicalised_elsewhere": canon,
        }

        findings = report.setdefault("findings", [])
        if other_hosts:
            findings.append({"severity": "error", "message": f"{len(other_hosts)} URL(s) are on another host.",
                             "fix": "A sitemap may only list URLs of its own host unless cross-submission is "
                                    "verified in Search Console."})
        if non_200:
            findings.append({"severity": "error", "message": f"{len(non_200)} of {len(sampled)} sampled URLs do "
                             "not return 200 (redirects, errors).", "fix": "List only final, 200-status URLs."})
        if noindex:
            findings.append({"severity": "error", "message": f"{len(noindex)} sampled URL(s) are noindex.",
                             "fix": "Remove noindex pages from the sitemap, or drop the noindex."})
        if canon:
            findings.append({"severity": "warning", "message": f"{len(canon)} sampled URL(s) canonicalise to a "
                             "different URL.", "fix": "List canonical URLs only."})
        if report.get("blocked_by_robots_txt", {}).get("count"):
            findings.append({"severity": "error", "message": f"{report['blocked_by_robots_txt']['count']} URL(s) "
                             "are disallowed for Googlebot by robots.txt.",
                             "fix": "Unblock them or remove them from the sitemap."})
        if insecure:
            findings.append({"severity": "warning", "message": f"{len(insecure)} http:// URL(s) on an https site.",
                             "fix": "Use the https URLs."})
        if duplicates:
            findings.append({"severity": "notice", "message": f"{duplicates} duplicate URL entries.",
                             "fix": "List each URL once."})
        if report["lastmod"]["invalid_format"]:
            findings.append({"severity": "warning", "message": f"{report['lastmod']['invalid_format']} lastmod "
                             "values are not W3C datetime.", "fix": "Use YYYY-MM-DD or full ISO 8601."})
        for sm in visited:
            if sm.get("error"):
                findings.append({"severity": "error", "message": f"Sitemap {sm['url']}: {sm['error']}",
                                 "fix": "Make the sitemap return 200 with valid XML."})
        return report
    finally:
        if own:
            await cli.aclose()
