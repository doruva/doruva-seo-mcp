# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-03

First public release.

### Added

- `audit_page`: on-page SEO report with status, redirect chain, response time, title and meta description
  pixel widths, canonical, meta robots / X-Robots-Tag, robots.txt verdict, lang, hreflang, viewport, heading
  outline, word count, Open Graph / Twitter tags, link and image checks, JSON-LD summary, indexability verdict
  and a prioritised issue list with fix hints.
- `crawl_site`: polite crawler (robots.txt incl. Crawl-delay, 4 parallel requests, delay, time budget, hard
  cap of 500 pages) with broken links, redirect chains, duplicates, missing H1, noindex, canonical mismatches,
  orphan candidates and sitemap coverage.
- `validate_schema`: JSON-LD extraction (incl. `@graph`) and property checks for common rich-result types.
- `check_robots`: RFC 9309 / Google robots.txt matching, ported from the Doruva SEO Inspector extension.
- `check_sitemap`: sitemap discovery, index/urlset/gzip/text parsing, lastmod statistics and URL sampling.
- `check_redirects`: redirect chains, loop detection, http/https and www consistency.
- `pagespeed`: PageSpeed Insights v5 with Core Web Vitals field data and top opportunities.
- Google Search Console tools: `gsc_list_sites`, `gsc_search_analytics`, `gsc_inspect_url`, `gsc_sitemaps`
  (service account or OAuth refresh token).
- Prompts `technical_seo_audit`, `schema_review`, `page_review` and the `doruva://seo-checklist` resource.
- SSRF protection with address pinning, response size limits, gzip bomb protection and redirect limits.

[1.0.0]: https://github.com/doruva/doruva-seo-mcp/releases/tag/v1.0.0
