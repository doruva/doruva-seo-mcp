"""Static texts for MCP prompts and resources."""

from __future__ import annotations

SEO_CHECKLIST = """# Doruva technical SEO checklist

## Crawling
- robots.txt returns 200 (or 404) and does not block important paths, CSS or JS.
- robots.txt lists the XML sitemap(s) with `Sitemap:` lines.
- Server errors (5xx) are rare; robots.txt never returns 5xx.

## Indexing
- Important pages return 200, are not `noindex` (meta or X-Robots-Tag) and are not blocked in robots.txt.
- Every indexable page has one self-referencing absolute canonical in `<head>`.
- http, https, www and non-www variants 301-redirect to one version in a single hop.
- No redirect chains or loops; internal links point at final URLs.

## Sitemaps
- Only canonical, indexable, 200-status URLs of the same host.
- Under 50,000 URLs and 50 MB uncompressed per file; use a sitemap index beyond that.
- `lastmod` is accurate (W3C datetime), not the generation time.

## On-page
- Unique `<title>` per page, around 50-60 characters (under ~580 px).
- Unique meta description, around 120-155 characters (under ~920 px).
- One H1 that states the topic; logical H2-H6 outline.
- `<html lang>`, `<meta charset="utf-8">`, responsive `<meta name="viewport">`.
- Descriptive alt text on informative images; width/height set to avoid layout shift.
- Descriptive internal link anchors; no `javascript:` links.

## International
- hreflang sets are reciprocal, include a self-reference and an x-default, and use valid codes.

## Structured data
- JSON-LD parses, uses https://schema.org and matches the visible content.
- Required properties for the targeted rich result are present (check with the Rich Results Test).
- Organization/WebSite on the home page, BreadcrumbList on inner pages, Article/Product where relevant.

## Social
- Open Graph title, description, image (absolute URL, 1200x630), url and type; twitter:card.

## Performance
- Core Web Vitals at p75: LCP <= 2.5 s, INP <= 200 ms, CLS <= 0.1.
- Server response time well under 1 s; caching and compression enabled.

## Search Console
- Property verified, sitemap submitted and processed without errors.
- Google-selected canonical matches the declared canonical for key pages.
"""


def technical_seo_audit_prompt(domain: str, max_pages: int = 50) -> str:
    return f"""Run a technical SEO audit of {domain} with the Doruva SEO tools. Work step by step and keep \
notes of every finding with its evidence (URL, status, value).

1. check_redirects on https://{domain}/ - confirm http/https and www variants all end at one URL in a \
single hop. Use that final URL as the canonical origin for the next steps.
2. check_robots for the home page with user_agent "Googlebot" - note the matched rule, blocked paths and \
listed sitemaps.
3. check_sitemap on the origin - URL count, lastmod freshness, non-200, noindex, other-host and \
robots-blocked entries.
4. audit_page on the home page and on two or three representative templates (a category/listing page, an \
article or product page) found via the sitemap or the home page links.
5. crawl_site on the origin with max_pages={max_pages} - broken internal links, redirect chains, duplicate \
titles/descriptions, missing H1, noindex pages, canonical mismatches and orphan candidates.
6. validate_schema on the pages from step 4 - required/recommended properties for their rich-result types.
7. pagespeed on the home page (mobile) - performance score, Core Web Vitals field data and top opportunities.
8. If the gsc_* tools are configured: gsc_list_sites, then gsc_sitemaps, gsc_search_analytics for the last 28 \
days (dimensions ["page"] and ["query"]), and gsc_inspect_url for the most important page.

Finish with a prioritised report: Critical (blocks indexing or ranking), High, Medium, Low. For each item \
give the affected URLs, why it matters and the concrete fix. Mention that the tools analyse static HTML \
only (no JavaScript rendering) and that schema checks approximate Google's requirements."""


def schema_review_prompt(url: str) -> str:
    return f"""Review the structured data of {url}.

1. Call validate_schema with url="{url}".
2. For each JSON-LD block: report parse errors with line/column, the types found and every missing required \
or recommended property.
3. Call audit_page on the same URL and check that the structured data matches the visible content (title, \
H1, prices, dates, author).
4. Suggest the rich-result types the page could qualify for that are not yet marked up, and write corrected \
JSON-LD for the main entity (one block, @graph if several entities, https://schema.org context).
5. Remind the user to confirm the result with Google's Rich Results Test: give the rich_results_test_url \
from the tool output. Note that FAQ and HowTo rich results are restricted by Google."""


def page_review_prompt(url: str, keyword: str = "") -> str:
    focus = f" for the target keyword '{keyword}'" if keyword else ""
    return f"""Do an on-page SEO review of {url}{focus}.

1. Call audit_page with url="{url}".
2. Rewrite the title (under ~580 px) and meta description (under ~920 px){focus}; show the pixel width the \
tool reports for the current ones.
3. Review the heading outline and suggest a cleaner H1-H3 structure.
4. List image alt, internal linking, canonical and indexability problems with fixes.
5. Keep recommendations specific to this page; quote the current values you are replacing."""
