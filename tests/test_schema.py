from __future__ import annotations

import json
from typing import Any

from doruva_seo_mcp.schema import analyze_blocks, check_node, rich_results_test_url, schema_nodes, validate


def props(node: dict[str, Any], severity: str = "error") -> set[str]:
    return {i["property"] for i in check_node(node)["issues"] if i["severity"] == severity}


def test_parse_error_location() -> None:
    res = analyze_blocks(['{"@context": "https://schema.org",\n "@type": "Thing",\n "name": }'])
    err = res["blocks"][0]["parse_error"]
    assert err["line"] == 3
    assert res["errors"] == 1


def test_graph_is_expanded() -> None:
    data = {"@context": "https://schema.org", "@graph": [{"@type": "WebSite", "name": "x"},
                                                        {"@type": "BreadcrumbList", "itemListElement": []}]}
    nodes = schema_nodes(data)
    assert [n["@type"] for n in nodes] == ["WebSite", "BreadcrumbList"]
    res = analyze_blocks([json.dumps(data)])
    assert res["types_found"] == {"WebSite": 1, "BreadcrumbList": 1}
    assert res["errors"] == 1


def test_webpage_main_entity_is_checked() -> None:
    data = {"@context": "https://schema.org", "@type": "WebPage", "mainEntity": {"@type": "Product"}}
    res = analyze_blocks([json.dumps(data)])
    assert "Product" in res["types_found"]
    assert res["errors"] >= 2


def test_article_recommendations_only() -> None:
    issues = check_node({"@type": "BlogPosting"})["issues"]
    assert all(i["severity"] != "error" for i in issues)
    assert {"headline", "image", "datePublished", "author"} <= props({"@type": "BlogPosting"}, "warning")
    assert "datePublished" in props({"@type": "NewsArticle", "headline": "h", "datePublished": "05/01/2024"},
                                    "warning")


def test_product_offer_rules() -> None:
    assert "offers or review or aggregateRating" in props({"@type": "Product", "name": "x"})
    p = props({"@type": "Product", "name": "x", "offers": {"@type": "Offer", "priceCurrency": "EUR"}})
    assert "offers.price" in p
    ok = {"@type": "Product", "name": "x", "image": "i", "description": "d", "brand": "b", "sku": "1",
          "offers": {"@type": "Offer", "price": "9.99", "priceCurrency": "EUR", "availability": "InStock"}}
    assert check_node(ok)["rich_result_ready"] is True
    rating = props({"@type": "Product", "name": "x", "aggregateRating": {"ratingValue": 4}})
    assert "aggregateRating.ratingCount or reviewCount" in rating
    agg = props({"@type": "Product", "name": "x", "offers": {"@type": "AggregateOffer", "lowPrice": 1}})
    assert "offers.priceCurrency" in agg


def test_offer_with_price_specification() -> None:
    node = {"@type": "Product", "name": "x", "offers": {"@type": "Offer", "priceSpecification": {
        "@type": "UnitPriceSpecification", "price": 5, "priceCurrency": "USD"}}}
    assert not props(node)


def test_local_business_and_organization() -> None:
    assert {"name", "address"} <= props({"@type": "Restaurant"})
    assert "servesCuisine" in props({"@type": "Restaurant", "name": "r", "address": "a"}, "warning")
    org = check_node({"@type": "Organization", "name": "x"})
    assert org["checked_as"] == ["Organization"]
    lb = check_node({"@type": ["LocalBusiness", "Organization"], "name": "x", "address": "y"})
    assert lb["checked_as"] == ["LocalBusiness"]


def test_breadcrumbs() -> None:
    node = {"@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Home"},
        {"@type": "ListItem", "name": "Last"}]}
    p = props(node)
    assert "itemListElement[0].item" in p
    assert "itemListElement[1].position" in p
    assert "itemListElement[1].item" not in p


def test_faq_howto_notices() -> None:
    faq = check_node({"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": "q",
                                                          "acceptedAnswer": {"@type": "Answer"}}]})
    sev = {(i["severity"], i["property"]) for i in faq["issues"]}
    assert ("error", "mainEntity[0].acceptedAnswer.text") in sev
    assert any(s == "notice" for s, _ in sev)
    howto = check_node({"@type": "HowTo", "name": "n", "step": [{"@type": "HowToStep"}], "totalTime": "1 hour"})
    p = {i["property"] for i in howto["issues"]}
    assert "step[0].text" in p and "totalTime" in p


def test_event_recipe_video_job_software() -> None:
    assert {"name", "startDate", "location"} <= props({"@type": "MusicEvent"})
    assert "location.url" in props({"@type": "Event", "name": "e", "startDate": "2025-01-01",
                                    "location": {"@type": "VirtualLocation"}})
    assert {"name", "image"} <= props({"@type": "Recipe"})
    assert {"name", "thumbnailUrl", "uploadDate"} <= props({"@type": "VideoObject"})
    job = props({"@type": "JobPosting", "title": "t", "description": "d", "datePosted": "2025-01-01",
                 "hiringOrganization": {"@type": "Organization", "name": "o"}, "jobLocationType": "TELECOMMUTE"})
    assert job == {"applicantLocationRequirements"}
    assert "jobLocation" in props({"@type": "JobPosting"})
    sw = props({"@type": "MobileApplication", "name": "app"})
    assert {"offers.price", "aggregateRating or review"} <= sw


def test_context_warning_and_wrappers() -> None:
    res = analyze_blocks(['<!-- {"@type": "Thing", "name": "x"} -->'])
    assert res["blocks"][0]["parse_error"] is None
    assert any(i["property"] == "@context" for i in res["blocks"][0]["issues"])
    assert analyze_blocks([""])["blocks"][0]["parse_error"]["message"] == "empty JSON-LD block"


def test_validate_from_html_snippet() -> None:
    html = ('<script type="application/ld+json">{"@context":"https://schema.org","@type":"Organization",'
            '"name":"D","url":"https://d.example","logo":"https://d.example/l.png","sameAs":["x"]}</script>'
            '<script type="application/ld+json">{bad</script>')
    res = validate(json_ld=html)
    assert res["source"] == "html_snippet"
    assert res["block_count"] == 2
    assert res["types_found"] == {"Organization": 1}
    assert "approximate" in res["disclaimer"]
    assert rich_results_test_url("https://a.b/c?d=1") == \
        "https://search.google.com/test/rich-results?url=https%3A%2F%2Fa.b%2Fc%3Fd%3D1"


def test_full_iri_types() -> None:
    assert check_node({"@type": "http://schema.org/Product"})["checked_as"] == ["Product"]
