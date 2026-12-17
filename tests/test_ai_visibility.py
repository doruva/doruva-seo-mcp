"""AI visibility: crawler policies, llms.txt parsing, entities, snippet controls and the full check."""

from __future__ import annotations

import pytest

from doruva_seo_mcp import ai_visibility as ai
from fixture_site import FixtureServer


def test_policy_allows_all_when_no_ai_groups() -> None:
    a = ai.crawler_access(200, "User-agent: *\nDisallow: /private/\n")
    assert a["policy"] == "allows_all"
    assert not a["blocked_answer_crawlers"] and not a["blocked_training_crawlers"]
    assert all(v["allowed"] for v in a["search_crawlers"])


def test_policy_blocks_training_only() -> None:
    txt = "User-agent: *\nAllow: /\n\n" + "".join(f"User-agent: {b}\n" for b in ai.TRAINING_BOTS) + "Disallow: /\n"
    a = ai.crawler_access(200, txt)
    assert a["policy"] == "blocks_training_only"
    assert a["blocked_training_crawlers"] == ai.TRAINING_BOTS
    assert a["blocked_answer_crawlers"] == []


def test_policy_blocks_all_and_some() -> None:
    a = ai.crawler_access(200, "User-agent: *\nDisallow: /\n")
    assert a["policy"] == "blocks_all_ai"
    assert not any(v["allowed"] for v in a["search_crawlers"])
    a = ai.crawler_access(200, "User-agent: PerplexityBot\nDisallow: /\n")
    assert a["policy"] == "blocks_some_ai_search" and a["blocked_answer_crawlers"] == ["PerplexityBot"]
    # Claude-User does not inherit a "Claude" group token? It does: dash extension of the token.
    a = ai.crawler_access(200, "User-agent: Claude\nDisallow: /\n")
    assert {"Claude-SearchBot", "Claude-User"} <= set(a["blocked_answer_crawlers"])


def test_policy_missing_robots_is_allow_all() -> None:
    assert ai.crawler_access(404, None)["policy"] == "allows_all"


def test_llms_parsing() -> None:
    body = ("# Example\n\n> A short summary.\n\n## Pages\n\n- [Home](https://ex.test/): start\n"
            "- [About](https://ex.test/about/)\n\n## Optional\n\n- [Feed](https://ex.test/feed/)\n")
    r = ai.analyse_llms(200, "text/markdown", body)
    assert r["present"] and r["title"] == "Example" and r["summary"] == "A short summary."
    assert r["sections"] == ["Pages", "Optional"] and r["links"] == 3 and "problem" not in r
    r = ai.analyse_llms(200, "text/html", "<!doctype html><html>404</html>")
    assert not r["present"] and r["problem"]
    r = ai.analyse_llms(200, "text/plain", "Just text\n- [A](https://a.test/)")
    assert r["present"] and r["problem"]
    assert not ai.analyse_llms(404, "text/html", None)["present"]


def test_entity_and_snippets() -> None:
    html = ('<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"Organization",'
            '"name":"Ex","sameAs":["https://x.com/ex","https://github.com/ex"]},{"@type":"WebSite","name":"Ex"}]}'
            "</script>")
    e = ai.entity_info(html)
    assert e["max_same_as"] == 2 and e["entities"][0]["name"] == "Ex"
    assert ai.entity_info("<p>none</p>") == {"entities": [], "max_same_as": 0}
    s = ai.snippet_controls(["index, max-snippet:0"], [])
    assert s["max_snippet_zero"] and not s["nosnippet"]
    s = ai.snippet_controls([], ["noindex, nosnippet"])
    assert s["nosnippet"] and s["noindex"]


def test_score_full_and_empty() -> None:
    access = ai.crawler_access(404, None)
    llms = ai.analyse_llms(200, "text/markdown", "# Ex\n\n- [A](https://a.test/)\n")
    full, issues = ai.score(access, llms, {"entities": [{}], "max_same_as": 3}, ai.snippet_controls([], []))
    assert full == 100 and issues == []
    blocked = ai.crawler_access(200, "User-agent: *\nDisallow: /\n")
    low, issues = ai.score(blocked, ai.analyse_llms(404, "", None), {"entities": [], "max_same_as": 0},
                           ai.snippet_controls(["nosnippet"], []))
    assert low == 0
    assert [i["code"] for i in issues][:2] == ["ai_search_blocked", "snippets_blocked"]


@pytest.mark.usefixtures("allow_private")
async def test_check_on_fixture_site(site: FixtureServer) -> None:
    r = await ai.check(site.base + "/")
    assert r["status"] == 200
    assert r["crawlers"]["policy"] == "allows_all"
    assert r["llms_txt"]["present"] is False
    assert r["entity"]["entities"] and r["entity"]["entities"][0]["types"] == ["Organization"]
    codes = {i["code"] for i in r["issues"]}
    assert "llms_txt_missing" in codes
    assert 0 < r["score"] < 100
