"""Shared constants and environment settings."""

from __future__ import annotations

import os

from . import __version__

PROJECT_URL = "https://github.com/doruva/doruva-seo-mcp"
USER_AGENT = f"DoruvaSEO-MCP/{__version__} (+{PROJECT_URL})"
# Product token used when matching robots.txt groups for our own crawler.
ROBOTS_TOKEN = "doruvaseo-mcp"

# Size limits (bytes).
MAX_HTML_BYTES = 5 * 1024 * 1024
MAX_ROBOTS_BYTES = 512 * 1024  # Google reads the first 500 KiB.
MAX_SITEMAP_BYTES = 50 * 1024 * 1024  # uncompressed, as in the sitemap protocol
MAX_SITEMAP_COMPRESSED_BYTES = 20 * 1024 * 1024
MAX_JSON_BYTES = 10 * 1024 * 1024

# Network limits.
MAX_REDIRECTS = 10
CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 20.0
TOTAL_TIMEOUT = 30.0
FETCH_DEADLINE = 60.0  # whole exchange including redirects and body

# Crawl limits. Parameters are clamped to these values.
CRAWL_HARD_MAX_PAGES = 500
CRAWL_HARD_MAX_DEPTH = 10
CRAWL_CONCURRENCY = 4
CRAWL_DELAY_SECONDS = 1.0
CRAWL_MAX_CRAWL_DELAY = 5.0
CRAWL_DEFAULT_BUDGET_SECONDS = 50
CRAWL_HARD_BUDGET_SECONDS = 300

# Sitemap limits.
SITEMAP_MAX_CHILD_SITEMAPS = 50
SITEMAP_MAX_URLS = 200_000
SITEMAP_MAX_SAMPLE = 100
SITEMAP_TRAVERSAL_SECONDS = 30
SITEMAP_SAMPLE_DELAY = 0.25


# Appended to "blocked address" errors; hosted mode clears it.
PRIVATE_HINT = " (set DORUVA_SEO_ALLOW_PRIVATE=1 for local sites)"


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def allow_private() -> bool:
    """Opt-in for auditing local development sites (DORUVA_SEO_ALLOW_PRIVATE=1)."""
    return env_flag("DORUVA_SEO_ALLOW_PRIVATE")
