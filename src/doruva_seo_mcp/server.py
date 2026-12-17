"""Doruva SEO MCP server (stdio)."""

from __future__ import annotations

import logging
import sys
from collections.abc import Awaitable
from typing import Annotated, Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import (
    __version__,
    ai_visibility,
    audit,
    config,
    content,
    crawler,
    gsc,
    pagespeed,
    redirects,
    robots,
    schema,
    sitemap,
)
from .fetcher import fetch
from .netsafe import BlockedURLError, validate_url

log = logging.getLogger("doruva_seo_mcp")

INSTRUCTIONS = (
    "SEO analysis tools by Doruva. Pages are fetched live with an honest user agent and analysed as static "
    "HTML (JavaScript is not executed). Start with audit_page for a single URL, crawl_site for site-wide "
    "issues, and check_robots / check_sitemap / check_redirects for crawling problems. check_ai_visibility "
    "covers AI search (AI crawler access, llms.txt, entity profiles). pagespeed calls "
    "Google PageSpeed Insights. gsc_* tools need Search Console credentials and say so when missing."
)

mcp = FastMCP("Doruva SEO", instructions=INSTRUCTIONS, website_url=config.PROJECT_URL, log_level="WARNING")
# Report our own version in serverInfo instead of the SDK's.
mcp._mcp_server.version = __version__


def _read_only(title: str) -> ToolAnnotations:
    """Annotations for tools that only read public or account data; title doubles as the listing name."""
    return ToolAnnotations(title=title, readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                           openWorldHint=True)


Url = Annotated[str, Field(description="Absolute http(s) URL, e.g. https://example.com/page")]


async def _guard(coro: Awaitable[dict[str, Any]], **context: Any) -> dict[str, Any]:
    """Run a tool body and turn unexpected exceptions into a structured error."""
    try:
        return await coro
    except BlockedURLError as exc:
        return {**context, "error": str(exc)}
    except gsc.GSCError as exc:
        return {**context, "error": str(exc)}
    except Exception as exc:
        log.exception("tool failed")
        return {**context, "error": f"{exc.__class__.__name__}: {exc}"}


@mcp.tool(title="Audit a page (on-page SEO)", annotations=_read_only("Audit a page (on-page SEO)"))
async def audit_page(url: Url) -> dict[str, Any]:
    """Fetch one page and return an on-page SEO report.

    Covers: HTTP status, redirect chain and response time; title and meta description with
    length and estimated pixel width (Arial, Google SERP limits ~580px / ~920px); canonical;
    meta robots and X-Robots-Tag; robots.txt verdict for Googlebot; lang, hreflang, viewport;
    H1-H6 outline with skipped levels; word count; Open Graph and Twitter tags; internal,
    external and nofollow link counts; images missing alt; JSON-LD types and errors; an
    indexability verdict with reasons; and a prioritised issue list (error > warning > notice)
    where every issue has a fix hint. Static HTML only: JavaScript is not executed.
    """
    return await _guard(audit.audit(url), url=url)


@mcp.tool(title="Crawl a site", annotations=_read_only("Crawl a site"))
async def crawl_site(
    start_url: Url,
    max_pages: Annotated[int, Field(description="Pages to fetch (1-500, hard cap 500).", ge=1)] = 50,
    max_depth: Annotated[int, Field(description="Link depth from the start URL (0-10).", ge=0)] = 3,
    same_host_only: Annotated[bool, Field(description="Stay on the start host (and its www/non-www twin). "
                                          "False also follows subdomains of the same domain.")] = True,
    time_budget_seconds: Annotated[int, Field(description="Crawl time budget in seconds (5-300). Keep it "
                                               "below your MCP client's tool timeout.", ge=5)] = 50,
    include_sitemap: Annotated[bool, Field(description="Read the XML sitemap to find orphan candidates.")] = True,
) -> dict[str, Any]:
    """Politely crawl a website and report site-level SEO problems.

    Obeys robots.txt for the DoruvaSEO-MCP user agent (including Crawl-delay), uses 4 parallel
    requests with a delay after each, and stops at the page, depth or time limit. Returns
    per-URL summaries (status, title, meta description length, canonical, noindex, depth,
    inlinks) and findings: broken internal links with their source pages, redirects and
    redirect chains, duplicate titles and descriptions, missing H1/title/description, noindex
    pages, canonical mismatches, robots-blocked URLs, orphan candidates (in the sitemap but
    not linked) and indexable pages missing from the sitemap.
    """
    return await _guard(
        crawler.crawl(start_url, max_pages=max_pages, max_depth=max_depth, same_host_only=same_host_only,
                      time_budget_seconds=time_budget_seconds, include_sitemap=include_sitemap),
        start_url=start_url,
    )


@mcp.tool(title="Validate structured data (JSON-LD)", annotations=_read_only("Validate structured data (JSON-LD)"))
async def validate_schema(
    url: Annotated[str | None, Field(description="Page URL to fetch and extract JSON-LD from.")] = None,
    json_ld: Annotated[str | None, Field(description="Raw JSON-LD text, or an HTML snippet containing "
                                         "<script type=\"application/ld+json\"> blocks.")] = None,
) -> dict[str, Any]:
    """Extract and check JSON-LD structured data (including @graph).

    Give either a URL or the JSON-LD itself. Reports JSON parse errors with line and column, the
    schema.org types found, and missing required/recommended properties for common Google rich
    result types: Article/BlogPosting/NewsArticle, Product (+Offer, AggregateRating, Review),
    Organization, LocalBusiness and subtypes, BreadcrumbList, FAQPage, HowTo, Event, Recipe,
    VideoObject, JobPosting and SoftwareApplication. Also returns the Google Rich Results Test
    and Schema Markup Validator links. These checks approximate Google's documentation; the
    Rich Results Test is authoritative.
    """
    async def body() -> dict[str, Any]:
        if url:
            validate_url(url)
            res = await fetch(url, max_bytes=config.MAX_HTML_BYTES)
            if res.error:
                return {"url": url, "error": f"could not fetch the page: {res.error}"}
            out = schema.validate(html=res.text(), url=res.final_url)
            out["url"] = url
            out["status"] = res.status
            if res.status != 200:
                out["warning"] = f"page returned HTTP {res.status}"
            return out
        if json_ld:
            if len(json_ld) > config.MAX_JSON_BYTES:
                return {"error": "json_ld is too large"}
            return schema.validate(json_ld=json_ld)
        return {"error": "Provide either url or json_ld."}

    return await _guard(body(), url=url)


@mcp.tool(title="Check robots.txt for a URL", annotations=_read_only("Check robots.txt for a URL"))
async def check_robots(
    url: Url,
    user_agent: Annotated[str, Field(description="Crawler user agent or product token, e.g. Googlebot, "
                                     "Bingbot, GPTBot, *")] = "Googlebot",
) -> dict[str, Any]:
    """Fetch the site's robots.txt and decide whether a crawler may fetch the URL.

    Uses RFC 9309 / Google semantics: the most specific user-agent group applies (groups with
    the same token are merged, '*' is the fallback); the longest matching rule wins and Allow
    wins ties; '*' and '$' are wildcards. A 4xx robots.txt means allow-all, a 5xx or
    unreachable robots.txt means disallow-all. Returns the decision, the matched group and
    rule (with line number), Crawl-delay and the Sitemap URLs listed.
    """
    async def body() -> dict[str, Any]:
        validate_url(url)
        return await robots.check(url, user_agent or "*")

    return await _guard(body(), url=url)


@mcp.tool(title="Check AI visibility", annotations=_read_only("Check AI visibility"))
async def check_ai_visibility(url: Url) -> dict[str, Any]:
    """Check whether AI assistants and answer engines can read, understand and cite a site.

    Reports robots.txt access for AI search/answer crawlers (OAI-SearchBot, ChatGPT-User,
    Claude-SearchBot, Claude-User, PerplexityBot...) and AI training crawlers (GPTBot, ClaudeBot,
    Google-Extended, CCBot...) next to Googlebot/Bingbot; whether /llms.txt exists and is valid
    Markdown (title, summary, sections, link count); the Organization/Person entity and its sameAs
    profiles in the page's JSON-LD; and nosnippet / max-snippet:0 / noindex directives that keep
    text out of AI answers. Returns a 0-100 score with prioritised fixes.
    """
    async def body() -> dict[str, Any]:
        validate_url(url)
        return await ai_visibility.check(url)

    return await _guard(body(), url=url)


@mcp.tool(title="Check XML sitemaps", annotations=_read_only("Check XML sitemaps"))
async def check_sitemap(
    url: Annotated[str, Field(description="A site URL (sitemaps are discovered) or a sitemap URL.")],
    sample_size: Annotated[int, Field(description="How many sitemap URLs to fetch for status checks "
                                      "(0-100).", ge=0)] = 20,
) -> dict[str, Any]:
    """Find, parse and sanity-check XML sitemaps.

    Discovers sitemaps from robots.txt Sitemap: lines, /sitemap.xml, /sitemap_index.xml and
    /wp-sitemap.xml; follows sitemap indexes; reads gzip sitemaps with size limits. Reports URL
    counts, lastmod statistics, duplicates, URLs on other hosts, http URLs on https sites, URLs
    blocked for Googlebot by robots.txt, and fetches an evenly spaced sample of URLs to flag
    non-200, noindex and canonicalised entries.
    """
    return await _guard(sitemap.check(url, sample_size=sample_size), url=url)


@mcp.tool(title="Trace redirects", annotations=_read_only("Trace redirects"))
async def check_redirects(
    url: Url,
    check_variants: Annotated[bool, Field(description="Also test http/https and www/non-www variants.")] = True,
) -> dict[str, Any]:
    """Follow a URL's redirect chain hop by hop (max 10) and check host/scheme consistency.

    Returns every hop with status code, Location and timing, flags loops, long chains,
    temporary redirects, https-to-http downgrades and error endings; optionally checks that
    the http/https and www/non-www variants all end at the same final URL.
    """
    return await _guard(redirects.check(url, check_variants=check_variants), url=url)


@mcp.tool(name="pagespeed", title="PageSpeed Insights", annotations=_read_only("PageSpeed Insights"))
async def pagespeed_tool(
    url: Url,
    strategy: Annotated[Literal["mobile", "desktop"], Field(description="Device strategy.")] = "mobile",
) -> dict[str, Any]:
    """Run Google PageSpeed Insights (Lighthouse) for a URL.

    Returns the performance and SEO scores, Core Web Vitals field data (LCP, INP, CLS, plus
    FCP/TTFB) from the Chrome UX Report when Google has enough traffic data, lab metrics and
    the top opportunities by estimated savings. Uses the public API; set PAGESPEED_API_KEY for
    a higher quota. Quota errors are returned with a hint instead of failing. A run can take
    up to a minute.
    """
    return await _guard(pagespeed.run(url, strategy=strategy), url=url)




@mcp.tool(title="Search Console: list properties", annotations=_read_only("Search Console: list properties"))
async def gsc_list_sites() -> dict[str, Any]:
    """List the Google Search Console properties the configured credentials can access.

    Requires DORUVA_GSC_CREDENTIALS / GOOGLE_APPLICATION_CREDENTIALS (service account JSON) or an
    OAuth refresh token; without them it returns setup instructions.
    """
    client = gsc.get_client()
    if client is None:
        return gsc.not_configured()
    return await _guard(client.list_sites())


@mcp.tool(title="Search Console: search analytics", annotations=_read_only("Search Console: search analytics"))
async def gsc_search_analytics(
    site_url: Annotated[str, Field(description="Property, e.g. 'https://www.example.com/' or "
                                   "'sc-domain:example.com'.")],
    start_date: Annotated[str, Field(description="YYYY-MM-DD")],
    end_date: Annotated[str, Field(description="YYYY-MM-DD")],
    dimensions: Annotated[list[str] | None, Field(description="Any of query, page, country, device, date, "
                                                  "searchAppearance. Default ['query'].")] = None,
    row_limit: Annotated[int, Field(description="Rows to return (1-25000).", ge=1)] = 100,
    filters: Annotated[list[dict[str, str]] | None, Field(
        description="Optional AND filters: [{\"dimension\": \"page\", \"operator\": \"contains\", "
                    "\"expression\": \"/blog/\"}]. Operators: equals, notEquals, contains, notContains, "
                    "includingRegex, excludingRegex.")] = None,
    search_type: Annotated[str, Field(description="web, image, video, news, discover or googleNews.")] = "web",
) -> dict[str, Any]:
    """Query Search Console performance data: clicks, impressions, CTR and average position.

    Returns rows grouped by the requested dimensions (top queries, pages, countries...).
    Requires Search Console credentials; returns setup instructions otherwise.
    """
    client = gsc.get_client()
    if client is None:
        return gsc.not_configured()
    return await _guard(
        client.search_analytics(site_url, start_date, end_date, dimensions or ["query"], row_limit, filters,
                                search_type),
        site_url=site_url,
    )


@mcp.tool(title="Search Console: inspect URL", annotations=_read_only("Search Console: inspect URL"))
async def gsc_inspect_url(
    site_url: Annotated[str, Field(description="Property that contains the URL.")],
    url: Annotated[str, Field(description="Fully qualified URL to inspect.")],
) -> dict[str, Any]:
    """Run the URL Inspection API: index status, coverage state, robots.txt and fetch state,
    last crawl, Google-selected vs. declared canonical, rich results and (when returned)
    mobile usability. Requires Search Console credentials.
    """
    client = gsc.get_client()
    if client is None:
        return gsc.not_configured()
    return await _guard(client.inspect_url(site_url, url), site_url=site_url, url=url)


@mcp.tool(title="Search Console: sitemaps", annotations=_read_only("Search Console: sitemaps"))
async def gsc_sitemaps(
    site_url: Annotated[str, Field(description="Property, e.g. 'https://www.example.com/' or "
                                   "'sc-domain:example.com'.")],
) -> dict[str, Any]:
    """List sitemaps submitted in Search Console with errors, warnings and submitted URL counts.
    Requires Search Console credentials.
    """
    client = gsc.get_client()
    if client is None:
        return gsc.not_configured()
    return await _guard(client.sitemaps(site_url), site_url=site_url)


@mcp.prompt(title="Technical SEO audit")
def technical_seo_audit(domain: str, max_pages: int = 50) -> str:
    """Step-by-step technical SEO audit of a domain using all Doruva SEO tools."""
    domain = domain.strip().removeprefix("https://").removeprefix("http://").strip("/")
    return content.technical_seo_audit_prompt(domain, max_pages)


@mcp.prompt(title="Structured data review")
def schema_review(url: str) -> str:
    """Review a page's JSON-LD and propose corrected markup."""
    return content.schema_review_prompt(url)


@mcp.prompt(title="On-page review")
def page_review(url: str, keyword: str = "") -> str:
    """On-page review of one URL, optionally for a target keyword."""
    return content.page_review_prompt(url, keyword)


@mcp.resource("doruva://seo-checklist", name="seo_checklist", title="Technical SEO checklist",
              description="A short technical SEO checklist used by the Doruva tools.", mime_type="text/markdown")
def seo_checklist() -> str:
    return content.SEO_CHECKLIST


def main() -> None:
    args = sys.argv[1:]
    if args and args[0] in ("--version", "-V"):
        print(f"doruva-seo-mcp {__version__}")
        return
    if args and args[0] in ("--help", "-h"):
        print("doruva-seo-mcp: MCP server with SEO tools.\n"
              "  doruva-seo-mcp          stdio transport; run it from an MCP client (uvx doruva-seo-mcp)\n"
              "  doruva-seo-mcp --http   hosted mode: Streamable HTTP on /mcp (settings in remote.py)\n"
              "See " + config.PROJECT_URL)
        return
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args and args[0] == "--http":
        from .remote import run_http

        run_http(mcp)
        return
    mcp.run("stdio")


if __name__ == "__main__":
    main()
