"""A small, polite site crawler.

* Obeys robots.txt for its own user agent (and its Crawl-delay, up to 5 s).
* Low concurrency, a delay after every request and a total time budget.
* Page and depth limits are clamped to hard maximums.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import httpx

from . import config, robots
from .audit import parse_directives
from .fetcher import fetch
from .htmlparse import host_of, normalise_url, parse_page
from .netsafe import BlockedURLError, make_client, validate_url
from .sitemap import discover, fetch_sitemap

log = logging.getLogger(__name__)

_SKIP_EXT = (
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif", ".svg", ".ico", ".bmp", ".tif", ".tiff",
    ".pdf", ".zip", ".gz", ".tar", ".rar", ".7z", ".exe", ".dmg", ".msi", ".apk",
    ".mp3", ".mp4", ".m4a", ".mov", ".avi", ".wmv", ".webm", ".ogg", ".wav", ".flac",
    ".css", ".js", ".mjs", ".json", ".xml", ".rss", ".atom", ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv",
)


@dataclass
class PageResult:
    url: str
    depth: int
    final_url: str | None = None
    status: int | None = None
    hops: int = 0
    response_ms: int | None = None
    content_type: str | None = None
    title: str | None = None
    meta_description: str | None = None
    h1_count: int | None = None
    canonical: str | None = None
    noindex: bool = False
    word_count: int | None = None
    error: str | None = None
    blocked_by_robots: bool = False
    out_links: int = 0

    def summary(self, inlinks: int) -> dict[str, Any]:
        d: dict[str, Any] = {
            "url": self.url,
            "status": self.status,
            "depth": self.depth,
            "inlinks": inlinks,
            "title": self.title,
            "title_length": len(self.title) if self.title else 0,
            "meta_description_length": len(self.meta_description) if self.meta_description else 0,
            "h1_count": self.h1_count,
            "canonical": self.canonical,
            "noindex": self.noindex,
        }
        if self.final_url and self.final_url != self.url:
            d["final_url"] = self.final_url
            d["redirect_hops"] = self.hops
        if self.word_count is not None:
            d["word_count"] = self.word_count
        if self.response_ms is not None:
            d["response_ms"] = self.response_ms
        if self.error:
            d["error"] = self.error
        if self.blocked_by_robots:
            d["blocked_by_robots"] = True
        if self.content_type and "html" not in self.content_type:
            d["content_type"] = self.content_type
        return d


@dataclass
class CrawlState:
    scope_hosts: set[str]
    same_host_only: bool
    base_domain: str
    max_pages: int
    max_depth: int
    deadline: float
    delay: float
    scheduled: set[str] = field(default_factory=set)
    pages: dict[str, PageResult] = field(default_factory=dict)
    inlinks: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    robots_cache: dict[str, Any] = field(default_factory=dict)
    stopped_reason: str | None = None

    def in_scope(self, url: str) -> bool:
        host = host_of(url)
        if host in self.scope_hosts:
            return True
        if self.same_host_only:
            return False
        return host == self.base_domain or host.endswith("." + self.base_domain)


def _base_domain(host: str) -> str:
    return host[4:] if host.startswith("www.") else host


async def _robots_rules(state: CrawlState, url: str, client: httpx.AsyncClient) -> Any:
    origin = str(httpx.URL(url).copy_with(path="/", query=None, fragment=None))
    if origin not in state.robots_cache:
        status, text, _ = await robots.fetch_robots(url, client=client)
        if status is None or status >= 500 or status == 429:
            state.robots_cache[origin] = ("deny", [], None)
        elif not 200 <= status < 300:
            state.robots_cache[origin] = ("allow", [], None)
        else:
            parsed = robots.parse_robots(text or "")
            _, rules, delay = robots.rules_for(parsed, config.ROBOTS_TOKEN)
            state.robots_cache[origin] = ("rules", rules, delay)
    return state.robots_cache[origin]


async def _allowed(state: CrawlState, url: str, client: httpx.AsyncClient) -> bool:
    mode, rules, _ = await _robots_rules(state, url, client)
    if mode == "deny":
        return False
    if mode == "allow":
        return True
    return robots.evaluate(rules, robots.path_of(url))[0]


async def _crawl_one(state: CrawlState, url: str, depth: int, client: httpx.AsyncClient,
                     queue: asyncio.Queue[tuple[str, int]]) -> None:
    page = PageResult(url=url, depth=depth)
    state.pages[url] = page
    if not await _allowed(state, url, client):
        page.blocked_by_robots = True
        page.error = "disallowed by robots.txt for " + config.ROBOTS_TOKEN
        return
    res = await fetch(url, client=client, max_bytes=config.MAX_HTML_BYTES,
                      read_body=lambda r: "html" in r.headers.get("content-type", "").lower())
    page.final_url = res.final_url
    page.status = res.status
    page.hops = res.redirect_count
    page.response_ms = res.chain[-1].elapsed_ms if res.chain else None
    page.content_type = res.content_type or None
    page.error = res.error
    if res.status in (429, 503):
        # The server asks us to slow down: back off for the rest of the crawl.
        state.delay = min(config.CRAWL_MAX_CRAWL_DELAY, max(state.delay * 2, 2.0))
    final = normalise_url(res.final_url, res.final_url) or res.final_url
    if res.redirect_count:
        # Analyse the target under its own URL, once, instead of under the redirecting URL.
        state.inlinks[final].add(url)
        if (state.in_scope(final) and final not in state.scheduled and len(state.scheduled) < state.max_pages
                and depth <= state.max_depth):
            state.scheduled.add(final)
            queue.put_nowait((final, depth))
        return
    header = parse_directives(",".join(res.headers.get_list("x-robots-tag")) if res.headers else "")
    if any(d in ("noindex", "none") for d in header["all"] + header["by_agent"].get("googlebot", [])):
        page.noindex = True
    if not (res.body and res.is_html and res.status == 200 and state.in_scope(res.final_url)):
        return
    parsed = parse_page(res.text(), res.final_url)
    page.title = parsed.title
    page.meta_description = parsed.descriptions[0] if parsed.descriptions else None
    page.h1_count = sum(1 for h in parsed.headings if h["level"] == 1)
    page.canonical = parsed.canonicals[0]["href"] if parsed.canonicals else None
    page.word_count = parsed.word_count
    meta = parse_directives(",".join(parsed.meta_robots + parsed.bot_metas.get("googlebot", [])))
    if any(d in ("noindex", "none") for d in meta["all"]):
        page.noindex = True
    follow = not any(d in ("nofollow", "none") for d in meta["all"])
    page.out_links = len(parsed.links)
    for link in parsed.links:
        target = link.url
        if not state.in_scope(target):
            continue
        state.inlinks[target].add(url)
        if not follow or depth + 1 > state.max_depth:
            continue
        if target in state.scheduled or len(state.scheduled) >= state.max_pages:
            continue
        if httpx.URL(target).path.lower().endswith(_SKIP_EXT):
            continue
        state.scheduled.add(target)
        queue.put_nowait((target, depth + 1))


async def _worker(state: CrawlState, client: httpx.AsyncClient, queue: asyncio.Queue[tuple[str, int]]) -> None:
    while True:
        url, depth = await queue.get()
        try:
            if time.monotonic() > state.deadline:
                state.stopped_reason = state.stopped_reason or "time budget reached"
                continue
            try:
                await _crawl_one(state, url, depth, client, queue)
            except Exception as exc:  # keep crawling when one page misbehaves
                log.debug("crawl error for %s: %s", url, exc)
                state.pages.setdefault(url, PageResult(url=url, depth=depth)).error = str(exc)
            await asyncio.sleep(state.delay)
        finally:
            queue.task_done()


def _findings(state: CrawlState, sitemap_urls: list[str] | None) -> dict[str, Any]:
    pages = list(state.pages.values())
    ok_html = [p for p in pages if p.status == 200 and p.h1_count is not None]

    def sources(u: str) -> list[str]:
        return sorted(state.inlinks.get(u, set()))[:10]

    broken = [{"url": p.url, "status": p.status, "error": p.error, "linked_from": sources(p.url)}
              for p in pages if not p.blocked_by_robots and p.status != 429
              and (p.status is None or p.status >= 400)]
    rate_limited = [p.url for p in pages if p.status == 429]
    redirects = [{"url": p.url, "final_url": p.final_url, "hops": p.hops, "status": p.status,
                  "linked_from": sources(p.url)} for p in pages if p.hops > 0]
    chains = [r for r in redirects if r["hops"] > 1]

    def dup_groups(attr: str) -> list[dict[str, Any]]:
        groups: dict[str, list[str]] = defaultdict(list)
        for p in ok_html:
            v = getattr(p, attr)
            if v and not p.noindex:
                groups[v.strip().casefold()].append(p.url)
        return [{"value": next(getattr(state.pages[u], attr) for u in urls), "urls": urls[:20], "count": len(urls)}
                for urls in groups.values() if len(urls) > 1]

    def same(a: str | None, b: str | None) -> bool:
        return (normalise_url(a or "", a or "") or a) == (normalise_url(b or "", b or "") or b)

    canon_mismatch = []
    for p in ok_html:
        if p.canonical and not same(p.canonical, p.final_url or p.url):
            target = state.pages.get(p.canonical)
            item: dict[str, Any] = {"url": p.url, "canonical": p.canonical}
            if target is not None:
                item["canonical_status"] = target.status
                if target.noindex:
                    item["canonical_is_noindex"] = True
            canon_mismatch.append(item)

    out: dict[str, Any] = {
        "broken_internal_links": broken,
        "redirected_urls": redirects[:100],
        "redirect_chains": chains[:100],
        "duplicate_titles": dup_groups("title"),
        "duplicate_descriptions": dup_groups("meta_description"),
        "missing_title": [p.url for p in ok_html if not p.title][:100],
        "missing_description": [p.url for p in ok_html if not p.meta_description][:100],
        "missing_h1": [p.url for p in ok_html if p.h1_count == 0][:100],
        "noindex_pages": [p.url for p in pages if p.noindex][:100],
        "canonical_mismatches": canon_mismatch[:100],
        "blocked_by_robots": [p.url for p in pages if p.blocked_by_robots][:100],
        "rate_limited_429": rate_limited[:100],
        "thin_pages_under_200_words": [p.url for p in ok_html if (p.word_count or 0) < 200][:100],
    }
    if sitemap_urls is not None:
        linked = set(state.inlinks.keys()) | set(state.pages.keys())
        in_scope = [u for u in sitemap_urls if state.in_scope(u)]
        orphan = [u for u in in_scope if u not in linked]
        crawled_ok = {p.final_url or p.url for p in ok_html if not p.noindex}
        sm_set = set(in_scope)
        out["sitemap_url_count"] = len(sitemap_urls)
        out["orphan_candidates"] = {
            "count": len(orphan),
            "sample": orphan[:50],
            "note": "In the sitemap but not linked from any crawled page. If the crawl hit its page or time "
                    "limit, many of these may simply be beyond the crawled area.",
        }
        not_in_sm = sorted(u for u in crawled_ok if u not in sm_set)
        out["indexable_pages_missing_from_sitemap"] = {"count": len(not_in_sm), "sample": not_in_sm[:50]}
    return out


async def _sitemap_urls(start_url: str, client: httpx.AsyncClient, limit: int = 50000) -> list[str] | None:
    disc = await discover(start_url, client)
    queue = list(disc["from_robots"]) or list(disc["candidates"])
    found: list[str] = []
    seen: set[str] = set()
    fetched = 0
    any_ok = False
    while queue and fetched < 10 and len(found) < limit:
        sm = queue.pop(0)
        if sm in seen:
            continue
        seen.add(sm)
        try:
            validate_url(sm)
        except BlockedURLError:
            continue
        info = await fetch_sitemap(sm, client)
        fetched += 1
        parsed = info.get("parsed")
        if not parsed or parsed.get("error"):
            continue
        any_ok = True
        queue.extend(s["loc"] for s in parsed["sitemaps"])
        for u in parsed["urls"]:
            n = normalise_url(u["loc"], u["loc"])
            if n:
                found.append(n)
        if not disc["from_robots"] and parsed["kind"] in ("urlset", "sitemapindex"):
            # A default location worked; skip the other defaults.
            queue = [q for q in queue if q not in disc["candidates"]]
    return found[:limit] if any_ok else None


async def crawl(start_url: str, max_pages: int = 50, max_depth: int = 3, same_host_only: bool = True,
                time_budget_seconds: int = config.CRAWL_DEFAULT_BUDGET_SECONDS, include_sitemap: bool = True,
                client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    try:
        validate_url(start_url)
    except BlockedURLError as exc:
        return {"start_url": start_url, "error": str(exc)}
    max_pages = max(1, min(int(max_pages), config.CRAWL_HARD_MAX_PAGES))
    max_depth = max(0, min(int(max_depth), config.CRAWL_HARD_MAX_DEPTH))
    budget = max(5, min(int(time_budget_seconds), config.CRAWL_HARD_BUDGET_SECONDS))
    start = normalise_url(start_url, start_url) or start_url
    started = time.monotonic()
    own = client is None
    cli = client or make_client()
    try:
        # Resolve the start URL first so a redirect to www/https sets the scope.
        first = await fetch(start, client=cli, read_body=False)
        if first.error_type == "blocked":
            return {"start_url": start_url, "error": first.error}
        host = host_of(start)
        scope = {host}
        final_host = host_of(first.final_url)
        if final_host and _base_domain(final_host) == _base_domain(host):
            scope.add(final_host)
        state = CrawlState(scope_hosts=scope, same_host_only=same_host_only, base_domain=_base_domain(host),
                           max_pages=max_pages, max_depth=max_depth, deadline=started + budget,
                           delay=config.CRAWL_DELAY_SECONDS)
        _, _, crawl_delay = await _robots_rules(state, start, cli)
        if crawl_delay:
            state.delay = max(state.delay, min(float(crawl_delay), config.CRAWL_MAX_CRAWL_DELAY))
        queue: asyncio.Queue[tuple[str, int]] = asyncio.Queue()
        state.scheduled.add(start)
        queue.put_nowait((start, 0))
        workers = [asyncio.create_task(_worker(state, cli, queue)) for _ in range(config.CRAWL_CONCURRENCY)]
        try:
            await asyncio.wait_for(queue.join(), timeout=budget + config.FETCH_DEADLINE + 5)
        except asyncio.TimeoutError:
            state.stopped_reason = "time budget reached"
        finally:
            for w in workers:
                w.cancel()
            await asyncio.gather(*workers, return_exceptions=True)

        sitemap_urls = None
        sitemap_note = None
        if include_sitemap:
            try:
                sitemap_urls = await asyncio.wait_for(_sitemap_urls(first.final_url or start, cli), timeout=25)
            except Exception as exc:
                sitemap_note = f"sitemap could not be read: {exc}"
            if sitemap_urls is None and sitemap_note is None:
                sitemap_note = "no sitemap found"

        if state.stopped_reason is None and len(state.scheduled) >= max_pages:
            state.stopped_reason = "page limit reached"
        pages_sorted = sorted(state.pages.values(), key=lambda p: (p.depth, p.url))
        report: dict[str, Any] = {
            "start_url": start,
            "scope_hosts": sorted(scope) if same_host_only else [state.base_domain, "*." + state.base_domain],
            "user_agent": config.USER_AGENT,
            "limits": {"max_pages": max_pages, "max_depth": max_depth, "time_budget_seconds": budget,
                       "concurrency": config.CRAWL_CONCURRENCY, "delay_seconds": state.delay},
            "pages_crawled": len(state.pages),
            "elapsed_seconds": round(time.monotonic() - started, 1),
            "stopped_reason": state.stopped_reason or "all reachable pages within limits crawled",
            "limitations": "Static HTML only (no JavaScript). External links are not checked.",
            "findings": _findings(state, sitemap_urls),
            "pages": [p.summary(len(state.inlinks.get(p.url, set()))) for p in pages_sorted],
        }
        if sitemap_note:
            report["sitemap_note"] = sitemap_note
        f = report["findings"]
        report["summary"] = {
            "broken_internal_links": len(f["broken_internal_links"]),
            "redirected_urls": len(f["redirected_urls"]),
            "redirect_chains": len(f["redirect_chains"]),
            "duplicate_title_groups": len(f["duplicate_titles"]),
            "duplicate_description_groups": len(f["duplicate_descriptions"]),
            "missing_h1": len(f["missing_h1"]),
            "noindex_pages": len(f["noindex_pages"]),
            "canonical_mismatches": len(f["canonical_mismatches"]),
            "orphan_candidates": f.get("orphan_candidates", {}).get("count"),
        }
        return report
    finally:
        if own:
            await cli.aclose()
