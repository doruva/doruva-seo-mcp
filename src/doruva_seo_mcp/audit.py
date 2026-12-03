"""Single-page on-page SEO audit."""

from __future__ import annotations

import re
from typing import Any

import httpx

from . import config, pixels, robots, schema
from .fetcher import FetchResult, fetch
from .htmlparse import PageData, host_of, normalise_url, parse_page
from .netsafe import BlockedURLError, make_client, validate_url

LIMITATION = "Static HTML analysis only: page JavaScript is not executed, so content injected client-side is not seen."

_VALUE_DIRECTIVES = {"max-snippet", "max-image-preview", "max-video-preview", "unavailable_after"}
_HREFLANG = re.compile(r"^(x-default|[a-z]{2,3}(-[a-z]{4})?(-([a-z]{2}|\d{3}))?)$", re.I)
SEVERITY_ORDER = {"error": 0, "warning": 1, "notice": 2}


def parse_directives(value: str | None) -> dict[str, Any]:
    """Parse 'noindex, nofollow' or an X-Robots-Tag value with optional 'agent:' prefixes."""
    out: dict[str, Any] = {"all": [], "by_agent": {}}
    if not value:
        return out
    agent: str | None = None
    for raw in value.split(","):
        part = raw.strip().lower()
        if not part:
            continue
        colon = part.find(":")
        if colon > 0:
            head = part[:colon].strip()
            if head not in _VALUE_DIRECTIVES:
                agent = head
                part = part[colon + 1 :].strip()
                if not part:
                    continue
        target = out["by_agent"].setdefault(agent, []) if agent else out["all"]
        target.append(re.sub(r"\s+", "", part))
    return out


def _noindex(items: list[str]) -> bool:
    return any(d in ("noindex", "none") for d in items)


def _nofollow(items: list[str]) -> bool:
    return any(d in ("nofollow", "none") for d in items)


class Issues:
    def __init__(self) -> None:
        self.items: list[dict[str, str]] = []

    def add(self, severity: str, code: str, message: str, fix: str) -> None:
        self.items.append({"severity": severity, "code": code, "message": message, "fix": fix})

    def sorted(self) -> list[dict[str, str]]:
        return sorted(self.items, key=lambda i: SEVERITY_ORDER.get(i["severity"], 9))

    def summary(self) -> dict[str, int]:
        out = {"errors": 0, "warnings": 0, "notices": 0}
        for i in self.items:
            out[i["severity"] + "s"] += 1
        return out


def _robots_info(page: PageData | None, res: FetchResult) -> dict[str, Any]:
    meta = parse_directives(",".join(page.meta_robots) if page else "")
    gbot = parse_directives(",".join(page.bot_metas.get("googlebot", [])) if page else "")
    header_values = res.headers.get_list("x-robots-tag") if res.headers else []
    header = parse_directives(",".join(header_values))
    header_google = header["all"] + header["by_agent"].get("googlebot", [])
    effective = sorted(set(meta["all"] + gbot["all"] + header_google))
    return {
        "meta_robots": meta["all"],
        "meta_googlebot": gbot["all"],
        "x_robots_tag": ", ".join(header_values) or None,
        "x_robots_tag_parsed": header,
        "effective_for_googlebot": effective,
        "noindex_meta": _noindex(meta["all"]),
        "noindex_googlebot_meta": _noindex(gbot["all"]),
        "noindex_header": _noindex(header_google),
        "nofollow": _nofollow(effective),
    }


def _outline(page: PageData) -> tuple[list[dict[str, Any]], dict[str, int], int, int]:
    counts = {f"h{i}": 0 for i in range(1, 7)}
    prev = 0
    skips = empty = 0
    outline = []
    for h in page.headings:
        lvl = h["level"]
        counts[f"h{lvl}"] += 1
        skip = lvl > prev + 1 if prev else lvl > 1
        if skip:
            skips += 1
        if not h["text"]:
            empty += 1
        outline.append({"level": lvl, "text": h["text"], "skipped_level": skip})
        prev = lvl
    return outline[:150], counts, skips, empty


def build_report(res: FetchResult, robots_result: dict[str, Any] | None) -> dict[str, Any]:
    """Turn a fetch result (and robots.txt decision) into the audit report."""
    issues = Issues()
    final_url = res.final_url
    report: dict[str, Any] = {
        "url": res.requested_url,
        "final_url": final_url,
        "status": res.status,
        "content_type": res.content_type or None,
        "response_time_ms": res.chain[-1].elapsed_ms if res.chain else None,
        "total_time_ms": res.elapsed_ms,
        "redirect_chain": res.chain_dicts(),
        "redirect_count": res.redirect_count,
        "body_bytes": len(res.body),
        "body_truncated": res.truncated,
        "limitations": LIMITATION,
    }
    if res.error:
        report["fetch_error"] = res.error
        issues.add("error", "fetch_failed", f"Could not fetch the page: {res.error}",
                   "Check that the URL is reachable from the public internet.")

    status = res.status
    if status is not None and not 200 <= status < 300:
        issues.add("error", "http_status", f"Final response status is {status}.",
                   "Indexable pages must return 200. Fix the URL or link to the correct one.")
    if res.redirect_count:
        sev = "warning" if res.redirect_count > 1 else "notice"
        issues.add(sev, "redirects", f"The URL redirects {res.redirect_count} time(s) before the final response.",
                   "Link directly to the final URL and keep redirect chains to a single hop.")
    if report["response_time_ms"] and report["response_time_ms"] > 1500:
        issues.add("warning", "slow_response", f"The server took {report['response_time_ms']} ms to respond.",
                   "Investigate server response time (caching, hosting, database). Use the pagespeed tool.")
    if res.truncated:
        issues.add("notice", "body_truncated", f"HTML larger than {config.MAX_HTML_BYTES // 1048576} MB; "
                   "only the first part was analysed.", "Very large HTML hurts crawl efficiency; trim inline data.")
    if final_url.startswith("http://"):
        issues.add("warning", "no_https", "The final URL uses plain HTTP.", "Serve the site over HTTPS and "
                   "redirect HTTP to HTTPS with a 301.")

    page: PageData | None = None
    if res.body and res.is_html:
        page = parse_page(res.text(), final_url)
    elif res.ok and not res.is_html:
        issues.add("notice", "not_html", f"Content type is '{res.content_type}', so on-page checks were skipped.",
                   "Audit an HTML page, or use check_robots / check_redirects for this resource.")

    robots_info = _robots_info(page, res)
    report["robots_directives"] = robots_info

    canonical: dict[str, Any] = {"status": "missing", "href": None, "all": []}
    if page is not None:
        _page_checks(page, final_url, report, issues, canonical)
    report["canonical"] = canonical

    if robots_result is not None:
        report["robots_txt"] = {
            k: robots_result.get(k)
            for k in ("robots_url", "robots_status", "state", "allowed", "matched_group", "matched_rule",
                      "explanation")
        }

    # Indexability verdict (for Googlebot).
    reasons: list[str] = []
    notes: list[str] = []
    if res.error and status is None:
        reasons.append("The page could not be fetched.")
    if status is not None and not 200 <= status < 300:
        reasons.append(f"HTTP status {status}.")
    if robots_info["noindex_meta"]:
        reasons.append("meta robots contains noindex.")
    if robots_info["noindex_googlebot_meta"]:
        reasons.append("meta googlebot contains noindex.")
    if robots_info["noindex_header"]:
        reasons.append(f"X-Robots-Tag header contains noindex ({robots_info['x_robots_tag']}).")
    if robots_result is not None and not robots_result.get("allowed", True):
        rule = robots_result.get("matched_rule") or {}
        reasons.append(f"robots.txt blocks Googlebot ({rule.get('path') or robots_result.get('state')}).")
    if canonical["status"] == "other":
        reasons.append(f"Canonical points to another URL: {canonical['href']}.")
    if canonical["status"] == "multiple":
        notes.append("Several conflicting canonicals; Google may ignore all of them.")
    if res.redirect_count:
        notes.append(f"Requested URL redirects to {final_url}; the verdict applies to the final URL.")
    if robots_info["nofollow"]:
        notes.append("Page-level nofollow: links on this page are not followed.")
    if page is not None and page.meta_refresh:
        notes.append(f"meta refresh present: {page.meta_refresh}")
    report["indexability"] = {"indexable": not reasons, "reasons": reasons, "notes": notes}
    for r in reasons:
        if r.startswith("HTTP status") or r.startswith("The page could not"):
            continue  # already reported
        issues.add("error", "not_indexable", f"Not indexable: {r}",
                   "Remove the blocking directive if the page should appear in search results.")

    report["issues"] = issues.sorted()
    report["summary"] = issues.summary()
    return report


def _page_checks(page: PageData, final_url: str, report: dict[str, Any], issues: Issues,
                 canonical: dict[str, Any]) -> None:
    # Title
    t = page.title
    title_px = pixels.title_width(t)
    report["title"] = {"text": t, "length": len(t or ""), "pixel_width": title_px, "max_pixel_width":
                       pixels.TITLE_MAX_PX, "count": page.title_count}
    if not t:
        issues.add("error", "title_missing", "The page has no <title>.",
                   "Add a unique, descriptive title of roughly 50-60 characters.")
    else:
        if title_px > pixels.TITLE_MAX_PX:
            issues.add("warning", "title_too_long", f"Title is about {title_px}px wide (limit ~{pixels.TITLE_MAX_PX}px)"
                       " and will likely be truncated.", "Shorten the title and put the key phrase first.")
        elif len(t) < 30:
            issues.add("notice", "title_short", f"Title is only {len(t)} characters.",
                       "Use the space to describe the page and include the main keyword.")
        if page.title_count > 1:
            issues.add("warning", "title_multiple", f"{page.title_count} <title> elements found.",
                       "Keep a single <title> in <head>.")

    # Description
    d = page.descriptions[0] if page.descriptions else None
    desc_px = pixels.description_width(d)
    report["meta_description"] = {"text": d, "length": len(d or ""), "pixel_width": desc_px,
                                  "max_pixel_width": pixels.DESC_MAX_PX, "count": len(page.descriptions)}
    if not d:
        issues.add("warning", "description_missing", "No meta description.",
                   "Write a 120-155 character summary that invites the click.")
    else:
        if desc_px > pixels.DESC_MAX_PX:
            issues.add("notice", "description_too_long", f"Description is about {desc_px}px wide "
                       f"(limit ~{pixels.DESC_MAX_PX}px) and may be truncated.", "Trim it to around 150 characters.")
        elif len(d) < 70:
            issues.add("notice", "description_short", f"Description is only {len(d)} characters.",
                       "Expand it to summarise the page in 120-155 characters.")
        if len(page.descriptions) > 1:
            issues.add("warning", "description_multiple", f"{len(page.descriptions)} meta descriptions found.",
                       "Keep one meta description.")

    # Canonical
    cans = page.canonicals
    canonical["all"] = cans
    page_norm = normalise_url(final_url, final_url)
    if cans:
        first = cans[0]
        canonical["href"] = first["href"]
        distinct = {c["href"] for c in cans}
        if len(distinct) > 1:
            canonical["status"] = "multiple"
            issues.add("error", "canonical_multiple", f"{len(cans)} canonical tags with different targets.",
                       "Output exactly one canonical link.")
        elif not first["href"]:
            canonical["status"] = "invalid"
            issues.add("error", "canonical_invalid", f"Canonical href '{first['raw']}' is not a valid URL.",
                       "Use an absolute https:// URL.")
        elif first["href"] == page_norm:
            canonical["status"] = "self"
        else:
            canonical["status"] = "other"
            issues.add("warning", "canonical_other", f"Canonical points to a different URL: {first['href']}.",
                       "If this page should rank on its own, make the canonical self-referencing.")
        if first["raw"] and not re.match(r"^https?://", first["raw"], re.I):
            issues.add("notice", "canonical_relative", "Canonical uses a relative URL.", "Use an absolute URL.")
        if any(not c["in_head"] for c in cans):
            issues.add("warning", "canonical_in_body", "A canonical link sits outside <head> (Google ignores it).",
                       "Move it into <head>; invalid elements before it can push it into <body>.")
        if first["href"] and host_of(first["href"]) != host_of(final_url):
            issues.add("notice", "canonical_cross_domain", "Canonical points to another host.",
                       "Fine for syndicated content; otherwise make it self-referencing.")
        if first["href"] and first["href"].startswith("http://") and final_url.startswith("https://"):
            issues.add("warning", "canonical_http", "Canonical uses http:// on an https page.",
                       "Point the canonical at the https URL.")
    else:
        issues.add("warning", "canonical_missing", "No canonical link.",
                   "Add <link rel=\"canonical\" href=\"...\"> pointing to the preferred URL.")

    # Basics
    report["lang"] = page.lang
    report["viewport"] = page.viewport
    report["charset"] = page.charset
    if not page.lang:
        issues.add("warning", "lang_missing", "<html> has no lang attribute.", "Add lang=\"xx\" to the <html> element.")
    if not page.viewport:
        issues.add("warning", "viewport_missing", "No meta viewport (page is not mobile friendly).",
                   "Add <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">.")
    elif "device-width" not in page.viewport.replace(" ", "").lower():
        issues.add("warning", "viewport_fixed", "meta viewport does not use width=device-width.",
                   "Use width=device-width for responsive layout.")
    if not page.charset and "charset" not in (report.get("content_type") or ""):
        issues.add("notice", "charset_missing", "No charset declared in the HTML.", "Add <meta charset=\"utf-8\">.")
    if page.meta_refresh:
        issues.add("warning", "meta_refresh", f"meta refresh found ({page.meta_refresh}).",
                   "Use a server-side 301 redirect instead of meta refresh.")

    # hreflang
    hl = page.hreflang
    report["hreflang"] = hl[:100]
    if hl:
        bad = [h["lang"] for h in hl if not _HREFLANG.match(h["lang"])]
        if bad:
            issues.add("warning", "hreflang_invalid", f"Invalid hreflang codes: {', '.join(bad[:5])}.",
                       "Use ISO 639-1 language codes with optional ISO 3166-1 region, e.g. en-GB.")
        if not any(h["lang"].lower() == "x-default" for h in hl):
            issues.add("notice", "hreflang_no_x_default", "hreflang set has no x-default.",
                       "Add an x-default alternate for users whose language is not listed.")
        if not any(h["href"] == page_norm for h in hl):
            issues.add("warning", "hreflang_no_self", "hreflang set does not include this page.",
                       "Each page must list itself among its alternates.")
        seen: dict[str, int] = {}
        for h in hl:
            seen[h["lang"].lower()] = seen.get(h["lang"].lower(), 0) + 1
        dups = [k for k, v in seen.items() if v > 1]
        if dups:
            issues.add("warning", "hreflang_duplicate", f"Duplicate hreflang codes: {', '.join(dups)}.",
                       "Each language/region code should appear once.")

    # Headings
    outline, counts, skips, empty = _outline(page)
    report["headings"] = {"counts": counts, "outline": outline, "skipped_levels": skips, "empty": empty}
    if counts["h1"] == 0:
        issues.add("error", "h1_missing", "No <h1> on the page.", "Add one H1 that states the page topic.")
    elif counts["h1"] > 1:
        issues.add("warning", "h1_multiple", f"{counts['h1']} H1 headings.",
                   "Prefer a single H1; use H2-H6 for sections.")
    if skips:
        issues.add("notice", "heading_skips", f"Heading levels are skipped {skips} time(s).",
                   "Keep a logical outline (H2 under H1, H3 under H2...).")
    if empty:
        issues.add("warning", "heading_empty", f"{empty} empty heading(s).", "Remove or fill empty headings.")

    # Content
    report["word_count"] = page.word_count
    if page.word_count < 200:
        issues.add("warning", "thin_content", f"Only {page.word_count} words of visible text in the HTML.",
                   "Add substantial, useful content (or check whether content is rendered by JavaScript).")

    # Social
    report["open_graph"] = page.og
    report["twitter"] = page.twitter
    missing_og = [k for k in ("og:title", "og:description", "og:image", "og:url", "og:type") if not page.og.get(k)]
    if missing_og:
        issues.add("notice", "og_missing", f"Missing Open Graph tags: {', '.join(missing_og)}.",
                   "Add Open Graph tags so shares show a proper preview.")
    if not page.twitter.get("twitter:card"):
        issues.add("notice", "twitter_card_missing", "No twitter:card tag.",
                   "Add <meta name=\"twitter:card\" content=\"summary_large_image\">.")
    og_img = page.og.get("og:image")
    if og_img and not re.match(r"^https?://", og_img, re.I):
        issues.add("warning", "og_image_relative", "og:image is not an absolute URL.", "Use an absolute https URL.")

    # Links
    internal = [lk for lk in page.links if lk.internal]
    external = [lk for lk in page.links if not lk.internal]
    nofollow = [lk for lk in page.links if lk.nofollow]
    report["links"] = {
        "total": len(page.links),
        "internal": len(internal),
        "external": len(external),
        "nofollow": len(nofollow),
        "unique_internal": len({lk.url for lk in internal}),
        "unique_external": len({lk.url for lk in external}),
        "empty_anchor_text": page.empty_anchor_links,
        "javascript_links": page.js_links,
        "external_sample": sorted({lk.url for lk in external})[:20],
    }
    if not internal:
        issues.add("warning", "no_internal_links", "No internal links found in the HTML.",
                   "Link to related pages; links injected by JavaScript are not seen here.")
    if page.empty_anchor_links:
        issues.add("notice", "empty_anchors", f"{page.empty_anchor_links} link(s) without anchor text.",
                   "Give links descriptive text, or alt text on linked images.")
    if page.js_links:
        issues.add("notice", "javascript_links", f"{page.js_links} javascript: link(s).",
                   "Use real hrefs so crawlers can follow them.")

    # Images
    report["images"] = {
        "total": page.images_total,
        "missing_alt": len(page.images_missing_alt),
        "missing_alt_sample": page.images_missing_alt[:20],
        "empty_alt": page.images_empty_alt,
        "missing_dimensions": page.images_missing_dimensions,
    }
    if page.images_missing_alt:
        issues.add("warning", "img_alt_missing", f"{len(page.images_missing_alt)} image(s) without an alt attribute.",
                   "Add descriptive alt text (alt=\"\" for purely decorative images).")
    if page.images_missing_dimensions:
        issues.add("notice", "img_dimensions", f"{page.images_missing_dimensions} image(s) without width/height.",
                   "Set width and height to avoid layout shift (CLS).")

    # Structured data
    sd = schema.analyze_blocks(page.jsonld_blocks)
    parse_errors = sum(1 for b in sd["blocks"] if b["parse_error"])
    report["structured_data"] = {
        "json_ld_blocks": sd["block_count"],
        "json_ld_types": sd["types_found"],
        "parse_errors": parse_errors,
        "property_errors": sd["errors"] - parse_errors,
        "warnings": sd["warnings"],
        "microdata_items": page.microdata_items,
        "rdfa_items": page.rdfa_items,
    }
    if parse_errors:
        issues.add("error", "schema_parse_error", f"{parse_errors} JSON-LD block(s) do not parse.",
                   "Fix the JSON syntax; run validate_schema for line and column.")
    if sd["errors"] - parse_errors > 0:
        issues.add("warning", "schema_required_missing",
                   f"Structured data is missing {sd['errors'] - parse_errors} required propert(ies).",
                   "Run validate_schema for details, then confirm in the Rich Results Test.")
    if not sd["block_count"] and not page.microdata_items and not page.rdfa_items:
        issues.add("notice", "schema_none", "No structured data found.",
                   "Add JSON-LD (Organization, BreadcrumbList, Article/Product...) where it fits.")


async def audit(url: str, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    try:
        validate_url(url)
    except BlockedURLError as exc:
        return {"url": url, "error": str(exc)}
    own = client is None
    cli = client or make_client()
    try:
        res = await fetch(url, client=cli, max_bytes=config.MAX_HTML_BYTES,
                          read_body=lambda r: "html" in r.headers.get("content-type", "html").lower()
                          or not r.headers.get("content-type"))
        robots_result = None
        if res.chain:
            try:
                robots_result = await robots.check(res.final_url, "Googlebot", client=cli)
            except Exception as exc:  # robots.txt problems should not sink the audit
                robots_result = {"state": "error", "allowed": True, "explanation": str(exc)}
        if res.error_type == "blocked":
            return {"url": url, "error": res.error, "redirect_chain": res.chain_dicts()}
        return build_report(res, robots_result)
    finally:
        if own:
            await cli.aclose()
