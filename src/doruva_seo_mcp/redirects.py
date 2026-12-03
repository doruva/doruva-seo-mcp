"""Redirect chain analysis and http/https + www consistency."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from .fetcher import FetchResult, fetch
from .netsafe import BlockedURLError, host_to_ip, make_client, validate_url


def _summarise(res: FetchResult) -> dict[str, Any]:
    return {
        "requested_url": res.requested_url,
        "final_url": res.final_url,
        "final_status": res.status,
        "hops": res.redirect_count,
        "chain": res.chain_dicts(),
        "loop": res.loop,
        "too_many_redirects": res.too_many_redirects,
        "error": res.error,
    }


def variants(url: str) -> list[str]:
    """http/https and www/non-www variants of the URL (same path and query)."""
    u = httpx.URL(url)
    host = u.host
    bare = host[4:] if host.startswith("www.") else host
    hosts = [host] if host_to_ip(host) is not None or host.count(".") == 0 else [bare, "www." + bare]
    out = []
    for scheme in ("https", "http"):
        for h in hosts:
            v = str(u.copy_with(scheme=scheme, host=h, port=None, fragment=None))
            if v not in out:
                out.append(v)
    return out


async def check(url: str, check_variants: bool = True, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    try:
        validate_url(url)
    except BlockedURLError as exc:
        return {"url": url, "error": str(exc)}
    own = client is None
    cli = client or make_client()
    try:
        # HEAD is unreliable on many servers; GET without reading the body.
        main = await fetch(url, client=cli, read_body=False)
        report = _summarise(main)
        findings: list[dict[str, str]] = []
        if main.loop:
            findings.append({"severity": "error", "message": "Redirect loop detected.",
                             "fix": "Fix the rewrite rules so the chain ends at a 200 page."})
        if main.too_many_redirects:
            findings.append({"severity": "error", "message": "More than 10 redirects.",
                             "fix": "Collapse the chain into a single 301 to the final URL."})
        if main.redirect_count > 1:
            findings.append({"severity": "warning", "message": f"Chain has {main.redirect_count} hops.",
                             "fix": "Redirect straight to the final URL (one hop)."})
        temp = [h for h in main.chain if h.status in (302, 303, 307)]
        if temp:
            findings.append({"severity": "notice", "message": f"{len(temp)} temporary redirect(s) (302/303/307).",
                             "fix": "Use 301 or 308 for permanent moves so signals consolidate."})
        if main.chain and any(h.url.startswith("https://") for h in main.chain[:-1]) \
                and main.final_url.startswith("http://"):
            findings.append({"severity": "error", "message": "The chain downgrades from https to http.",
                             "fix": "Final URLs should be https."})
        if main.status is not None and main.status >= 400:
            findings.append({"severity": "error", "message": f"Chain ends with status {main.status}.",
                             "fix": "Point the redirect at a live page."})

        if check_variants:
            urls = variants(main.final_url if main.status else url)
            results = await asyncio.gather(*(fetch(v, client=cli, read_body=False) for v in urls))
            rows = [{"variant": v, "final_url": r.final_url, "final_status": r.status, "hops": r.redirect_count,
                     "error": r.error} for v, r in zip(urls, results)]
            reachable = [r for r in rows if r["final_status"] and r["final_status"] < 400]
            finals = {r["final_url"] for r in reachable}
            report["variants"] = rows
            report["consistent"] = len(finals) <= 1
            if len(finals) > 1:
                findings.append({"severity": "warning",
                                 "message": "http/https and www/non-www variants end at different URLs: "
                                 + ", ".join(sorted(finals)),
                                 "fix": "301-redirect every variant to one canonical host and scheme."})
            multi = [r["variant"] for r in rows if r["hops"] > 1 and r["final_status"]]
            if multi:
                findings.append({"severity": "notice", "message": "Variants needing more than one hop: "
                                 + ", ".join(multi), "fix": "Redirect each variant straight to the final URL."})
            http_rows = [r for r in rows if r["variant"].startswith("http://") and r["final_status"]]
            if any(r["final_url"].startswith("http://") and r["final_status"] == 200 for r in http_rows):
                findings.append({"severity": "warning", "message": "The http:// version is served without "
                                 "redirecting to https.", "fix": "Redirect all http:// requests to https://."})
        report["findings"] = findings
        return report
    finally:
        if own:
            await cli.aclose()
