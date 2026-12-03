"""Google PageSpeed Insights API v5."""

from __future__ import annotations

import os
from typing import Any

import httpx

from . import config
from .netsafe import BlockedURLError, validate_url

API_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
FIELD_METRICS = {
    "LARGEST_CONTENTFUL_PAINT_MS": ("LCP", "ms"),
    "INTERACTION_TO_NEXT_PAINT": ("INP", "ms"),
    "CUMULATIVE_LAYOUT_SHIFT_SCORE": ("CLS", "score"),
    "FIRST_CONTENTFUL_PAINT_MS": ("FCP", "ms"),
    "EXPERIMENTAL_TIME_TO_FIRST_BYTE": ("TTFB", "ms"),
}
LAB_AUDITS = ["first-contentful-paint", "largest-contentful-paint", "total-blocking-time",
              "cumulative-layout-shift", "speed-index", "interactive"]
CATEGORIES = ("performance", "accessibility", "best-practices", "seo")


def _field(block: dict[str, Any] | None) -> dict[str, Any] | None:
    if not block or not block.get("metrics"):
        return None
    metrics = {}
    for key, (label, unit) in FIELD_METRICS.items():
        m = block["metrics"].get(key)
        if not m:
            continue
        value = m.get("percentile")
        if label == "CLS" and value is not None:
            value = round(value / 100, 3)  # the API reports CLS x 100
        metrics[label] = {"p75": value, "unit": unit, "category": m.get("category")}
    return {
        "overall_category": block.get("overall_category"),
        "metrics": metrics,
        "origin_fallback": bool(block.get("origin_fallback")),
    }


def _savings_ms(audit: dict[str, Any]) -> float:
    details = audit.get("details") or {}
    ms = details.get("overallSavingsMs")
    if ms is None:
        ms = (audit.get("metricSavings") or {}).get("LCP") or 0
    return float(ms or 0)


def parse_response(data: dict[str, Any], strategy: str) -> dict[str, Any]:
    lh = data.get("lighthouseResult") or {}
    cats = lh.get("categories") or {}
    audits = lh.get("audits") or {}
    scores = {k: (round(v["score"] * 100) if v.get("score") is not None else None) for k, v in cats.items()}
    lab = {}
    for key in LAB_AUDITS:
        a = audits.get(key)
        if a:
            lab[key] = {"value": a.get("numericValue"), "display": a.get("displayValue"), "score": a.get("score")}
    opportunities = []
    for key, a in audits.items():
        details = a.get("details") or {}
        if details.get("type") != "opportunity":
            continue
        if a.get("score") is not None and a["score"] >= 0.9:
            continue
        saving = _savings_ms(a)
        if saving <= 0 and not details.get("overallSavingsBytes"):
            continue
        opportunities.append({
            "id": key,
            "title": a.get("title"),
            "savings_ms": round(saving),
            "savings_bytes": details.get("overallSavingsBytes"),
            "display": a.get("displayValue"),
        })
    opportunities.sort(key=lambda o: (o["savings_ms"], o["savings_bytes"] or 0), reverse=True)
    diagnostics = []
    for key in ("dom-size", "bootup-time", "mainthread-work-breakdown", "third-party-summary",
                "largest-contentful-paint-element", "layout-shifts", "render-blocking-resources",
                "uses-long-cache-ttl", "font-display"):
        a = audits.get(key)
        if a and a.get("score") is not None and a["score"] < 0.9:
            diagnostics.append({"id": key, "title": a.get("title"), "display": a.get("displayValue")})
    return {
        "url": data.get("id") or lh.get("requestedUrl"),
        "final_url": lh.get("finalDisplayedUrl") or lh.get("finalUrl"),
        "strategy": strategy,
        "performance_score": scores.get("performance"),
        "category_scores": scores,
        "field_data": {
            "url": _field(data.get("loadingExperience")),
            "origin": _field(data.get("originLoadingExperience")),
            "note": "Field data is Chrome UX Report p75 over 28 days; null when Google has too little traffic data.",
        },
        "lab_metrics": lab,
        "opportunities": opportunities[:10],
        "diagnostics": diagnostics,
        "lighthouse_version": lh.get("lighthouseVersion"),
        "fetch_time": lh.get("fetchTime"),
        "run_warnings": lh.get("runWarnings") or [],
    }


async def run(url: str, strategy: str = "mobile", categories: list[str] | None = None,
              transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    try:
        validate_url(url)
    except BlockedURLError as exc:
        return {"url": url, "error": str(exc)}
    strategy = strategy.lower().strip()
    if strategy not in ("mobile", "desktop"):
        return {"url": url, "error": "strategy must be 'mobile' or 'desktop'"}
    cats = [c for c in (categories or ["performance", "seo"]) if c in CATEGORIES] or ["performance"]
    params: list[tuple[str, str]] = [("url", url), ("strategy", strategy)]
    params += [("category", c.upper().replace("-", "_")) for c in cats]
    key = os.environ.get("PAGESPEED_API_KEY", "").strip()
    if key:
        params.append(("key", key))
    async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(120.0, connect=15.0),
                                 headers={"User-Agent": config.USER_AGENT}, trust_env=True) as client:
        try:
            resp = await client.get(API_URL, params=params)
        except httpx.TimeoutException:
            return {"url": url, "error": "PageSpeed Insights timed out (it can take up to a minute). Try again."}
        except httpx.HTTPError as exc:
            return {"url": url, "error": f"PageSpeed Insights request failed: {exc}"}
    if resp.status_code != 200:
        try:
            err = resp.json().get("error", {})
            message = err.get("message") or resp.text[:300]
        except ValueError:
            message = resp.text[:300]
        out: dict[str, Any] = {"url": url, "error": f"PageSpeed Insights returned {resp.status_code}: {message}"}
        if resp.status_code == 429 or "quota" in message.lower():
            out["error_type"] = "quota"
            out["hint"] = ("The shared anonymous quota is exhausted. Create a free API key in Google Cloud "
                           "(enable the PageSpeed Insights API) and set PAGESPEED_API_KEY." if not key else
                           "Your API key's quota is exhausted; wait or raise the quota in Google Cloud.")
        elif resp.status_code in (400, 500):
            out["hint"] = "Lighthouse could not load the page. Check that it is public and responds quickly."
        if key:
            out["error"] = out["error"].replace(key, "***")
        return out
    try:
        data = resp.json()
    except ValueError:
        return {"url": url, "error": "PageSpeed Insights returned invalid JSON."}
    result = parse_response(data, strategy)
    result["api_key_used"] = bool(key)
    return result
