"""A small local website used by the integration tests."""

from __future__ import annotations

import contextlib
import gzip
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def page(title: str, body: str, *, head: str = "", desc: str | None = "A fixture page used by tests.") -> str:
    d = f'<meta name="description" content="{desc}">' if desc else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>{d}'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">{head}</head>'
            f"<body>{body}</body></html>")


LOREM = " ".join(["word"] * 260)

HOME_JSONLD = """{"@context": "https://schema.org", "@graph": [
  {"@type": "Organization", "name": "Fixture", "url": "{base}/", "logo": "{base}/logo.png"},
  {"@type": "Product", "name": "Widget", "offers": {"@type": "Offer", "priceCurrency": "EUR"}}
]}"""


def routes(base: str) -> dict[str, tuple[int, dict[str, str], bytes]]:
    html = {"Content-Type": "text/html; charset=utf-8"}

    def ok(text: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
        return 200, {**html, **(headers or {})}, text.encode("utf-8")

    def redirect(to: str, code: int = 301) -> tuple[int, dict[str, str], bytes]:
        return code, {"Location": to}, b""

    home_head = (f'<link rel="canonical" href="{base}/">'
                 f'<meta property="og:title" content="Home"><script type="application/ld+json">'
                 f'{HOME_JSONLD.replace("{base}", base)}</script>')
    home_body = (
        "<h1>Fixture home</h1><h3>Skipped level</h3>"
        '<a href="/about">About us</a> <a href="/blog/post-1">Post</a> <a href="/missing">Missing</a> '
        '<a href="/old">Old</a> <a href="/chain1">Chain</a> <a href="/noindex-page">Noindex</a> '
        '<a href="/dup-a">Dup A</a> <a href="/dup-b">Dup B</a> <a href="/canon-other">Canon</a> '
        '<a href="/blocked/secret">Secret</a> <a href="/xrobots">X</a> <a href="/no-h1">No H1</a> '
        '<a href="https://example.org/" rel="nofollow">External</a> <a href="javascript:void(0)">js</a>'
        '<img src="/a.png"><img src="/b.png" alt="">'
        f"<p>{LOREM}</p>"
    )
    sitemap_index = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"<sitemap><loc>{base}/sitemap-pages.xml.gz</loc><lastmod>2025-01-01</lastmod></sitemap>"
        f"<sitemap><loc>{base}/sitemap-posts.xml</loc></sitemap>"
        "</sitemapindex>"
    )
    pages_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"<url><loc>{base}/</loc><lastmod>2025-06-01</lastmod></url>"
        f"<url><loc>{base}/about</loc><lastmod>2025-06-02T10:00:00+00:00</lastmod></url>"
        f"<url><loc>{base}/orphan</loc><lastmod>not-a-date</lastmod></url>"
        f"<url><loc>{base}/missing</loc></url>"
        f"<url><loc>{base}/noindex-page</loc></url>"
        f"<url><loc>{base}/blocked/secret</loc></url>"
        "<url><loc>https://other-host.example/page</loc></url>"
        "</urlset>"
    )
    posts_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"<url><loc>{base}/blog/post-1</loc><lastmod>2025-05-05</lastmod></url>"
        "</urlset>"
    )
    return {
        "/": ok(page("Fixture home page for the Doruva SEO MCP tests", home_body, head=home_head)),
        "/about": ok(page("About the fixture site and its purpose", f"<h1>About</h1><p>{LOREM}</p>"
                          '<a href="/">Home</a>', head=f'<link rel="canonical" href="{base}/about">')),
        "/blog/post-1": ok(page("First post of the fixture blog section", f"<h1>Post</h1><p>{LOREM}</p>",
                                head=f'<link rel="canonical" href="{base}/blog/post-1">')),
        "/old": redirect("/about"),
        "/chain1": redirect("/chain2", 302),
        "/chain2": redirect("/about"),
        "/loop-a": redirect("/loop-b"),
        "/loop-b": redirect("/loop-a"),
        "/noindex-page": ok(page("A page that should not be indexed", "<h1>Hidden</h1>",
                                 head='<meta name="robots" content="noindex, follow">')),
        "/xrobots": ok(page("Header noindex page for the fixture site", "<h1>X</h1>"),
                       {"X-Robots-Tag": "googlebot: noindex"}),
        "/dup-a": ok(page("Duplicate title", "<h1>A</h1>", desc="Same description")),
        "/dup-b": ok(page("Duplicate title", "<h1>B</h1>", desc="Same description")),
        "/canon-other": ok(page("Canonicalised page in the fixture", "<h1>C</h1>",
                                head=f'<link rel="canonical" href="{base}/about">')),
        "/no-h1": ok(page("Page without a main heading element", "<h2>Only h2</h2>")),
        "/orphan": ok(page("Orphan page only listed in the sitemap", "<h1>Orphan</h1>")),
        "/blocked/secret": ok(page("Secret", "<h1>Secret</h1>")),
        "/robots.txt": (200, {"Content-Type": "text/plain"},
                        f"User-agent: *\nDisallow: /blocked/\n\nSitemap: {base}/sitemap.xml\n".encode()),
        "/sitemap.xml": (200, {"Content-Type": "application/xml"}, sitemap_index.encode()),
        "/sitemap-pages.xml.gz": (200, {"Content-Type": "application/x-gzip"}, gzip.compress(pages_xml.encode())),
        "/sitemap-posts.xml": (200, {"Content-Type": "application/xml"}, posts_xml.encode()),
        "/bomb.xml.gz": (200, {"Content-Type": "application/x-gzip"},
                         gzip.compress(b"<urlset>" + b" " * (60 * 1024 * 1024), compresslevel=9)),
        "/big": ok("<html><head><title>Big</title></head><body>" + "x" * (6 * 1024 * 1024) + "</body></html>"),
        "/to-metadata": redirect("http://169.254.169.254/latest/meta-data/"),
        "/error": (500, html, b"<h1>error</h1>"),
    }


class FixtureServer:
    def __init__(self) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.table = routes(self.base)
        self.hits: list[tuple[str, str]] = []
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:  # keep test output quiet
                pass

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                server.hits.append((path, self.headers.get("User-Agent", "")))
                status, headers, body = server.table.get(
                    path, (404, {"Content-Type": "text/html"}, b"<h1>Not found</h1>"))
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                with contextlib.suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    self.wfile.write(body)

            do_HEAD = do_GET

        return Handler

    def start(self) -> FixtureServer:
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
