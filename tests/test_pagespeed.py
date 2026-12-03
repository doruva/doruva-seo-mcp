from __future__ import annotations

import httpx
import pytest

from doruva_seo_mcp import pagespeed

SAMPLE = {
    "id": "https://example.com/",
    "loadingExperience": {
        "overall_category": "AVERAGE",
        "metrics": {
            "LARGEST_CONTENTFUL_PAINT_MS": {"percentile": 2900, "category": "AVERAGE"},
            "INTERACTION_TO_NEXT_PAINT": {"percentile": 180, "category": "FAST"},
            "CUMULATIVE_LAYOUT_SHIFT_SCORE": {"percentile": 12, "category": "AVERAGE"},
        },
    },
    "lighthouseResult": {
        "lighthouseVersion": "12.0.0",
        "finalDisplayedUrl": "https://example.com/",
        "categories": {"performance": {"score": 0.72}, "seo": {"score": 0.92}},
        "audits": {
            "largest-contentful-paint": {"numericValue": 3100.5, "displayValue": "3.1 s", "score": 0.5},
            "render-blocking-resources": {"title": "Eliminate render-blocking resources", "score": 0.3,
                                          "details": {"type": "opportunity", "overallSavingsMs": 820}},
            "unused-javascript": {"title": "Reduce unused JavaScript", "score": 0.4,
                                  "details": {"type": "opportunity", "overallSavingsMs": 1200,
                                              "overallSavingsBytes": 150000}},
            "uses-text-compression": {"title": "Enable text compression", "score": 1,
                                      "details": {"type": "opportunity", "overallSavingsMs": 0}},
        },
    },
}


async def test_parse_success(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json=SAMPLE)

    monkeypatch.setenv("PAGESPEED_API_KEY", "abc123")
    res = await pagespeed.run("https://example.com/", "mobile", transport=httpx.MockTransport(handler))
    assert "key=abc123" in seen["url"] and "strategy=mobile" in seen["url"] and "category=PERFORMANCE" in seen["url"]
    assert res["performance_score"] == 72
    field = res["field_data"]["url"]["metrics"]
    assert field["LCP"]["p75"] == 2900 and field["CLS"]["p75"] == 0.12 and field["INP"]["category"] == "FAST"
    assert [o["id"] for o in res["opportunities"]] == ["unused-javascript", "render-blocking-resources"]
    assert res["lab_metrics"]["largest-contentful-paint"]["display"] == "3.1 s"
    assert res["field_data"]["origin"] is None


async def test_quota_error_is_graceful() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(429, json={"error": {
        "code": 429, "message": "Quota exceeded for quota metric 'Queries'"}}))
    res = await pagespeed.run("https://example.com/", transport=transport)
    assert res["error_type"] == "quota" and "PAGESPEED_API_KEY" in res["hint"]


async def test_key_is_not_leaked_in_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAGESPEED_API_KEY", "secret-key")
    transport = httpx.MockTransport(lambda r: httpx.Response(400, json={"error": {
        "message": "API key secret-key not valid"}}))
    res = await pagespeed.run("https://example.com/", transport=transport)
    assert "secret-key" not in res["error"]


async def test_input_validation() -> None:
    assert "error" in await pagespeed.run("ftp://example.com/")
    assert "strategy" in (await pagespeed.run("https://example.com/", strategy="tablet"))["error"]
