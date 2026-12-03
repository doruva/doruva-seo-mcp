"""Static HTML extraction. Page JavaScript is never executed."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urldefrag, urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser, LexborNode

_WS = re.compile(r"\s+")
_WORD = re.compile(r"[^\W_]+(?:['’\-][^\W_]+)*", re.UNICODE)
_STRIP_TAGS = ["script", "style", "noscript", "template", "svg", "iframe", "object"]


def clean(text: str | None) -> str:
    return _WS.sub(" ", text or "").strip()


def rel_tokens(node: LexborNode) -> set[str]:
    return {t for t in (node.attributes.get("rel") or "").lower().split() if t}


def normalise_url(href: str, base: str) -> str | None:
    """Absolute URL without fragment, or None for non-http(s) targets."""
    href = (href or "").strip()
    if not href:
        return None
    try:
        absolute = urldefrag(urljoin(base, href))[0]
        parts = urlsplit(absolute)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    netloc = parts.hostname.lower()
    default_port = {"http": 80, "https": 443}[parts.scheme]
    if parts.port and parts.port != default_port:
        netloc += f":{parts.port}"
    path = parts.path or "/"
    return f"{parts.scheme}://{netloc}{path}" + (f"?{parts.query}" if parts.query else "")


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def same_site(host_a: str, host_b: str) -> bool:
    """Hosts equal, ignoring a leading 'www.'."""
    strip = lambda h: h[4:] if h.startswith("www.") else h  # noqa: E731
    return strip(host_a) == strip(host_b)


@dataclass
class Link:
    url: str
    text: str
    rel: list[str]
    internal: bool

    @property
    def nofollow(self) -> bool:
        return bool({"nofollow", "ugc", "sponsored"} & set(self.rel))


@dataclass
class PageData:
    base_url: str
    title: str | None = None
    title_count: int = 0
    descriptions: list[str] = field(default_factory=list)
    meta_robots: list[str] = field(default_factory=list)
    bot_metas: dict[str, list[str]] = field(default_factory=dict)
    canonicals: list[dict[str, Any]] = field(default_factory=list)
    lang: str | None = None
    viewport: str | None = None
    charset: str | None = None
    meta_refresh: str | None = None
    hreflang: list[dict[str, str]] = field(default_factory=list)
    headings: list[dict[str, Any]] = field(default_factory=list)
    word_count: int = 0
    og: dict[str, str] = field(default_factory=dict)
    twitter: dict[str, str] = field(default_factory=dict)
    links: list[Link] = field(default_factory=list)
    js_links: int = 0
    empty_anchor_links: int = 0
    images_total: int = 0
    images_missing_alt: list[str] = field(default_factory=list)
    images_empty_alt: int = 0
    images_missing_dimensions: int = 0
    jsonld_blocks: list[str] = field(default_factory=list)
    microdata_items: int = 0
    rdfa_items: int = 0
    favicon: str | None = None
    amphtml: str | None = None


def _meta_content(node: LexborNode) -> str:
    return clean(node.attributes.get("content"))


def extract_jsonld(html: str) -> list[str]:
    tree = LexborHTMLParser(html)
    out = []
    for s in tree.css("script"):
        t = (s.attributes.get("type") or "").strip().lower().split(";")[0]
        if t == "application/ld+json":
            out.append(s.text(deep=True) or "")
    return out


def parse_page(html: str, url: str) -> PageData:
    tree = LexborHTMLParser(html)
    base = url
    base_node = tree.css_first("base[href]")
    if base_node is not None:
        base = urljoin(url, base_node.attributes.get("href") or "")
    page = PageData(base_url=base)
    page_host = host_of(url)

    html_node = tree.css_first("html")
    if html_node is not None:
        page.lang = clean(html_node.attributes.get("lang")) or None

    titles = tree.css("title")
    # SVG <title> elements are not document titles.
    titles = [t for t in titles if t.parent is None or t.parent.tag != "svg"]
    page.title_count = len(titles)
    if titles:
        page.title = clean(titles[0].text()) or None

    for m in tree.css("meta"):
        attrs = m.attributes
        name = (attrs.get("name") or "").strip().lower()
        prop = (attrs.get("property") or "").strip().lower()
        if attrs.get("charset") is not None:
            page.charset = (attrs.get("charset") or "").strip() or page.charset
        equiv = (attrs.get("http-equiv") or "").strip().lower()
        if equiv == "content-type" and "charset" in (attrs.get("content") or ""):
            page.charset = page.charset or _meta_content(m).split("charset=")[-1]
        if equiv == "refresh":
            page.meta_refresh = _meta_content(m)
        if name == "description":
            page.descriptions.append(_meta_content(m))
        elif name == "robots":
            page.meta_robots.append(_meta_content(m))
        elif name in ("googlebot", "googlebot-news", "bingbot"):
            page.bot_metas.setdefault(name, []).append(_meta_content(m))
        elif name == "viewport":
            page.viewport = _meta_content(m)
        key = prop if prop.startswith("og:") else name if name.startswith("og:") else ""
        if key and key not in page.og:
            page.og[key] = _meta_content(m)
        tkey = name if name.startswith("twitter:") else prop if prop.startswith("twitter:") else ""
        if tkey and tkey not in page.twitter:
            page.twitter[tkey] = _meta_content(m)

    for ln in tree.css("link[href]"):
        rels = rel_tokens(ln)
        href = (ln.attributes.get("href") or "").strip()
        in_head = ln.parent is not None and ln.parent.tag == "head"
        if "canonical" in rels:
            page.canonicals.append({"raw": href, "href": normalise_url(href, base), "in_head": in_head})
        if "alternate" in rels and ln.attributes.get("hreflang"):
            page.hreflang.append({"lang": clean(ln.attributes.get("hreflang")),
                                  "href": normalise_url(href, base) or href})
        if "amphtml" in rels:
            page.amphtml = normalise_url(href, base)
        if "icon" in rels and page.favicon is None:
            page.favicon = normalise_url(href, base)

    for h in tree.css("h1, h2, h3, h4, h5, h6"):
        page.headings.append({"level": int(h.tag[1]), "text": clean(h.text(separator=" "))[:200]})

    for a in tree.css("a"):
        href = a.attributes.get("href")
        if href is None:
            continue
        href = href.strip()
        if href.lower().startswith("javascript:"):
            page.js_links += 1
            continue
        target = normalise_url(href, base)
        if target is None:
            continue
        text = clean(a.text(separator=" "))
        if not text:
            alt_texts = [clean(i.attributes.get("alt")) for i in a.css("img")]
            text = next((t for t in alt_texts if t), "") or clean(a.attributes.get("aria-label")) or clean(
                a.attributes.get("title")
            )
            if not text:
                page.empty_anchor_links += 1
        page.links.append(Link(url=target, text=text[:120], rel=sorted(rel_tokens(a)),
                               internal=same_site(host_of(target), page_host)))

    for img in tree.css("img"):
        page.images_total += 1
        alt = img.attributes.get("alt")
        src = img.attributes.get("src") or img.attributes.get("data-src") or ""
        if "alt" not in img.attributes:
            page.images_missing_alt.append(normalise_url(src, base) or src[:200])
        elif not (alt or "").strip():
            page.images_empty_alt += 1
        if not (img.attributes.get("width") and img.attributes.get("height")):
            page.images_missing_dimensions += 1

    for s in tree.css("script"):
        t = (s.attributes.get("type") or "").strip().lower().split(";")[0]
        if t == "application/ld+json":
            page.jsonld_blocks.append(s.text(deep=True) or "")
    page.microdata_items = len([n for n in tree.css("[itemscope]") if n.attributes.get("itemtype")])
    page.rdfa_items = len(tree.css("[typeof]"))

    body = tree.body
    if body is not None:
        tree.strip_tags(_STRIP_TAGS)
        page.word_count = len(_WORD.findall(body.text(separator=" ") or ""))
    return page
