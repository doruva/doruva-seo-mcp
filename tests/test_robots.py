from __future__ import annotations

import pytest

from doruva_seo_mcp.robots import (
    decide,
    evaluate,
    match_pattern,
    parse_robots,
    path_of,
    product_token,
    robots_url_for,
    rules_for,
)


def allowed(text: str, path: str, agent: str = "googlebot") -> bool:
    _, rules, _ = rules_for(parse_robots(text), agent)
    return evaluate(rules, path)[0]


# Precedence examples from Google's robots.txt documentation and RFC 9309.
@pytest.mark.parametrize(
    "text,path,expected",
    [
        ("User-agent: *\nAllow: /p\nDisallow: /", "/page", True),
        ("User-agent: *\nAllow: /folder\nDisallow: /folder", "/folder/page", True),  # tie: allow wins
        ("User-agent: *\nAllow: /page\nDisallow: /*.htm", "/page.htm", False),  # longer pattern wins
        ("User-agent: *\nAllow: /$\nDisallow: /", "/", True),
        ("User-agent: *\nAllow: /$\nDisallow: /", "/page.htm", False),
        ("User-agent: *\nDisallow: /fish", "/fish.html", False),
        ("User-agent: *\nDisallow: /fish", "/fish/salmon.html", False),
        ("User-agent: *\nDisallow: /fish", "/Fish.asp", True),  # case-sensitive paths
        ("User-agent: *\nDisallow: /fish", "/catfish", True),
        ("User-agent: *\nDisallow: /fish*", "/fishheads", False),
        ("User-agent: *\nDisallow: /fish/", "/fish", True),
        ("User-agent: *\nDisallow: /*.php", "/folder/filename.php?parameters", False),
        ("User-agent: *\nDisallow: /*.php$", "/filename.php", False),
        ("User-agent: *\nDisallow: /*.php$", "/filename.php?parameters", True),
        ("User-agent: *\nDisallow: /*.php$", "/filename.php/", True),
        ("User-agent: *\nDisallow: /fish*.php", "/fishheads/catfish.php?parameters", False),
        ("User-agent: *\nDisallow: /fish*.php", "/Fish.PHP", True),
        ("User-agent: *\nDisallow:", "/anything", True),  # empty disallow matches nothing
        ("User-agent: *\nDisallow: /", "/", False),
        ("User-agent: *\nDisallow: /*?", "/page?x=1", False),
        ("User-agent: *\nDisallow: /*?", "/page", True),
        ("User-agent: *\nDisallow: /a*b*c$", "/a-x-b-y-c", False),
        ("User-agent: *\nDisallow: /a*b*c$", "/a-x-b-y-c-d", True),
        ("User-agent: *\nDisallow: /*/private/", "/x/y/private/z", False),
        ("", "/anything", True),
    ],
)
def test_precedence(text: str, path: str, expected: bool) -> None:
    assert allowed(text, path) is expected


def test_most_specific_group_is_used() -> None:
    text = "User-agent: *\nDisallow: /\n\nUser-agent: Googlebot\nAllow: /\nDisallow: /private\n"
    assert allowed(text, "/page", "googlebot")
    assert not allowed(text, "/private/x", "googlebot")
    assert not allowed(text, "/page", "bingbot")


def test_prefix_token_match_for_sub_crawlers() -> None:
    text = "User-agent: googlebot\nDisallow: /news-blocked\n\nUser-agent: *\nDisallow: /\n"
    token, _, _ = rules_for(parse_robots(text), "googlebot-news")
    assert token == "googlebot"
    assert allowed(text, "/ok", "googlebot-news")
    # 'googlebotx' is not a sub-crawler of googlebot.
    assert not allowed(text, "/ok", "googlebotx")


def test_own_group_beats_parent_token() -> None:
    text = "User-agent: googlebot\nDisallow: /\n\nUser-agent: googlebot-news\nAllow: /\n"
    assert allowed(text, "/x", "googlebot-news")
    assert not allowed(text, "/x", "googlebot")


def test_groups_with_same_token_are_merged() -> None:
    text = ("User-agent: googlebot\nDisallow: /a\n\nUser-agent: bingbot\nDisallow: /b\n\n"
            "User-agent: googlebot\nDisallow: /c\n")
    assert not allowed(text, "/a")
    assert not allowed(text, "/c")
    assert allowed(text, "/b")


def test_multiple_agents_share_a_group() -> None:
    text = "User-agent: bingbot\nUser-agent: googlebot\nDisallow: /shared\n"
    assert not allowed(text, "/shared/1", "googlebot")
    assert not allowed(text, "/shared/1", "bingbot")
    assert allowed(text, "/shared/1", "yandex")


def test_no_matching_group_and_no_star_allows_everything() -> None:
    text = "User-agent: bingbot\nDisallow: /\n"
    token, rules, _ = rules_for(parse_robots(text), "googlebot")
    assert token is None and rules == []
    assert allowed(text, "/x")


def test_version_and_comment_in_user_agent_line() -> None:
    text = "User-agent: Googlebot/2.1 (+http://www.google.com/bot.html)  # comment\nDisallow: /x\n"
    assert not allowed(text, "/x")


def test_percent_encoding_is_normalised() -> None:
    assert match_pattern("/foo/%E3%83%84", "/foo/ツ") > 0
    assert match_pattern("/foo/ツ", "/foo/%E3%83%84") > 0
    assert match_pattern("/a%2fb", "/a%2Fb") > 0


def test_parse_details() -> None:
    text = "﻿User-agent: *\nCrawl-delay: 3\nDisallow: /tmp # temp\nnonsense line\nSitemap: https://e.com/s.xml\n" \
           "Allow: /tmp/ok\nFoo: bar\n"
    parsed = parse_robots(text)
    assert parsed.sitemaps == ["https://e.com/s.xml"]
    assert parsed.invalid_lines == 2
    assert len(parsed.groups) == 1
    token, rules, delay = rules_for(parsed, "anybot")
    assert token == "*" and delay == 3.0
    assert [r.path for r in rules] == ["/tmp", "/tmp/ok"]
    assert rules[0].line == 3


def test_rule_before_user_agent_is_invalid() -> None:
    parsed = parse_robots("Disallow: /x\nUser-agent: *\nDisallow: /y\n")
    assert parsed.invalid_lines == 1
    assert allowed("Disallow: /x\nUser-agent: *\nDisallow: /y\n", "/x")


def test_matched_rule_is_reported() -> None:
    _, rules, _ = rules_for(parse_robots("User-agent: *\nDisallow: /a\nAllow: /a/b\n"), "googlebot")
    ok, rule = evaluate(rules, "/a/b/c")
    assert ok and rule is not None and rule.type == "allow" and rule.path == "/a/b"


def test_status_semantics() -> None:
    assert decide(404, None, "/x", "Googlebot")["allowed"] is True
    assert decide(410, None, "/x", "Googlebot")["state"] == "missing"
    assert decide(503, None, "/x", "Googlebot")["allowed"] is False
    assert decide(429, None, "/x", "Googlebot")["allowed"] is False
    assert decide(None, None, "/x", "Googlebot")["allowed"] is False
    res = decide(200, "User-agent: *\nDisallow: /x\nSitemap: https://e.com/a.xml", "/x/1", "Googlebot")
    assert res["allowed"] is False
    assert res["matched_rule"]["path"] == "/x"
    assert res["matched_group"] == "*"
    assert res["sitemaps"] == ["https://e.com/a.xml"]


def test_helpers() -> None:
    assert product_token("Googlebot/2.1 (compatible)") == "googlebot"
    assert product_token("DoruvaSEO-MCP/1.0.0 (+https://x)") == "doruvaseo-mcp"
    assert path_of("https://e.com/a/b?q=1#frag") == "/a/b?q=1"
    assert path_of("https://e.com") == "/"
    assert robots_url_for("https://e.com:8443/a/b?q") == "https://e.com:8443/robots.txt"
